from datetime import date

import pytest
from django.db.backends.postgresql.psycopg_any import DateRange

from envergo.moulinette.prohibition_period import ProhibitionPeriod


def test_display_names_the_last_prohibited_day():
    """The stored end is excluded. The text shows the day before it."""
    period = ProhibitionPeriod(date(2027, 3, 18), date(2027, 9, 1))

    assert period.display == "du 18 mars au 31 août"


@pytest.mark.parametrize(
    "stored_range",
    (
        pytest.param(None, id="missing_range"),
        pytest.param(DateRange(empty=True), id="empty_range"),
    ),
)
def test_range_without_bounds_gives_no_period(stored_range):
    """A range without bounds means the config sets no period."""
    assert ProhibitionPeriod.from_range(stored_range) is None


def test_range_with_bounds_gives_a_period():
    """The stored bounds become the period's start and excluded end."""
    stored_range = DateRange(date(2027, 3, 18), date(2027, 9, 1))

    period = ProhibitionPeriod.from_range(stored_range)

    assert period == ProhibitionPeriod(date(2027, 3, 18), date(2027, 9, 1))


@pytest.mark.parametrize(
    "period,tested_date,expected_result",
    (
        pytest.param(
            ProhibitionPeriod(date(2026, 3, 1), date(2026, 6, 1)),
            date(2026, 4, 1),
            True,
            id="tested_date_in_same_year",
        ),
        pytest.param(
            ProhibitionPeriod(date(2025, 3, 1), date(2025, 6, 1)),
            date(2026, 4, 1),
            True,
            id="tested_date_in_another_year",
        ),
        pytest.param(
            ProhibitionPeriod(date(2025, 3, 1), date(2025, 6, 1)),
            date(2026, 3, 1),
            True,
            id="tested_date_equals_start_date",
        ),
        pytest.param(
            ProhibitionPeriod(date(2025, 3, 1), date(2025, 6, 1)),
            date(2026, 6, 1),
            False,
            id="tested_date_equals_end_date",
        ),
        pytest.param(
            ProhibitionPeriod(date(2026, 3, 1), date(2026, 6, 1)),
            date(2026, 9, 1),
            False,
            id="tested_date_out_of_period",
        ),
    ),
)
def test_contains_compares_day_and_month_only(period, tested_date, expected_result):
    """The period recurs every year, and its end day is already allowed."""
    assert period.contains(tested_date) == expected_result
