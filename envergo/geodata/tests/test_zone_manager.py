import pytest
from django.contrib.gis.geos import LineString, MultiPolygon, Point, Polygon

from envergo.geodata.models import MAP_TYPES, IntersectingMaps, Zone
from envergo.geodata.tests.factories import MapFactory, ZoneFactory

pytestmark = pytest.mark.django_db

EPSG_WGS84 = 4326

# Two non-overlapping rectangles in southern France.
ZONE_A_POLY = Polygon(
    ((2.9, 42.9), (4.1, 42.9), (4.1, 43.8), (2.9, 43.8), (2.9, 42.9)),
    srid=EPSG_WGS84,
)
ZONE_B_POLY = Polygon(
    ((2.9, 43.9), (4.1, 43.9), (4.1, 44.8), (2.9, 44.8), (2.9, 43.9)),
    srid=EPSG_WGS84,
)

# A point inside zone A, one inside zone B, and one outside both.
POINT_IN_A = Point(3.5, 43.3, srid=EPSG_WGS84)
POINT_IN_B = Point(3.5, 44.3, srid=EPSG_WGS84)
POINT_OUTSIDE = Point(10.0, 60.0, srid=EPSG_WGS84)

# A rectangle sharing zone A's eastern edge.
ZONE_EAST_OF_A_POLY = Polygon(
    ((4.1, 42.9), (5.3, 42.9), (5.3, 43.8), (4.1, 43.8), (4.1, 42.9)),
    srid=EPSG_WGS84,
)

# Hedge lines. The gap lies between zones A and B.
LINE_IN_A = LineString((3.4, 43.3), (3.6, 43.3), srid=EPSG_WGS84)
LINE_FROM_A_INTO_GAP = LineString((3.5, 43.7), (3.5, 43.85), srid=EPSG_WGS84)
LINE_ACROSS_A_AND_EAST = LineString((4.0, 43.3), (4.2, 43.3), srid=EPSG_WGS84)


def make_zonage_map(zones, dept_code="44"):
    """Create a zonage Map with the given zone geometries and attributes.

    ``zones`` is a list of ``(MultiPolygon, attributes_dict)`` tuples.
    """
    zonage_map = MapFactory(
        map_type=MAP_TYPES.zonage, departments=[dept_code], zones=[]
    )
    created = []
    for geometry, attributes in zones:
        zone = ZoneFactory(map=zonage_map, geometry=geometry, attributes=attributes)
        created.append(zone)
    return created


def make_config_area_map(*polygons):
    """Create a config area Map with one zone per polygon."""
    area_map = MapFactory(map_type=MAP_TYPES.config_area, zones=[])
    for polygon in polygons:
        ZoneFactory(map=area_map, geometry=MultiPolygon([polygon]))
    return area_map


