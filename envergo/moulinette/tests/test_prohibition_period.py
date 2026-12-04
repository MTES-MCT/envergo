from datetime import date

import pytest
from django.db.backends.postgresql.psycopg_any import DateRange

from envergo.hedges.tests.factories import HedgeFactory
from envergo.moulinette.prohibition_period import ProhibitionPeriod
from envergo.moulinette.tests.factories import (
    OUTSIDE_DEFAULT_AREA,
    ConfigHaieAreaFactory,
    DCConfigHaieFactory,
)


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
    assert (tested_date in period) == expected_result


@pytest.mark.parametrize(
    "period,blocked_date,expected_result",
    (
        pytest.param(
            ProhibitionPeriod(date(2027, 3, 18), date(2027, 9, 1)),
            date(2026, 7, 1),
            date(2026, 9, 1),
            id="prohibited_date_yields_first_allowed_day_of_its_own_year",
        ),
        pytest.param(
            ProhibitionPeriod(date(2027, 3, 18), date(2027, 9, 1)),
            date(2026, 10, 1),
            None,
            id="allowed_date_yields_none",
        ),
        pytest.param(
            ProhibitionPeriod(date(2028, 2, 1), date(2028, 2, 29)),
            date(2027, 2, 10),
            date(2027, 3, 1),
            id="end_on_29_february_resumes_on_1_march_in_a_non_leap_year",
        ),
        pytest.param(
            ProhibitionPeriod(date(2028, 2, 1), date(2028, 2, 29)),
            date(2028, 2, 10),
            date(2028, 2, 29),
            id="end_on_29_february_stands_in_a_leap_year",
        ),
    ),
)
def test_first_allowed_work_date(period, blocked_date, expected_result):
    """Works resume at the period end, in the year of the blocked date."""
    assert period.first_allowed_work_date(blocked_date) == expected_result


@pytest.mark.parametrize(
    "periods",
    (
        pytest.param([], id="no_periods"),
        pytest.param([None, None], id="only_missing_periods"),
    ),
)
def test_covering_nothing_gives_no_period(periods):
    """Without any period to cover, there is no period at all."""
    assert ProhibitionPeriod.covering(periods) is None


def test_covering_skips_missing_periods():
    """A missing period beside a real one changes nothing."""
    period = ProhibitionPeriod(date(2027, 3, 15), date(2027, 9, 1))

    assert ProhibitionPeriod.covering([period, None]) == period


def test_covering_disjoint_periods_fills_the_gap():
    """Works are forbidden whenever any hedge is in its period."""
    spring = ProhibitionPeriod(date(2027, 3, 1), date(2027, 5, 1))
    summer = ProhibitionPeriod(date(2027, 7, 1), date(2027, 9, 1))

    covering = ProhibitionPeriod.covering([summer, spring])

    assert covering == ProhibitionPeriod(date(2027, 3, 1), date(2027, 9, 1))


def test_covering_compares_day_and_month_only():
    """Periods recur every year, so their stored year plays no part."""
    early_but_recent = ProhibitionPeriod(date(2027, 3, 1), date(2027, 8, 1))
    late_but_old = ProhibitionPeriod(date(2025, 4, 1), date(2025, 9, 1))

    covering = ProhibitionPeriod.covering([early_but_recent, late_but_old])

    assert covering == ProhibitionPeriod(date(2027, 3, 1), date(2025, 9, 1))


DEPARTMENT_RANGE = DateRange(date(2027, 3, 1), date(2027, 8, 1))
AREA_RANGE = DateRange(date(2027, 3, 15), date(2027, 9, 1))


@pytest.mark.django_db
class TestForHedges:
    """Tests for ProhibitionPeriod.for_hedges()."""

    def test_hedge_inside_an_area_gets_the_area_period(self):
        """An area overrides the department period over its zones."""
        config = DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)

        period = ProhibitionPeriod.for_hedges(config, [HedgeFactory()])

        assert period == ProhibitionPeriod.from_range(AREA_RANGE)

    def test_hedge_outside_every_area_gets_the_department_period(self):
        """Outside every area, the department period applies."""
        config = DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory(latLngs=OUTSIDE_DEFAULT_AREA)

        period = ProhibitionPeriod.for_hedges(config, [hedge])

        assert period == ProhibitionPeriod.from_range(DEPARTMENT_RANGE)

    def test_hedges_in_and_out_of_an_area_get_one_covering_period(self):
        """Works are forbidden whenever any hedge of the project is in its period."""
        config = DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedges = [HedgeFactory(), HedgeFactory(latLngs=OUTSIDE_DEFAULT_AREA)]

        period = ProhibitionPeriod.for_hedges(config, hedges)

        assert period == ProhibitionPeriod(DEPARTMENT_RANGE.lower, AREA_RANGE.upper)

    def test_no_hedges_gets_the_department_period(self):
        """A project without hedges to remove still gets a period."""
        config = DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)

        period = ProhibitionPeriod.for_hedges(config, [])

        assert period == ProhibitionPeriod.from_range(DEPARTMENT_RANGE)

    def test_no_period_anywhere_gives_no_period(self):
        """Without any configured period, there is none to apply."""
        config = DCConfigHaieFactory(prohibition_range=None)

        period = ProhibitionPeriod.for_hedges(config, [HedgeFactory()])

        assert period is None
