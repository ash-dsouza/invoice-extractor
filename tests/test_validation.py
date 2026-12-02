from datetime import date
from decimal import Decimal

from conftest import make_raw
from invoice_extract.schema import Severity
from invoice_extract.validation import validate

TODAY = date(2024, 6, 1)


def codes(result):
    return {i.code for i in result.issues}


def test_clean_invoice_has_no_issues(settings):
    r = validate(make_raw(), settings, today=TODAY)
    assert r.issues == []
    assert r.invoice.total == Decimal("236.00")
    assert r.invoice.invoice_date == date(2024, 3, 1)
    assert len(r.invoice.line_items) == 2


def test_total_mismatch(settings):
    r = validate(make_raw(total="246.00"), settings, today=TODAY)
    assert codes(r) == {"total_mismatch"}
    assert r.has_errors


def test_subtotal_mismatch_when_lines_do_not_add_up(settings):
    r = validate(make_raw(subtotal="190.00", total="226.00"), settings, today=TODAY)
    assert codes(r) == {"subtotal_mismatch"}


def test_line_math_mismatch(settings):
    lines = [
        {"description": "Widgets", "quantity": "10", "unit_price": "5.00", "amount": "55.00"},
        {"description": "Installation", "quantity": "1", "unit_price": "150.00", "amount": "150.00"},
    ]
    r = validate(make_raw(lines=lines), settings, today=TODAY)
    assert "line_math_mismatch" in codes(r)
    assert any(i.field == "line_items[0].amount" for i in r.issues)


def test_discount_and_shipping_are_part_of_the_total(settings):
    r = validate(
        make_raw(discount_total="20.00", shipping_total="10.00", total="226.00"),
        settings,
        today=TODAY,
    )
    assert r.issues == []


def test_missing_required_fields(settings):
    r = validate(make_raw(invoice_number=None, vendor_name=None), settings, today=TODAY)
    assert {(i.field, i.code) for i in r.issues} == {
        ("invoice_number", "missing"),
        ("vendor_name", "missing"),
    }


def test_unparseable_total(settings):
    r = validate(make_raw(total="TBD"), settings, today=TODAY)
    assert "unparseable_amount" in codes(r)
    assert r.invoice.total is None


def test_ambiguous_date_is_a_warning_and_uses_configured_order(settings):
    r = validate(make_raw(invoice_date="03/04/2024", due_date=None), settings, today=TODAY)
    assert r.invoice.invoice_date == date(2024, 4, 3)
    (issue,) = r.issues
    assert issue.code == "ambiguous_date" and issue.severity is Severity.WARNING
    assert not r.has_errors


def test_due_date_before_invoice_date(settings):
    r = validate(make_raw(due_date="2024-02-01"), settings, today=TODAY)
    assert codes(r) == {"due_before_invoice"}


def test_future_invoice_date(settings):
    r = validate(make_raw(invoice_date="2025-03-01", due_date=None), settings, today=TODAY)
    assert "date_in_future" in codes(r)


def test_dollar_sign_is_flagged_as_ambiguous(settings):
    r = validate(make_raw(currency="$"), settings, today=TODAY)
    assert codes(r) == {"ambiguous_currency"}
    assert r.invoice.currency == "USD"


def test_currency_symbol_and_code_normalisation(settings):
    assert validate(make_raw(currency="₹"), settings, today=TODAY).invoice.currency == "INR"
    assert validate(make_raw(currency="usd"), settings, today=TODAY).invoice.currency == "USD"


def test_total_without_subtotal_or_lines_is_unverifiable(settings):
    r = validate(make_raw(lines=[], subtotal=None, tax_total=None), settings, today=TODAY)
    assert codes(r) == {"total_unverifiable"}
    assert not r.has_errors


def test_rounding_within_tolerance_passes(settings):
    lines = [{"description": "Bolts", "quantity": "3", "unit_price": "3.333", "amount": "10.00"}]
    r = validate(make_raw(lines=lines, subtotal="10.00", tax_total=None, total="10.00"), settings, today=TODAY)
    assert r.issues == []
