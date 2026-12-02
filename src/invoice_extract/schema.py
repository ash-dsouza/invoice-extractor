"""Data contracts.

Two layers on purpose:

* ``RawInvoice``: what the vision model returns. Every field is the text *as printed* plus a
  self-reported confidence. Nothing here can fail to parse, so the model's output always
  validates and parse problems surface as reviewable issues instead of exceptions.
* ``Invoice``: the normalised, typed result (Decimal, date) that goes to the ERP.
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

SCALAR_FIELDS = (
    "vendor_name", "vendor_tax_id", "invoice_number", "po_number", "invoice_date", "due_date",
    "currency", "subtotal", "discount_total", "shipping_total", "tax_total", "total",
)  # fmt: skip
LINE_FIELDS = ("description", "quantity", "unit_price", "amount")
CRITICAL_FIELDS = frozenset({"vendor_name", "invoice_number", "invoice_date", "currency", "total"})
MONEY_FIELDS = frozenset({"subtotal", "discount_total", "shipping_total", "tax_total", "total"})
# Fields held to the stricter confidence threshold. Line-item numbers count: a wrong digit
# in an amount is the costly error.
STRICT_FIELDS = CRITICAL_FIELDS | MONEY_FIELDS | {"quantity", "unit_price", "amount"}


class Extracted(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None = Field(
        description="Text exactly as printed on the document (keep currency symbols, "
        "separators and date format). null if the field is absent or unreadable. Never guess."
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="1.0 = clearly legible and unambiguous. ~0.7 = readable but slightly "
        "blurry/ambiguous. <0.5 = a guess. Use 1.0 for a null that is clearly absent.",
    )


class RawLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: Extracted
    quantity: Extracted
    unit_price: Extracted
    amount: Extracted = Field(description="Line total as printed. Do not compute it.")


class RawInvoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_name: Extracted = Field(description="The seller / supplier issuing the invoice.")
    vendor_tax_id: Extracted = Field(description="VAT / GSTIN / EIN of the vendor, if printed.")
    invoice_number: Extracted
    po_number: Extracted = Field(description="Customer purchase order reference, if printed.")
    invoice_date: Extracted
    due_date: Extracted
    currency: Extracted = Field(description="ISO code (USD, INR) or the symbol as printed.")
    subtotal: Extracted = Field(description="Total before tax, as printed.")
    discount_total: Extracted
    shipping_total: Extracted
    tax_total: Extracted = Field(description="Total tax (VAT/GST/sales tax), as printed.")
    total: Extracted = Field(description="Grand total payable, as printed.")
    line_items: list[RawLineItem]

    def iter_fields(self) -> Iterator[tuple[str, Extracted]]:
        for name in SCALAR_FIELDS:
            yield name, getattr(self, name)
        for i, li in enumerate(self.line_items):
            for n in LINE_FIELDS:
                yield f"line_items[{i}].{n}", getattr(li, n)

    @classmethod
    def from_values(
        cls,
        fields: dict[str, str | None],
        line_items: list[dict[str, str | None]],
        confidence: float = 1.0,
    ) -> RawInvoice:
        """Build from plain strings (used for human corrections: confidence defaults to 1)."""

        def ex(v: str | None) -> Extracted:
            v = v.strip() if isinstance(v, str) else v
            return Extracted(value=v or None, confidence=confidence)

        return cls(
            **{n: ex(fields.get(n)) for n in SCALAR_FIELDS},
            line_items=[RawLineItem(**{n: ex(li.get(n)) for n in LINE_FIELDS}) for li in line_items],
        )


class LineItem(BaseModel):
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class Invoice(BaseModel):
    """Normalised invoice. Fields are None where missing or unparseable (see issues)."""

    vendor_name: str | None = None
    vendor_tax_id: str | None = None
    invoice_number: str | None = None
    po_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    discount_total: Decimal | None = None
    shipping_total: Decimal | None = None
    tax_total: Decimal | None = None
    total: Decimal | None = None
    line_items: list[LineItem] = Field(default_factory=list)


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class Issue(BaseModel):
    field: str
    code: str
    message: str
    severity: Severity = Severity.ERROR


class Flag(BaseModel):
    """Why a field needs a human's eyes."""

    field: str
    kind: str  # "validation" | "low_confidence"
    message: str
    confidence: float | None = None


class Status(str, Enum):
    AUTO_APPROVED = "auto_approved"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"  # approved by a human
    REJECTED = "rejected"
    FAILED = "failed"  # could not be read at all
