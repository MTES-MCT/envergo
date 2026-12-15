import pytest
from django.contrib.gis.geos import LineString, MultiPolygon, Polygon

from envergo.geodata.models import MAP_TYPES, IntersectingMaps, Zone
from envergo.geodata.tests.factories import MapFactory, ZoneFactory

pytestmark = pytest.mark.django_db

EPSG_WGS84 = 4326

# A rectangle in southern France.
ZONE_A_POLY = Polygon(
    ((2.9, 42.9), (4.1, 42.9), (4.1, 43.8), (2.9, 43.8), (2.9, 42.9)),
    srid=EPSG_WGS84,
)

# A rectangle sharing zone A's eastern edge.
ZONE_EAST_OF_A_POLY = Polygon(
    ((4.1, 42.9), (5.3, 42.9), (5.3, 43.8), (4.1, 43.8), (4.1, 42.9)),
    srid=EPSG_WGS84,
)

# Hedge lines. The gap lies north of zone A.
LINE_IN_A = LineString((3.4, 43.3), (3.6, 43.3), srid=EPSG_WGS84)
LINE_FROM_A_INTO_GAP = LineString((3.5, 43.7), (3.5, 43.85), srid=EPSG_WGS84)
LINE_IN_GAP = LineString((3.4, 43.85), (3.6, 43.85), srid=EPSG_WGS84)
LINE_ACROSS_A_AND_EAST = LineString((4.0, 43.3), (4.2, 43.3), srid=EPSG_WGS84)


def make_config_area_map(*polygons):
    """Create a config area Map with one zone per polygon."""
    area_map = MapFactory(map_type=MAP_TYPES.config_area, zones=[])
    for polygon in polygons:
        ZoneFactory(map=area_map, geometry=MultiPolygon([polygon]))
    return area_map


class TestFindIntersectingMaps:
    """Tests for Zone.objects.find_intersecting_maps()."""

    def test_line_inside_a_map_is_fully_covered(self):
        """A line within one map's zones crosses that map only."""
        area_map = make_config_area_map(ZONE_A_POLY)

        result = Zone.objects.find_intersecting_maps({"h1": LINE_IN_A}, [area_map.id])

        assert result == {"h1": IntersectingMaps({area_map.id}, True)}

    def test_line_leaving_a_map_is_not_fully_covered(self):
        """A line partly outside every map still lists the map it crosses."""
        area_map = make_config_area_map(ZONE_A_POLY)

        result = Zone.objects.find_intersecting_maps(
            {"h1": LINE_FROM_A_INTO_GAP}, [area_map.id]
        )

        assert result == {"h1": IntersectingMaps({area_map.id}, False)}

    def test_line_across_adjacent_maps_is_covered_by_both(self):
        """Two touching maps together cover a line running from one into the other."""
        west_map = make_config_area_map(ZONE_A_POLY)
        east_map = make_config_area_map(ZONE_EAST_OF_A_POLY)

        result = Zone.objects.find_intersecting_maps(
            {"h1": LINE_ACROSS_A_AND_EAST}, [west_map.id, east_map.id]
        )

        assert result == {"h1": IntersectingMaps({west_map.id, east_map.id}, True)}

    def test_line_crossing_no_map_gets_no_maps(self):
        """A line outside every map is kept in the result, crossing nothing."""
        area_map = make_config_area_map(ZONE_A_POLY)

        result = Zone.objects.find_intersecting_maps({"h1": LINE_IN_GAP}, [area_map.id])

        assert result == {"h1": IntersectingMaps(set(), False)}

    def test_maps_not_requested_are_ignored(self):
        """Only the given maps count, whatever else the line crosses."""
        requested_map = make_config_area_map(ZONE_A_POLY)
        make_config_area_map(ZONE_EAST_OF_A_POLY)

        result = Zone.objects.find_intersecting_maps(
            {"h1": LINE_ACROSS_A_AND_EAST}, [requested_map.id]
        )

        assert result == {"h1": IntersectingMaps({requested_map.id}, False)}

    def test_no_lines_skips_the_query(self, django_assert_num_queries):
        """An empty VALUES list is invalid SQL, so no lines must skip the query."""
        area_map = make_config_area_map(ZONE_A_POLY)

        with django_assert_num_queries(0):
            result = Zone.objects.find_intersecting_maps({}, [area_map.id])

        assert result == {}
