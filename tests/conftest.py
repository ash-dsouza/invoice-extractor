from __future__ import annotations

import pytest

from invoice_extract.config import Settings
from invoice_extract.erp import JsonlOutbox
from invoice_extract.extractor import StaticExtractor
from invoice_extract.pipeline import Pipeline
from invoice_extract.schema import LINE_FIELDS, SCALAR_FIELDS, RawInvoice
from invoice_extract.store import Store

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes"

BASE = {
    "vendor_name": "Acme Supplies Pvt Ltd",
    "vendor_tax_id": "29ABCDE1234F1Z5",
    "invoice_number": "INV-1001",
    "po_number": "PO-77",
    "invoice_date": "2024-03-01",
    "due_date": "2024-03-31",
    "currency": "USD",
    "subtotal": "200.00",
    "discount_total": None,
    "shipping_total": None,
    "tax_total": "36.00",
    "total": "236.00",
}
BASE_LINES = [
    {"description": "Widgets", "quantity": "10", "unit_price": "5.00", "amount": "50.00"},
    {"description": "Installation", "quantity": "1", "unit_price": "150.00", "amount": "150.00"},
]


def make_raw(conf: float = 0.99, lines=None, **overrides) -> RawInvoice:
    """Build a RawInvoice. Override a field with "text", None, or ("text", confidence)."""
    data = {**BASE, **overrides}

    def ex(v):
        value, c = v if isinstance(v, tuple) else (v, conf)
        return {"value": value, "confidence": c}

    return RawInvoice.model_validate(
        {
            **{k: ex(data[k]) for k in SCALAR_FIELDS},
            "line_items": [
                {k: ex(li.get(k)) for k in LINE_FIELDS} for li in (BASE_LINES if lines is None else lines)
            ],
        }
    )


def fields_of(raw: RawInvoice) -> dict:
    return {k: getattr(raw, k).value for k in SCALAR_FIELDS}


def lines_of(raw: RawInvoice) -> list[dict]:
    return [{k: getattr(li, k).value for k in LINE_FIELDS} for li in raw.line_items]


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path)


@pytest.fixture
def make_pipeline(settings):
    def _make(raw: RawInvoice | None = None, extractor=None) -> Pipeline:
        return Pipeline(
            settings,
            Store(settings.db_path),
            extractor or StaticExtractor(raw or make_raw()),
            JsonlOutbox(settings.outbox_path),
        )

    return _make


def outbox_ids(settings) -> list[str]:
    import json

    if not settings.outbox_path.exists():
        return []
    return [json.loads(x)["doc_id"] for x in settings.outbox_path.read_text().splitlines()]
