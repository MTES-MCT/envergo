import logging
from datetime import date

import pytest
from django.db.backends.postgresql.psycopg_any import DateRange

from envergo.geodata.tests.factories import Department34Factory
from envergo.hedges.tests.factories import HedgeFactory
from envergo.moulinette.config_areas import HedgeSettings
from envergo.moulinette.tests.factories import (
    OUTSIDE_DEFAULT_AREA,
    ConfigHaieAreaFactory,
    DCConfigHaieFactory,
)

pytestmark = pytest.mark.django_db

DEPARTMENT_RANGE = DateRange(date(2027, 3, 1), date(2027, 8, 1))
AREA_RANGE = DateRange(date(2027, 3, 15), date(2027, 9, 1))
OTHER_AREA_RANGE = DateRange(date(2027, 4, 1), date(2027, 10, 1))


def make_config():
    """Create a haie config with a department prohibition range."""
    return DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)


class TestValuesByHedge:
    """Tests for HedgeSettings.values_by_hedge()."""

    def test_hedge_inside_an_area_takes_the_area_value(self):
        """An area overrides the department value over its zones."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory()

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [AREA_RANGE]}

    def test_hedge_outside_every_area_takes_the_department_value(self):
        """Outside every area, the department value applies, not the nearest area's."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory(latLngs=OUTSIDE_DEFAULT_AREA)

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [DEPARTMENT_RANGE]}

    def test_area_leaving_the_setting_blank_keeps_the_department_value(self):
        """An area only overrides the settings it fills in."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=None)
        hedge = HedgeFactory()

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [DEPARTMENT_RANGE]}

    def test_other_config_areas_are_ignored(self):
        """Only the config's own areas apply."""
        config = make_config()
        other_config = DCConfigHaieFactory(department=Department34Factory())
        ConfigHaieAreaFactory(config=other_config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory()

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [DEPARTMENT_RANGE]}

    def test_overlapping_areas_keep_the_lowest_id_and_log_an_error(self, caplog):
        """Overlaps are a data error, so the choice must be stable and reported."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=OTHER_AREA_RANGE)
        hedge = HedgeFactory()

        with caplog.at_level(logging.ERROR):
            values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [AREA_RANGE]}
        assert "overlap" in caplog.text

    def test_overlap_with_an_area_leaving_the_setting_blank_is_fine(self, caplog):
        """Areas may overlap when they override different settings."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=None)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory()

        with caplog.at_level(logging.ERROR):
            values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [AREA_RANGE]}
        assert caplog.text == ""


class TestHedgeSettingsQueries:
    """The spatial lookup runs once per project, whatever the settings read."""

    def test_no_hedges_costs_no_query(self, django_assert_num_queries):
        """A project without hedges to remove costs no database round trip."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)

        with django_assert_num_queries(0):
            values = HedgeSettings(config, []).values_by_hedge("prohibition_range")

        assert values == {}

    def test_no_areas_skips_the_spatial_query(self, django_assert_num_queries):
        """A config without areas only pays for loading its areas."""
        config = make_config()
        hedge = HedgeFactory()

        with django_assert_num_queries(1):
            HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

    def test_first_read_costs_two_queries(self, django_assert_num_queries):
        """Loading the areas and the spatial lookup, whatever the hedge count."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedges = [HedgeFactory() for _ in range(5)]

        with django_assert_num_queries(2):
            HedgeSettings(config, hedges).values_by_hedge("prohibition_range")

    def test_later_reads_cost_no_query(self, django_assert_num_queries):
        """Every setting reuses the lookup done on first read."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedge_settings = HedgeSettings(config, [HedgeFactory()])
        hedge_settings.values_by_hedge("prohibition_range")

        with django_assert_num_queries(0):
            hedge_settings.values_by_hedge("prohibition_range")
