"""The anonymization SQL functions must match the application code.

bin/sql/functions.sql copies some application rules so the stats copy can be
computed without Django. These tests run both on the same hedges.
"""

import json

import pytest
from django.conf import settings
from django.db import connection

from envergo.hedges.models import Hedge

pytestmark = pytest.mark.django_db

FUNCTIONS_SQL = settings.ROOT_DIR / "bin" / "sql" / "functions.sql"

LAT_LNGS = [
    {"lat": 43.687177253462714, "lng": 3.58479488061279},
    {"lat": 43.687301385409, "lng": 3.5859104885342323},
]


@pytest.fixture
def sql_functions():
    with connection.cursor() as cursor:
        cursor.execute(FUNCTIONS_SQL.read_text())

    def call(function, hedge):
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT pg_temp.{function}(%s::jsonb)", [json.dumps(hedge)])
            return cursor.fetchone()[0]

    return call


def hedge_dict(additional_data, lat_lngs=LAT_LNGS):
    return {
        "id": "D1",
        "type": "TO_REMOVE",
        "latLngs": lat_lngs,
        "additionalData": additional_data,
    }


@pytest.mark.parametrize(
    "additional_data",
    [
        None,
        {},
        {"type_haie": "mixte"},
        {"type_haie": "degradee", "bord_batiment": False},
        {"type_haie": "mixte", "bord_batiment": True},
        {"type_haie": "arbustive", "parc_jardin": True},
        {"type_haie": "buissonnante", "place_publique": True},
        {"type_haie": "mixte", "place_publique": False, "parc_jardin": False},
        {"type_haie": "mixte", "bord_voie": True},
        {"type_haie": "alignement"},
        {"type_haie": "alignement", "bord_voie": True},
        {"type_haie": "alignement", "bord_voie": False},
        {"type_haie": "alignement", "bord_voie": None},
        {"type_haie": "alignement", "bord_voie": True, "parc_jardin": True},
        {"type_haie": "alignement", "bord_voie": False, "bord_batiment": True},
        {"type_haie": "mixte", "bord_batiment": ""},
        {"type_haie": "mixte", "bord_batiment": "oui"},
        {"type_haie": "mixte", "bord_batiment": 0},
        {"type_haie": "mixte", "bord_batiment": 1},
        {"type_haie": "mixte", "bord_batiment": []},
        {"type_haie": "mixte", "bord_batiment": ["x"]},
        {"type_haie": "alignement", "bord_voie": ""},
        {"type_haie": "alignement", "bord_voie": {}},
    ],
)
def test_hedge_intrinsic_category_matches_python(sql_functions, additional_data):
    hedge = hedge_dict(additional_data)

    expected = Hedge(**hedge).category

    assert sql_functions("hedge_intrinsic_category", hedge) == expected


@pytest.mark.parametrize(
    "lat_lngs",
    [
        LAT_LNGS,
        LAT_LNGS + [{"lat": 43.69, "lng": 3.59}, {"lat": 43.70, "lng": 3.57}],
        [{"lat": 48.85, "lng": 2.35}, {"lat": 43.30, "lng": 5.37}],
        [{"lat": 47.2, "lng": -1.55}, {"lat": 47.2, "lng": -1.55}],
    ],
)
def test_hedge_length_matches_python(sql_functions, lat_lngs):
    hedge = hedge_dict({}, lat_lngs)

    expected = Hedge(**hedge).length

    assert sql_functions("hedge_length", hedge) == pytest.approx(expected, abs=1e-3)


@pytest.mark.parametrize("lat_lngs", [None, [], [{"lat": 47.2, "lng": -1.55}]])
def test_hedge_length_is_null_below_two_points(sql_functions, lat_lngs):
    hedge = hedge_dict({}, lat_lngs)

    assert sql_functions("hedge_length", hedge) is None
