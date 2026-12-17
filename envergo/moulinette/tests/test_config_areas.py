from datetime import date

import pytest
from django.db.backends.postgresql.psycopg_any import DateRange

from envergo.geodata.tests.factories import Department34Factory
from envergo.hedges.tests.factories import HedgeFactory
from envergo.moulinette.config_areas import HedgeSettings
from envergo.moulinette.tests.factories import (
    CROSSING_DEFAULT_AREA,
    EAST_OF_DEFAULT_AREA,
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
        area = ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory()

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [(AREA_RANGE, area)]}

    def test_hedge_outside_every_area_takes_the_department_value(self):
        """Outside every area, the department value applies, not the nearest area's."""
        config = make_config()
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory(latLngs=OUTSIDE_DEFAULT_AREA)

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [(DEPARTMENT_RANGE, None)]}

    def test_other_config_areas_are_ignored(self):
        """Only the config's own areas apply."""
        config = make_config()
        other_config = DCConfigHaieFactory(department=Department34Factory())
        ConfigHaieAreaFactory(config=other_config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory()

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [(DEPARTMENT_RANGE, None)]}

    def test_hedge_crossing_an_area_border_takes_both_values(self):
        """The part of the hedge outside the area falls under the department."""
        config = make_config()
        area = ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        hedge = HedgeFactory(latLngs=CROSSING_DEFAULT_AREA)

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [(AREA_RANGE, area), (DEPARTMENT_RANGE, None)]}

    def test_hedge_across_two_adjacent_areas_takes_both_area_values(self):
        """A hedge fully inside the areas takes no department value."""
        config = make_config()
        area = ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        other_area = ConfigHaieAreaFactory(
            config=config,
            prohibition_range=OTHER_AREA_RANGE,
            map__zones__geometry=EAST_OF_DEFAULT_AREA,
        )
        hedge = HedgeFactory(latLngs=CROSSING_DEFAULT_AREA)

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {
            hedge.id: [(AREA_RANGE, area), (OTHER_AREA_RANGE, other_area)]
        }

    def test_area_leaving_the_setting_blank_does_not_cover_the_hedge(self):
        """Only areas filling the setting keep the department value away."""
        config = make_config()
        area = ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        ConfigHaieAreaFactory(
            config=config,
            prohibition_range=None,
            map__zones__geometry=EAST_OF_DEFAULT_AREA,
        )
        hedge = HedgeFactory(latLngs=CROSSING_DEFAULT_AREA)

        values = HedgeSettings(config, [hedge]).values_by_hedge("prohibition_range")

        assert values == {hedge.id: [(AREA_RANGE, area), (DEPARTMENT_RANGE, None)]}


class TestHedgeSettingsQueries:
    """The areas load once. Each setting read costs one spatial query."""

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
