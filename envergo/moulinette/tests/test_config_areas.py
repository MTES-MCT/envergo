import logging
from datetime import date

import pytest
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.db.backends.postgresql.psycopg_any import DateRange

from envergo.geodata.constants import EPSG_WGS84
from envergo.geodata.tests.factories import Department34Factory, ZoneFactory
from envergo.hedges.tests.factories import HedgeFactory
from envergo.moulinette.config_areas import HedgeSettings
from envergo.moulinette.prohibition_period import ProhibitionPeriod
from envergo.moulinette.tests.factories import (
    ConfigHaieAreaFactory,
    DCConfigHaieFactory,
)

pytestmark = pytest.mark.django_db

# Covers the default HedgeFactory hedge, near Montpellier.
AROUND_DEFAULT_HEDGE = Polygon(
    ((3.5, 43.6), (3.7, 43.6), (3.7, 43.8), (3.5, 43.8), (3.5, 43.6)),
    srid=EPSG_WGS84,
)

DEPARTMENT_RANGE = DateRange(date(2027, 3, 1), date(2027, 8, 1))
AREA_RANGE = DateRange(date(2027, 3, 15), date(2027, 9, 1))
OTHER_AREA_RANGE = DateRange(date(2027, 4, 1), date(2027, 10, 1))


def make_area(config, polygon, **settings):
    """Create an area of `config` whose map has a single zone."""
    area = ConfigHaieAreaFactory(config=config, **settings)
    ZoneFactory(map=area.map, geometry=MultiPolygon([polygon]))
    return area


def make_far_hedge():
    """Create a hedge to remove, outside AROUND_DEFAULT_HEDGE."""
    return HedgeFactory(
        latLngs=[{"lat": 47.0, "lng": 0.5}, {"lat": 47.001, "lng": 0.501}]
    )


def make_config():
    """Create a haie config with a department prohibition range."""
    return DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)


class TestValueByHedge:
    """Tests for HedgeSettings.value_by_hedge()."""

    def test_hedge_inside_an_area_takes_the_area_value(self):
        """An area overrides the department value over its zones."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory()

        values = HedgeSettings(config, [hedge]).value_by_hedge("prohibition_range")

        assert values == {hedge.id: AREA_RANGE}

    def test_hedge_outside_every_area_takes_the_department_value(self):
        """Outside every area, the department value applies, not the nearest area's."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)
        hedge = make_far_hedge()

        values = HedgeSettings(config, [hedge]).value_by_hedge("prohibition_range")

        assert values == {hedge.id: DEPARTMENT_RANGE}

    def test_area_leaving_the_setting_blank_keeps_the_department_value(self):
        """An area only overrides the settings it fills in."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=None)
        hedge = HedgeFactory()

        values = HedgeSettings(config, [hedge]).value_by_hedge("prohibition_range")

        assert values == {hedge.id: DEPARTMENT_RANGE}

    def test_other_config_areas_are_ignored(self):
        """Only the config's own areas apply."""
        config = make_config()
        other_config = DCConfigHaieFactory(department=Department34Factory())
        make_area(other_config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory()

        values = HedgeSettings(config, [hedge]).value_by_hedge("prohibition_range")

        assert values == {hedge.id: DEPARTMENT_RANGE}

    def test_overlapping_areas_keep_the_lowest_id_and_log_an_error(self, caplog):
        """Overlaps are a data error, so the choice must be stable and reported."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=OTHER_AREA_RANGE)
        hedge = HedgeFactory()

        with caplog.at_level(logging.ERROR):
            values = HedgeSettings(config, [hedge]).value_by_hedge("prohibition_range")

        assert values == {hedge.id: AREA_RANGE}
        assert "overlap" in caplog.text

    def test_overlap_with_an_area_leaving_the_setting_blank_is_fine(self, caplog):
        """Areas may overlap when they override different settings."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=None)
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory()

        with caplog.at_level(logging.ERROR):
            values = HedgeSettings(config, [hedge]).value_by_hedge("prohibition_range")

        assert values == {hedge.id: AREA_RANGE}
        assert caplog.text == ""


class TestProhibitionPeriod:
    """Tests for HedgeSettings.prohibition_period."""

    def test_hedge_inside_an_area_gets_the_area_period(self):
        """An area overrides the department period over its zones."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)

        period = HedgeSettings(config, [HedgeFactory()]).prohibition_period

        assert period == ProhibitionPeriod.from_range(AREA_RANGE)

    def test_hedge_outside_every_area_gets_the_department_period(self):
        """Outside every area, the department period applies."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)

        period = HedgeSettings(config, [make_far_hedge()]).prohibition_period

        assert period == ProhibitionPeriod.from_range(DEPARTMENT_RANGE)

    def test_hedges_in_and_out_of_an_area_get_one_covering_period(self):
        """Works are forbidden whenever any hedge of the project is in its period."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)
        hedges = [HedgeFactory(), make_far_hedge()]

        period = HedgeSettings(config, hedges).prohibition_period

        assert period == ProhibitionPeriod(DEPARTMENT_RANGE.lower, AREA_RANGE.upper)

    def test_no_hedges_gets_the_department_period(self):
        """A project without hedges to remove still gets a period."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)

        period = HedgeSettings(config, []).prohibition_period

        assert period == ProhibitionPeriod.from_range(DEPARTMENT_RANGE)

    def test_no_period_anywhere_gives_no_period(self):
        """Without any configured period, there is none to apply."""
        config = DCConfigHaieFactory(prohibition_range=None)

        period = HedgeSettings(config, [HedgeFactory()]).prohibition_period

        assert period is None


class TestHedgeSettingsQueries:
    """The spatial lookup runs once per project, whatever the settings read."""

    def test_no_hedges_costs_no_query(self, django_assert_num_queries):
        """A project without hedges to remove costs no database round trip."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)

        with django_assert_num_queries(0):
            values = HedgeSettings(config, []).value_by_hedge("prohibition_range")

        assert values == {}

    def test_no_areas_skips_the_spatial_query(self, django_assert_num_queries):
        """A config without areas only pays for loading its areas."""
        config = make_config()
        hedge = HedgeFactory()

        with django_assert_num_queries(1):
            HedgeSettings(config, [hedge]).value_by_hedge("prohibition_range")

    def test_first_read_costs_two_queries(self, django_assert_num_queries):
        """Loading the areas and the spatial lookup, whatever the hedge count."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)
        hedges = [HedgeFactory() for _ in range(5)]

        with django_assert_num_queries(2):
            HedgeSettings(config, hedges).value_by_hedge("prohibition_range")

    def test_later_reads_cost_no_query(self, django_assert_num_queries):
        """Every setting reuses the lookup done on first read."""
        config = make_config()
        make_area(config, AROUND_DEFAULT_HEDGE, prohibition_range=AREA_RANGE)
        hedge_settings = HedgeSettings(config, [HedgeFactory()])
        hedge_settings.value_by_hedge("prohibition_range")

        with django_assert_num_queries(0):
            hedge_settings.value_by_hedge("prohibition_range")
