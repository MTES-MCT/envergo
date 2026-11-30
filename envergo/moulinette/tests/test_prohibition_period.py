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