class TestFindCovering:
    """Tests for Zone.objects.find_covering()."""

    def test_single_point_in_zone(self):
        """A point inside a zone is matched to that zone."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_covering({"p1": POINT_IN_A}, MAP_TYPES.zonage, "44")
        assert "p1" in result
        assert result["p1"].pk == zones[0].pk

    def test_multiple_points_in_different_zones(self):
        """Each point is matched to its own covering zone."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
                (MultiPolygon([ZONE_B_POLY]), {"identifiant_zone": "B"}),
            ]
        )
        result = Zone.objects.find_covering(
            {"p1": POINT_IN_A, "p2": POINT_IN_B}, MAP_TYPES.zonage, "44"
        )
        assert result["p1"].pk == zones[0].pk
        assert result["p2"].pk == zones[1].pk

    def test_point_outside_all_zones_is_absent(self):
        """A point outside all zones does not appear in the result."""
        make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_covering(
            {"p1": POINT_OUTSIDE}, MAP_TYPES.zonage, "44"
        )
        assert "p1" not in result

    def test_mixed_matched_and_unmatched(self):
        """Only matched points appear in the result dict."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_covering(
            {"inside": POINT_IN_A, "outside": POINT_OUTSIDE},
            MAP_TYPES.zonage,
            "44",
        )
        assert result["inside"].pk == zones[0].pk
        assert "outside" not in result

    def test_wrong_department_returns_empty(self):
        """Zones for a different department are not matched."""
        make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_covering({"p1": POINT_IN_A}, MAP_TYPES.zonage, "99")
        assert result == {}

    def test_wrong_map_type_returns_empty(self):
        """Zones of a different map type are not matched."""
        make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_covering(
            {"p1": POINT_IN_A}, MAP_TYPES.zone_sensible_ep, "44"
        )
        assert result == {}


class TestFindCoveringMaps:
    """Tests for Zone.objects.find_covering_maps()."""

    def test_point_covered_by_two_maps_lists_both(self):
        """Overlapping maps all cover the point, not only the first found."""
        first_map = make_config_area_map(ZONE_A_POLY)
        second_map = make_config_area_map(ZONE_A_POLY)

        result = Zone.objects.find_covering_maps(
            {"p1": POINT_IN_A}, [first_map.id, second_map.id]
        )

        assert result == {"p1": {first_map.id, second_map.id}}

    def test_each_point_gets_its_own_maps(self):
        """A map only covers the points inside its zones."""
        map_a = make_config_area_map(ZONE_A_POLY)
        map_b = make_config_area_map(ZONE_B_POLY)

        result = Zone.objects.find_covering_maps(
            {"p1": POINT_IN_A, "p2": POINT_IN_B}, [map_a.id, map_b.id]
        )

        assert result == {"p1": {map_a.id}, "p2": {map_b.id}}

    def test_point_outside_all_maps_is_absent(self):
        """A point no map covers does not appear in the result."""
        area_map = make_config_area_map(ZONE_A_POLY)

        result = Zone.objects.find_covering_maps(
            {"inside": POINT_IN_A, "outside": POINT_OUTSIDE}, [area_map.id]
        )

        assert result == {"inside": {area_map.id}}

    def test_maps_not_requested_are_ignored(self):
        """Only the given maps count, whatever else covers the point."""
        requested_map = make_config_area_map(ZONE_B_POLY)
        make_config_area_map(ZONE_A_POLY)

        result = Zone.objects.find_covering_maps({"p1": POINT_IN_A}, [requested_map.id])

        assert result == {}

    def test_map_covering_a_point_twice_is_listed_once(self):
        """Overlapping zones inside one map still name that map once."""
        area_map = make_config_area_map(ZONE_A_POLY, ZONE_A_POLY)

        result = Zone.objects.find_covering_maps({"p1": POINT_IN_A}, [area_map.id])

        assert result == {"p1": {area_map.id}}

    def test_no_centroids_skips_the_query(self, django_assert_num_queries):
        """A project without hedges costs no database round trip."""
        area_map = make_config_area_map(ZONE_A_POLY)

        with django_assert_num_queries(0):
            result = Zone.objects.find_covering_maps({}, [area_map.id])

        assert result == {}

    def test_no_maps_skips_the_query(self, django_assert_num_queries):
        """A config without areas costs no database round trip."""
        make_config_area_map(ZONE_A_POLY)

        with django_assert_num_queries(0):
            result = Zone.objects.find_covering_maps({"p1": POINT_IN_A}, [])

        assert result == {}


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


class TestFindNearest:
    """Tests for Zone.objects.find_nearest()."""

    def test_point_inside_zone_returns_that_zone(self):
        """A point inside a zone is found as nearest (distance ~0)."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_nearest(POINT_IN_A, MAP_TYPES.zonage, "44", 50_000)
        assert result is not None
        assert result.pk == zones[0].pk

    def test_nearby_point_within_cap(self):
        """A point near (but outside) a zone is matched within the distance cap."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        # Just north of zone A's boundary (43.8), within 50 km.
        nearby = Point(3.5, 43.85, srid=EPSG_WGS84)
        result = Zone.objects.find_nearest(nearby, MAP_TYPES.zonage, "44", 50_000)
        assert result is not None
        assert result.pk == zones[0].pk

    def test_distant_point_beyond_cap_returns_none(self):
        """A point far beyond the distance cap returns None."""
        make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_nearest(
            POINT_OUTSIDE, MAP_TYPES.zonage, "44", 50_000
        )
        assert result is None

    def test_returns_closest_when_multiple_zones(self):
        """When multiple zones are within range, the closest one is returned."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
                (MultiPolygon([ZONE_B_POLY]), {"identifiant_zone": "B"}),
            ]
        )
        # Between the two zones but closer to B (43.8 < 43.88 < 43.9).
        between = Point(3.5, 43.88, srid=EPSG_WGS84)
        result = Zone.objects.find_nearest(between, MAP_TYPES.zonage, "44", 50_000)
        assert result is not None
        assert result.pk == zones[1].pk

    def test_wrong_department_returns_none(self):
        """Zones for a different department are not considered."""
        make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_nearest(POINT_IN_A, MAP_TYPES.zonage, "99", 50_000)
        assert result is None


class TestFindNearestBatch:
    """Tests for Zone.objects.find_nearest_batch()."""

    def test_single_unmatched_point(self):
        """A single point near a zone is matched."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        nearby = Point(3.5, 43.85, srid=EPSG_WGS84)
        result = Zone.objects.find_nearest_batch(
            {"p1": nearby}, MAP_TYPES.zonage, "44", 50_000
        )
        assert result["p1"].pk == zones[0].pk

    def test_multiple_points_matched_to_nearest(self):
        """Each point is matched to its closest zone."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
                (MultiPolygon([ZONE_B_POLY]), {"identifiant_zone": "B"}),
            ]
        )
        near_a = Point(3.5, 43.85, srid=EPSG_WGS84)
        near_b = Point(3.5, 44.85, srid=EPSG_WGS84)
        result = Zone.objects.find_nearest_batch(
            {"pa": near_a, "pb": near_b}, MAP_TYPES.zonage, "44", 50_000
        )
        assert result["pa"].pk == zones[0].pk
        assert result["pb"].pk == zones[1].pk

    def test_point_beyond_cap_is_absent(self):
        """A point beyond the distance cap does not appear in the result."""
        make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_nearest_batch(
            {"p1": POINT_OUTSIDE}, MAP_TYPES.zonage, "44", 50_000
        )
        assert "p1" not in result

    def test_empty_centroids_returns_empty(self):
        """An empty input dict returns an empty result."""
        make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        result = Zone.objects.find_nearest_batch({}, MAP_TYPES.zonage, "44", 50_000)
        assert result == {}

    def test_mixed_matched_and_unmatched(self):
        """Only points within range appear in the result."""
        zones = make_zonage_map(
            [
                (MultiPolygon([ZONE_A_POLY]), {"identifiant_zone": "A"}),
            ]
        )
        nearby = Point(3.5, 43.85, srid=EPSG_WGS84)
        result = Zone.objects.find_nearest_batch(
            {"near": nearby, "far": POINT_OUTSIDE},
            MAP_TYPES.zonage,
            "44",
            50_000,
        )
        assert result["near"].pk == zones[0].pk
        assert "far" not in result
