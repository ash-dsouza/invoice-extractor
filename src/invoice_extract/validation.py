"""Business-rule validation. This, not the model's confidence, is the real safety net:
arithmetic and date checks catch wrong digits that a model is still "confident" about."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .config import Settings
from .parsing import ParseError, parse_date, parse_money
from .schema import Extracted, Invoice, Issue, LineItem, RawInvoice, Severity

_SYMBOLS = {"₹": "INR", "rs": "INR", "rs.": "INR", "€": "EUR", "£": "GBP"}
_LINE_REL_TOL = Decimal("0.005")  # unit prices are often printed rounded


@dataclass
class ValidationResult:
    invoice: Invoice
    issues: list[Issue] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return any(i.severity is Severity.ERROR for i in self.issues)


def _text(f: Extracted) -> str | None:
    if f.value is None:
        return None
    v = " ".join(f.value.split())
    return v or None


class _Ctx:
    def __init__(self, settings: Settings, today: date):
        self.s, self.today, self.issues = settings, today, []

    def add(self, field_: str, code: str, msg: str, sev: Severity = Severity.ERROR) -> None:
        self.issues.append(Issue(field=field_, code=code, message=msg, severity=sev))

    def money(self, name: str, f: Extracted, required: bool = False) -> Decimal | None:
        v = _text(f)
        if v is None:
            if required:
                self.add(name, "missing", f"{name.replace('_', ' ')} was not found")
            return None
        try:
            return parse_money(v)
        except ParseError:
            self.add(name, "unparseable_amount", f"Could not read {v!r} as an amount")
            return None

    def date_(self, name: str, f: Extracted, required: bool = False) -> date | None:
        v = _text(f)
        if v is None:
            if required:
                self.add(name, "missing", f"{name.replace('_', ' ')} was not found")
            return None
        try:
            d, ambiguous = parse_date(v, self.s.date_order)
        except ParseError:
            self.add(name, "unparseable_date", f"Could not read {v!r} as a date")
            return None
        if ambiguous:
            self.add(
                name,
                "ambiguous_date",
                f"{v!r} could be day-first or month-first; read as {d.isoformat()}. Please confirm",
                Severity.WARNING,
            )
        return d

    def currency(self, f: Extracted) -> str | None:
        v = _text(f)
        if v is None:
            self.add("currency", "missing", "currency was not found")
            return None
        if v.lower() in _SYMBOLS:
            return _SYMBOLS[v.lower()]
        if v == "$":
            self.add(
                "currency",
                "ambiguous_currency",
                "'$' could be USD, CAD, AUD, SGD... read as USD. Please confirm",
                Severity.WARNING,
            )
            return "USD"
        if re.fullmatch(r"[A-Za-z]{3}", v):
            return v.upper()
        self.add("currency", "invalid_currency", f"{v!r} is not a currency code")
        return None


def validate(raw: RawInvoice, settings: Settings, today: date | None = None) -> ValidationResult:
    c = _Ctx(settings, today or date.today())
    tol = settings.amount_tolerance

    inv = Invoice(
        vendor_name=_text(raw.vendor_name),
        vendor_tax_id=_text(raw.vendor_tax_id),
        invoice_number=_text(raw.invoice_number),
        po_number=_text(raw.po_number),
        invoice_date=c.date_("invoice_date", raw.invoice_date, required=True),
        due_date=c.date_("due_date", raw.due_date),
        currency=c.currency(raw.currency),
        subtotal=c.money("subtotal", raw.subtotal),
        discount_total=c.money("discount_total", raw.discount_total),
        shipping_total=c.money("shipping_total", raw.shipping_total),
        tax_total=c.money("tax_total", raw.tax_total),
        total=c.money("total", raw.total, required=True),
    )
    for name in ("vendor_name", "invoice_number"):
        if getattr(inv, name) is None:
            c.add(name, "missing", f"{name.replace('_', ' ')} was not found")

    # ---- line items ---------------------------------------------------------------------
    for i, rli in enumerate(raw.line_items):
        p = f"line_items[{i}]"
        li = LineItem(
            description=_text(rli.description),
            quantity=c.money(f"{p}.quantity", rli.quantity),
            unit_price=c.money(f"{p}.unit_price", rli.unit_price),
            amount=c.money(f"{p}.amount", rli.amount),
        )
        inv.line_items.append(li)
        if li.description and li.amount is None and _text(rli.amount) is None:
            c.add(f"{p}.amount", "missing_line_amount", "Line has no amount", Severity.WARNING)
        if li.quantity is not None and li.unit_price is not None and li.amount is not None:
            expected = li.quantity * li.unit_price
            allowed = max(tol, abs(li.quantity) * _LINE_REL_TOL)
            if abs(expected - li.amount) > allowed:
                c.add(
                    f"{p}.amount",
                    "line_math_mismatch",
                    f"quantity x unit price = {expected:.2f}, but the amount is {li.amount:.2f}",
                )

    amounts = [li.amount for li in inv.line_items]
    lines_sum = sum(amounts, Decimal(0)) if amounts and None not in amounts else None
    if lines_sum is not None and inv.subtotal is not None and abs(lines_sum - inv.subtotal) > tol:
        c.add(
            "subtotal",
            "subtotal_mismatch",
            f"Line items add up to {lines_sum:.2f}, but the subtotal is {inv.subtotal:.2f}",
        )

    # ---- grand total --------------------------------------------------------------------
    base = inv.subtotal if inv.subtotal is not None else lines_sum
    if inv.total is not None:
        if base is None:
            c.add(
                "total",
                "total_unverifiable",
                "No subtotal or complete line items, so the total could not be cross-checked",
                Severity.WARNING,
            )
        else:
            expected = (
                base
                - (inv.discount_total or 0)
                + (inv.shipping_total or 0)
                + (inv.tax_total or 0)
            )
            if abs(expected - inv.total) > tol:
                c.add(
                    "total",
                    "total_mismatch",
                    f"Subtotal - discount + shipping + tax = {expected:.2f}, "
                    f"but the total is {inv.total:.2f}",
                )
        if inv.total < 0:
            c.add("total", "negative_total", "Negative total (credit note?)", Severity.WARNING)

    # ---- dates --------------------------------------------------------------------------
    if inv.invoice_date and inv.invoice_date > c.today + timedelta(days=1):
        c.add("invoice_date", "date_in_future", f"{inv.invoice_date} is in the future")
    if inv.invoice_date and inv.due_date and inv.due_date < inv.invoice_date:
        c.add("due_date", "due_before_invoice", "Due date is before the invoice date")

    return ValidationResult(inv, c.issues)
