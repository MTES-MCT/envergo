import pytest

from envergo.moulinette.models import MoulinetteAmenagement, Regulation
from envergo.moulinette.tests.factories import (
    ConfigAmenagementFactory,
    CriterionFactory,
    RegulationFactory,
)
from envergo.moulinette.tests.utils import make_amenagement_data


@pytest.fixture
def evalenv_regulation() -> Regulation:
    return RegulationFactory(regulation="eval_env")


@pytest.fixture
def n2000_regulation() -> Regulation:
    return RegulationFactory(regulation="natura2000")


@pytest.fixture(autouse=True)
def evalenv_criteria(france_map, evalenv_regulation, n2000_regulation):  # noqa
    ConfigAmenagementFactory(
        is_activated=True,
        ddtm_water_police_email="ddtm_email_test@example.org",
    )
    criteria = [
        CriterionFactory(
            title="Evaluation environnementale",
            regulation=evalenv_regulation,
            evaluator="envergo.moulinette.regulations.evalenv.Emprise",
            activation_map=france_map,
        ),
        CriterionFactory(
            title="ICPE",
            regulation=evalenv_regulation,
            evaluator="envergo.moulinette.regulations.evalenv.ICPE",
            activation_map=france_map,
        ),
        CriterionFactory(
            title="EE",
            regulation=n2000_regulation,
            evaluator="envergo.moulinette.regulations.natura2000.EvalEnv",
            activation_map=france_map,
        ),
    ]
    return criteria


@pytest.fixture
def icpe_e_n2000_criterion(france_map, n2000_regulation):
    return CriterionFactory(
        title="ICPE E en site N2000",
        regulation=n2000_regulation,
        evaluator="envergo.moulinette.regulations.natura2000.IcpeEInNatura2000",
        activation_map=france_map,  # in reality it would be activated only on N2000 map of each department
    )


def _moulinette(footprint, **extra):
    """Build a moulinette with Mouais coordinates and evalenv fields."""
    defaults = {
        "emprise": footprint,
        "zone_u": "non",
        "surface_plancher_sup_thld": "oui",
        "is_lotissement": "non",
        "terrain_assiette": 150000,
    }
    defaults.update(extra)
    data = make_amenagement_data(
        created_surface=footprint,
        final_surface=footprint,
        **defaults,
    )
    return MoulinetteAmenagement(data)


def test_ein_if_evalenv_systematique():
    moulinette = _moulinette(40000)

    assert moulinette.eval_env.emprise.result == "systematique"
    assert moulinette.natura2000.eval_env.result_code == "soumis_systematique"
    assert moulinette.natura2000.eval_env.result == "soumis"
    assert moulinette.natura2000.result == "soumis"


def test_ein_if_evalenv_cas_par_cas():
    moulinette = _moulinette(40000, zone_u="oui")

    assert moulinette.eval_env.emprise.result == "cas_par_cas"
    assert moulinette.natura2000.eval_env.result_code == "soumis_cas_par_cas"
    assert moulinette.natura2000.eval_env.result == "soumis"
    assert moulinette.natura2000.result == "soumis"


def test_no_ein_if_evalenv_cas_par_cas_because_icpe_only():
    """
    No EIN should be asked if evalenv is "cas_par_cas" just because ICPE
    """
    icpe_fields = {
        "evalenv_icpe-activate": "on",
        "evalenv_icpe-icpe_projet": "creation",
        "evalenv_icpe-icpe_regime": "enregistrement",
    }
    moulinette = _moulinette(5, **icpe_fields)

    assert moulinette.eval_env.result == "cas_par_cas_icpe"
    assert moulinette.natura2000.eval_env.result_code == "non_soumis"
    assert moulinette.natura2000.eval_env.result == "non_soumis"
    assert moulinette.natura2000.result == "non_soumis"


def test_ein_if_evalenv_cas_par_cas_for_icpe_and_another_factor():
    """
    If evalenv is "cas_par_cas" for another reason than just "ICPE", an EIN is asked.
    """
    icpe_fields = {
        "evalenv_icpe-activate": "on",
        "evalenv_icpe-icpe_projet": "creation",
        "evalenv_icpe-icpe_regime": "enregistrement",
    }
    # this moulinette yiels "cas par cas" because of footprint + icpe E:
    moulinette = _moulinette(40000, zone_u="oui", **icpe_fields)

    assert moulinette.eval_env.emprise.result == "cas_par_cas"
    assert moulinette.natura2000.eval_env.result_code == "soumis_cas_par_cas"
    assert moulinette.natura2000.eval_env.result == "soumis"
    assert moulinette.natura2000.result == "soumis"


def test_ein_if_evalenv_for_icpe_e_in_natura2000(icpe_e_n2000_criterion):
    """
    If evalenv is cas_par_cas only because ICPE,
    but project takes place in a N2000 zone, then an EIN is still asked.
    """
    icpe_fields = {
        "evalenv_icpe-activate": "on",
        "evalenv_icpe-icpe_projet": "creation",
        "evalenv_icpe-icpe_regime": "enregistrement",
    }
    moulinette = _moulinette(5, **icpe_fields)
    assert moulinette.eval_env.result == "cas_par_cas_icpe"
    assert moulinette.natura2000.eval_env.result_code == "non_soumis"
    assert moulinette.natura2000.eval_env.result == "non_soumis"
    assert moulinette.natura2000.icpe_e_site_n2000.result_code == "soumis"
    assert moulinette.natura2000.result == "soumis"


def test_no_ein_if_evalenv_non_soumis():
    moulinette = _moulinette(5)

    assert moulinette.eval_env.emprise.result == "non_soumis"
    assert moulinette.natura2000.eval_env.result_code == "non_soumis"
    assert moulinette.natura2000.eval_env.result == "non_soumis"
    assert moulinette.natura2000.result == "non_soumis"
