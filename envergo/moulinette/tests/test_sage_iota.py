import pytest

from envergo.moulinette.models import MoulinetteAmenagement
from envergo.moulinette.tests.factories import (
    ConfigAmenagementFactory,
    CriterionFactory,
    PerimeterFactory,
    RegulationFactory,
)
from envergo.moulinette.tests.utils import make_amenagement_data, setup_loi_sur_leau

EVALUATORS = [
    "envergo.moulinette.regulations.sage.ImpactZoneHumideIOTA",
    "envergo.moulinette.regulations.sage.ImpactZoneHumideIOTAStrict",
]


@pytest.fixture(params=EVALUATORS)
def sage_iota_criterion(request, france_map):  # noqa
    ConfigAmenagementFactory(is_activated=True)
    setup_loi_sur_leau(france_map, include_optional=False)
    regulation = RegulationFactory(regulation="sage", has_perimeters=True, weight=2)
    perimeter = PerimeterFactory(
        name="Sage IOTA", activation_map=france_map, regulations=[regulation]
    )
    return CriterionFactory(
        title="Interdiction impact ZH si IOTA",
        regulation=regulation,
        perimeter=perimeter,
        evaluator=request.param,
        evaluator_settings={"exceptions": ""},
        activation_map=france_map,
    )


def test_iota_soumis_with_created_surface_is_interdit(sage_iota_criterion):
    data = make_amenagement_data(created_surface=1000, final_surface=1000)
    moulinette = MoulinetteAmenagement(data)
    moulinette.catalog["wetlands_within_25m"] = True
    moulinette.catalog["forbidden_wetlands_within_25m"] = True
    moulinette.evaluate()

    assert moulinette.loi_sur_leau.result in ("soumis", "soumis_ou_pac")
    assert moulinette.sage.interdiction_impact_zh_iota.result == "interdit"
    assert moulinette.sage.result == "interdit"


def test_iota_soumis_without_created_surface_is_non_soumis(sage_iota_criterion):
    """Project subject to IOTA (flood zone) creating no surface in a wetland."""
    data = make_amenagement_data(
        created_surface=0, existing_surface=1000, final_surface=1000
    )
    moulinette = MoulinetteAmenagement(data)
    moulinette.catalog["flood_zones_within_12m"] = True
    moulinette.catalog["forbidden_wetlands_within_25m"] = True
    moulinette.evaluate()

    assert moulinette.loi_sur_leau.result in ("soumis", "soumis_ou_pac")
    assert (
        moulinette.sage.interdiction_impact_zh_iota.result_code
        == "non_soumis_zero_impact"
    )
    assert moulinette.sage.result == "non_soumis"


def test_outside_wetlands_without_created_surface_is_non_soumis_dehors(
    sage_iota_criterion,
):
    data = make_amenagement_data(
        created_surface=0, existing_surface=1000, final_surface=1000
    )
    moulinette = MoulinetteAmenagement(data)
    moulinette.catalog["flood_zones_within_12m"] = True
    moulinette.evaluate()

    assert moulinette.loi_sur_leau.result in ("soumis", "soumis_ou_pac")
    assert (
        moulinette.sage.interdiction_impact_zh_iota.result_code == "non_soumis_dehors"
    )
    assert moulinette.sage.result == "non_soumis"
