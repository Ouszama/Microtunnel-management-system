from datetime import date

from app.engine import period


def test_range_is_inclusive_of_the_last_day():
    assert period.parse_range("2030-01-01", "2030-01-31") == (date(2030, 1, 1), date(2030, 2, 1))
    assert period.parse_range(None, None) == (None, None)
    assert period.parse_range("not a date", "2030-01-31") == (None, None)


def test_months_in():
    assert period.months_in(date(2030, 11, 15), date(2031, 2, 1)) == [date(2030, 11, 1), date(2030, 12, 1), date(2031, 1, 1)]
