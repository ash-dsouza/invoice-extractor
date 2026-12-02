"""Score the pipeline against hand-labelled invoices.

Folder layout:  acme-001.pdf  +  acme-001.json  (same stem). The JSON holds the true values:
  {"vendor_name": "...", "invoice_number": "...", "invoice_date": "2024-03-01",
   "currency": "USD", "subtotal": "100.00", "tax_total": "8.00", "total": "108.00"}
Only the keys you provide are scored.

The number that matters is the *auto-approved error rate*: of invoices that skip human
review, how many contain a wrong field? Tune the confidence thresholds until it is ~0.
"""
from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from .config import Settings
from .extractor import build_extractor
from .ingest import load_pages
from .parsing import parse_date, parse_money
from .routing import route
from .schema import MONEY_FIELDS, SCALAR_FIELDS, Status
from .validation import validate


def _same(field: str, truth: str, got) -> bool:
    if got is None:
        return False
    if field in MONEY_FIELDS:
        return parse_money(truth) == Decimal(got)
    if field in ("invoice_date", "due_date"):
        return parse_date(truth)[0] == got
    return " ".join(str(truth).casefold().split()) == " ".join(str(got).casefold().split())


def run_eval(directory: Path, settings: Settings) -> int:
    extractor = build_extractor(settings)
    right, total = defaultdict(int), defaultdict(int)
    n = auto = auto_wrong = 0
    for pdf in sorted(p for p in directory.iterdir() if p.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg"}):
        label_path = pdf.with_suffix(".json")
        if not label_path.exists():
            continue
        truth = json.loads(label_path.read_text())
        raw = extractor.extract(load_pages(pdf.read_bytes(), settings))
        result = validate(raw, settings)
        decision = route(raw, result.issues, settings)
        got = result.invoice.model_dump()
        wrong = []
        for f in SCALAR_FIELDS:
            if f in truth:
                total[f] += 1
                ok = _same(f, truth[f], got[f])
                right[f] += ok
                if not ok:
                    wrong.append(f)
        n += 1
        if decision.status is Status.AUTO_APPROVED:
            auto += 1
            auto_wrong += bool(wrong)
        print(f"{pdf.name:32} {decision.status.value:13} wrong={wrong or '-'}")

    if n == 0:
        print("No labelled files found.")
        return 1
    print("\nField accuracy (before review):")
    for f in SCALAR_FIELDS:
        if total[f]:
            print(f"  {f:16} {right[f]}/{total[f]}  {right[f] / total[f]:.0%}")
    print(f"\nInvoices: {n} | auto-approved: {auto} ({auto / n:.0%}) | sent to review: {n - auto}")
    if auto:
        print(f"Auto-approved with a wrong field: {auto_wrong}/{auto} ({auto_wrong / auto:.1%})  <- must be ~0")
    return 0
