from datetime import date
from decimal import Decimal

import pytest

from invoice_extract.parsing import ParseError, parse_date, parse_money


@pytest.mark.parametrize(
    "text,expected",
    [
        ("1234.50", "1234.50"),
        ("$1,234.50", "1234.50"),
        ("1.234,50 €", "1234.50"),
        ("₹1,23,456.00", "123456.00"),
        ("12,5", "12.5"),
        ("1,234", "1234"),
        ("1,234,567", "1234567"),
        ("(1,200.00)", "-1200.00"),
        ("-45.10", "-45.10"),
        ("USD 99", "99"),
        ("0.99", "0.99"),
    ],
)
def test_parse_money(text, expected):
    assert parse_money(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["", "abc", "N/A", "--"])
def test_parse_money_rejects_garbage(text):
    with pytest.raises(ParseError):
        parse_money(text)


def test_iso_date_is_unambiguous():
    assert parse_date("2024-04-03") == (date(2024, 4, 3), False)


def test_numeric_date_respects_order_and_flags_ambiguity():
    assert parse_date("03/04/2024", "DMY") == (date(2024, 4, 3), True)
    assert parse_date("03/04/2024", "MDY") == (date(2024, 3, 4), True)


def test_numeric_date_unambiguous_when_only_one_order_is_valid():
    assert parse_date("25/12/2024", "DMY") == (date(2024, 12, 25), False)
    assert parse_date("12/25/2024", "DMY") == (date(2024, 12, 25), False)


def test_same_day_and_month_is_not_ambiguous():
    assert parse_date("05/05/2024")[1] is False


@pytest.mark.parametrize(
    "text", ["1 March 2024", "Mar 1, 2024", "1st March 2024", "01-Mar-2024", "1 Sept 2024"]
)
def test_text_dates(text):
    d, amb = parse_date(text)
    assert amb is False and d.year == 2024 and d.day == 1


@pytest.mark.parametrize("text", ["31/02/2024", "yesterday", "2024-13-01", ""])
def test_bad_dates(text):
    with pytest.raises(ParseError):
        parse_date(text)
