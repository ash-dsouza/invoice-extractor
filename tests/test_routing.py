from conftest import make_raw
from invoice_extract.routing import route
from invoice_extract.schema import Status
from invoice_extract.validation import validate


def decide(settings, raw):
    return route(raw, validate(raw, settings).issues, settings)


def test_clean_and_confident_goes_straight_through(settings):
    d = decide(settings, make_raw())
    assert d.status is Status.AUTO_APPROVED and d.flags == []


def test_money_fields_use_the_strict_threshold(settings):
    d = decide(settings, make_raw(total=("236.00", 0.90)))  # 0.90 < 0.92
    assert d.status is Status.NEEDS_REVIEW
    assert [(f.field, f.kind) for f in d.flags] == [("total", "low_confidence")]


def test_non_critical_fields_use_the_normal_threshold(settings):
    assert decide(settings, make_raw(po_number=("PO-77", 0.88))).status is Status.AUTO_APPROVED
    assert decide(settings, make_raw(po_number=("PO-77", 0.80))).status is Status.NEEDS_REVIEW


def test_low_confidence_line_item_is_flagged_with_its_path(settings):
    lines = [
        {"description": "Widgets", "quantity": "10", "unit_price": "5.00", "amount": "50.00"},
        {"description": "Installation", "quantity": "1", "unit_price": "150.00", "amount": "150.00"},
    ]
    raw = make_raw(lines=lines)
    raw.line_items[1].amount.confidence = 0.6
    d = decide(settings, raw)
    assert [f.field for f in d.flags] == ["line_items[1].amount"]


def test_validation_failure_overrides_high_confidence(settings):
    d = decide(settings, make_raw(total="999.00"))  # model is "sure", maths disagrees
    assert d.status is Status.NEEDS_REVIEW
    assert any(f.kind == "validation" for f in d.flags)


def test_warnings_also_go_to_review(settings):
    d = decide(settings, make_raw(invoice_date="03/04/2024", due_date=None))
    assert d.status is Status.NEEDS_REVIEW


def test_absent_fields_do_not_trigger_confidence_flags(settings):
    d = decide(settings, make_raw(po_number=(None, 0.1)))
    assert d.status is Status.AUTO_APPROVED
