import decimal
from datetime import date
from unittest.mock import patch
from urllib.parse import urlencode

import pytest
from django.contrib.gis.geos import MultiPolygon
from django.db.backends.postgresql.psycopg_any import DateRange
from django.urls import reverse

from envergo.analytics.models import Event
from envergo.geodata.tests.factories import DepartmentFactory, calvados_polygon
from envergo.hedges.models import HedgeCategory
from envergo.hedges.tests.factories import HedgeDataFactory, HedgeFactory
from envergo.moulinette.tests.factories import (
    ConfigHaieAreaFactory,
    CriterionFactory,
    DCConfigHaieFactory,
    PerimeterFactory,
    RegulationFactory,
    RUConfigHaieFactory,
)
from envergo.moulinette.tests.utils import (
    make_hedge_factory,
    prefill_density_cache,
    setup_ep_regime_unique,
)
from envergo.petitions.tests.factories import PetitionProjectFactory

pytestmark = pytest.mark.haie


HOME_TITLE = "Projet de destruction de haies ou alignements d'arbres"
FORM_ERROR = (
    "Nous n'avons pas pu traiter votre demande car le formulaire contient des erreurs."
)


@pytest.fixture(autouse=True)
def conditionnalite_pac_criteria(loire_atlantique_map):  # noqa
    regulation = RegulationFactory(
        regulation="conditionnalite_pac",
        evaluator="envergo.moulinette.regulations.conditionnalitepac.Bcae8Regulation",
    )
    criteria = [
        CriterionFactory(
            title="Bonnes conditions agricoles et environnementales - Fiche VIII",
            regulation=regulation,
            evaluator="envergo.moulinette.regulations.conditionnalitepac.Bcae8BeforeRu",
            activation_map=loire_atlantique_map,
            activation_mode="department_centroid",
        ),
    ]
    return criteria


def test_triage(client):
    DCConfigHaieFactory(department_doctrine_html="<h2>Doctrine du département</h2>")

    url = reverse("triage")
    params = "department=44"
    full_url = f"{url}?{params}"
    res = client.get(full_url)

    assert res.status_code == 200
    content = res.content.decode()
    assert "<h2>Doctrine du département</h2>" in content
    assert Event.objects.get(
        category="simulateur", event="localisation", metadata__user_type="anonymous"
    )

    # GIVEN an invalid department code
    params = "department=00"
    full_url = f"{url}?{params}"
    # WHEN visit triage form
    res = client.get(full_url)
    # THEN redirect to homepage
    assert res.status_code == 302
    assert res.url == "/#simulateur"


def test_triage_result(client):

    DCConfigHaieFactory(
        department_doctrine_html="<h2>Doctrine du département</h2>",
        hedge_maintenance_html="<h2>kikoo</h2>",
    )

    url = reverse("moulinette_result")
    params = "department=44&element=haie&travaux=entretien&contexte=non"
    full_url = f"{url}?{params}"
    res = client.get(full_url)

    assert res.status_code == 200
    content = res.content.decode()
    assert "Votre projet n'est pas encore pris en compte par le simulateur" in content
    assert "<h2>kikoo</h2>" in content
    assert Event.objects.get(
        category="simulateur", event="soumission_autre", metadata__user_type="anonymous"
    )

    params = "department=44&element=bosquet&travaux=entretien&contexte=non"
    full_url = f"{url}?{params}"
    res = client.get(full_url)

    assert res.status_code == 200
    content = res.content.decode()
    assert "Votre projet n'est pas encore pris en compte par le simulateur" in content
    assert "<h2>kikoo</h2>" in content

    params = "department=44&element=haie&travaux=destruction&contexte=non"
    full_url = f"{url}?{params}"
    res = client.get(full_url)

    assert res.status_code == 302
    assert res["Location"].startswith("/simulateur/formulaire/")

    # GIVEN an invalid department code
    params = "department=00&element=haie&travaux=destruction&contexte=non"
    full_url = f"{url}?{params}"
    # WHEN visit triage form
    res = client.get(full_url)
    # THEN redirect to homepage
    assert res.status_code == 302
    assert res.url == "/#simulateur"


def test_moulinette_form_exposes_the_petition_project_context(client):
    """The Haie form is petition-project aware, unlike the Amenagement one."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    url = reverse("moulinette_form")
    params = (
        "department=44&element=haie&travaux=destruction&contexte=non"
        f"&project_reference={project.reference}"
    )
    res = client.get(f"{url}?{params}")

    assert res.status_code == 200
    assert res.context["petition_project"].id == project.id
    assert project.reference in res.context["add_simulation_url"]


def test_moulinette_result_exposes_the_petition_project_context(client):
    """The result page gets the context from the mixin, with no call of its own."""
    DCConfigHaieFactory()
    hedges = HedgeDataFactory()
    project = PetitionProjectFactory()
    data = {
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "oui",
        "department": "44",
        "haies": hedges.id,
        "lineaire_total": 100,
        "transfert_parcelles": "non",
        "meilleur_emplacement": "non",
        "project_reference": project.reference,
    }
    url = reverse("moulinette_result")
    res = client.get(f"{url}?{urlencode(data)}")

    assert res.status_code == 200
    assert res.context["petition_project"].id == project.id
    assert project.reference in res.context["add_simulation_url"]


def test_moulinette_form_ignores_an_unknown_project_reference(client):
    """An unknown reference must degrade quietly, not break the page."""
    DCConfigHaieFactory()

    url = reverse("moulinette_form")
    params = (
        "department=44&element=haie&travaux=destruction&contexte=non"
        "&project_reference=NOPE"
    )
    res = client.get(f"{url}?{params}")

    assert res.status_code == 200
    assert "petition_project" not in res.context


def test_moulinette_form_without_a_project_reference(client):
    """The form is normally reached without any project at all."""
    DCConfigHaieFactory()

    url = reverse("moulinette_form")
    params = "department=44&element=haie&travaux=destruction&contexte=non"
    res = client.get(f"{url}?{params}")

    assert res.status_code == 200
    assert "petition_project" not in res.context


def test_moulinette_form_with_invalid_triage(client):

    DCConfigHaieFactory(
        department_doctrine_html="<h2>Doctrine du département</h2>",
        hedge_maintenance_html="<h2>kikoo</h2>",
    )

    url = reverse("moulinette_form")
    params = "department=44&element=haie"  # Missing the "travaux" value
    full_url = f"{url}?{params}"
    res = client.get(full_url, follow=True)

    assert len(res.redirect_chain) == 1
    assert res.redirect_chain[0][0].startswith("/simulateur/triage/")


def test_invalid_department_result(client):
    """Test simulation with querystring not valid department"""

    # GIVEN config haie and haies
    DCConfigHaieFactory()
    haies = HedgeDataFactory(
        hedges=[HedgeFactory(length=4, additionalData={"sur_parcelle_pac": False})]
    )

    # WHEN data has invalid department
    data = {
        "profil": "autre",
        "element": "haie",
        "motif": "amelioration_ecologique",
        "reimplantation": "remplacement",
        "localisation_pac": "non",
        "travaux": "destruction",
        "contexte": "non",
        "haies": str(haies.id),
        "department": "00",
    }
    # THEN result page redirect to home simulator
    url = reverse("moulinette_result")
    params = urlencode(data)
    full_url = f"{url}?{params}"
    res = client.get(full_url)
    assert res.status_code == 302
    assert res.url == "/#simulateur"


def test_debug_result(client):
    """WIP: Test for debug page.
    Missing fixtures criteria ep and pac for MoulinetteHaie"""

    DCConfigHaieFactory()
    haies = HedgeDataFactory(
        hedges=[HedgeFactory(length=4, additionalData__sur_parcelle_pac=False)]
    )

    data = {
        "profil": "autre",
        "element": "haie",
        "motif": "amelioration_ecologique",
        "reimplantation": "remplacement",
        "localisation_pac": "non",
        "travaux": "destruction",
        "contexte": "non",
        "haies": str(haies.id),
        "department": "44",
        "debug": "true",
    }
    url = reverse("moulinette_result")
    params = urlencode(data)
    full_url = f"{url}?{params}"
    res = client.get(full_url)

    assert res.status_code == 200
    # assertTemplateUsed(res, "haie/moulinette/result_debug.html")


@pytest.mark.parametrize(
    "prohibition_range,document_url,expected_text",
    (
        pytest.param(
            DateRange(date(2027, 3, 1), date(2027, 9, 1)),
            "https://example.org/carte.pdf",
            "interdits du 1er mars au 31 août inclus par arrêté préfectoral",
            id="period_wins_over_document",
        ),
        pytest.param(
            None,
            "https://example.org/carte.pdf",
            'href="https://example.org/carte.pdf"',
            id="document_without_period",
        ),
        pytest.param(
            None,
            "",
            "Pour les bénéficiaires des aides de la Politique Agricole Commune",
            id="neither_period_nor_document",
        ),
    ),
)
def test_maintenance_result_shows_the_prohibition_rule(
    client, prohibition_range, document_url, expected_text
):
    """Maintenance works show the period, else the prefectoral map, else the subsidy rules."""
    DCConfigHaieFactory(
        prohibition_range=prohibition_range,
        prohibition_range_document_url=document_url,
    )

    url = reverse("moulinette_result")
    params = "department=44&element=haie&travaux=entretien&contexte=non"
    res = client.get(f"{url}?{params}")

    assert expected_text in res.content.decode()


def test_debug_result_shows_the_prohibition_period(client):
    """The debug page shows the prohibition period of the simulated hedges."""
    DCConfigHaieFactory(prohibition_range=DateRange(date(2027, 3, 1), date(2027, 9, 1)))
    haies = HedgeDataFactory(
        hedges=[HedgeFactory(length=4, additionalData__sur_parcelle_pac=False)]
    )

    data = {
        "profil": "autre",
        "element": "haie",
        "motif": "amelioration_ecologique",
        "reimplantation": "remplacement",
        "localisation_pac": "non",
        "travaux": "destruction",
        "contexte": "non",
        "haies": str(haies.id),
        "department": "44",
        "debug": "true",
    }
    url = reverse("moulinette_result")
    res = client.get(f"{url}?{urlencode(data)}")

    assert "du 1er mars au 31 août inclus" in res.content.decode()


@patch("envergo.hedges.services.get_replantation_coefficient_by_category")
def test_result_d_view_with_R_gt_0(mock_R, client):
    DCConfigHaieFactory()
    hedges = HedgeDataFactory()
    data = {
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "oui",
        "department": "44",
        "haies": hedges.id,
        "lineaire_total": 100,
        "transfert_parcelles": "non",
        "meilleur_emplacement": "non",
    }
    url = reverse("moulinette_result")
    query = urlencode(data)
    mock_R.return_value = {HedgeCategory.hru: decimal.Decimal(1.0)}
    res = client.get(f"{url}?{query}")

    assert "Déposer une demande sans plantation" not in res.content.decode()
    assert Event.objects.get(
        category="simulateur", event="soumission_d", metadata__user_type="anonymous"
    )


@patch("envergo.hedges.services.get_replantation_coefficient_by_category")
def test_result_d_view_with_R_eq_0(mock_R, client):
    DCConfigHaieFactory()
    hedges = HedgeDataFactory()
    data = {
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "oui",
        "department": "44",
        "haies": hedges.id,
        "lineaire_total": 100,
        "transfert_parcelles": "non",
        "meilleur_emplacement": "non",
    }
    url = reverse("moulinette_result")
    query = urlencode(data)
    mock_R.return_value = {HedgeCategory.hru: decimal.Decimal(0.0)}
    res = client.get(f"{url}?{query}")

    # R should be 0
    assert "Déposer une demande sans plantation" in res.content.decode()


def test_result_d_view_non_soumis_with_r_gt_0(client):
    DCConfigHaieFactory()
    hedge_lt5m = HedgeFactory(
        latLngs=[
            {"lat": 49.37830760743562, "lng": 0.10241746902465822},
            {"lat": 49.37828490574639, "lng": 0.10244965553283693},
        ]
    )
    hedges = HedgeDataFactory(hedges=[hedge_lt5m])
    data = {
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "oui",
        "department": "44",
        "haies": hedges.id,
        "lineaire_total": 20000,
        "transfert_parcelles": "non",
        "meilleur_emplacement": "non",
    }
    url = reverse("moulinette_result")
    query = urlencode(data)
    res = client.get(f"{url}?{query}")

    assert "Déposer une demande sans plantation" not in res.content.decode()


@patch("envergo.hedges.services.get_replantation_coefficient_by_category")
def test_result_p_view(mock_R, client):
    DCConfigHaieFactory()
    hedges = HedgeDataFactory()
    data = {
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "oui",
        "department": "44",
        "haies": hedges.id,
        "lineaire_total": 100,
        "transfert_parcelles": "non",
        "meilleur_emplacement": "non",
    }
    url = reverse("moulinette_result_plantation")
    query = urlencode(data)
    mock_R.return_value = {HedgeCategory.hru: decimal.Decimal(0.0)}
    client.get(f"{url}?{query}")

    assert Event.objects.get(
        category="simulateur", event="soumission_p", metadata__user_type="anonymous"
    )


def test_result_d_view_shows_species_cortege(client, france_map):
    """The simulation result page shows the species cortege in the EP RU criterion result."""
    RUConfigHaieFactory()
    setup_ep_regime_unique(france_map)
    hedges = HedgeDataFactory(hedges=[make_hedge_factory(length=50)])
    prefill_density_cache(hedges, density=60)

    data = {
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "chemin_acces",
        "reimplantation": "replantation",
        "localisation_pac": "non",
        "department": "44",
        "haies": hedges.id,
        "lineaire_total": 100,
        "transfert_parcelles": "non",
        "meilleur_emplacement": "non",
    }
    url = reverse("moulinette_result")
    res = client.get(f"{url}?{urlencode(data)}", follow=True)

    assert res.status_code == 200
    content = res.content.decode()
    assert (
        "Cortège-type d'espèces protégées présentes dans les haies à détruire"
        in content
    )
    assert "Voir plus de détails" in content


def test_moulinette_post_form_error(client):
    DCConfigHaieFactory()
    url = reverse("moulinette_form")
    data = {
        "foo": "bar",
        "department": "44",
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
    }
    res = client.post(f"{url}?department=44&element=haie&travaux=destruction", data)

    assert res.status_code == 200
    assert HOME_TITLE in res.content.decode()
    assert FORM_ERROR in res.content.decode()
    error_event = Event.objects.get(
        category="erreur", event="formulaire-simu", metadata__user_type="anonymous"
    )
    assert "errors" in error_event.metadata
    assert error_event.metadata["errors"] == {
        "haies": [
            {
                "code": "required",
                "message": "Aucune haie n'a été saisie. Cliquez sur le bouton "
                "ci-dessus pour\n"
                "            localiser les haies à détruire.",
            }
        ],
        "localisation_pac": [
            {"code": "required", "message": "Ce champ est obligatoire."}
        ],
        "motif": [{"code": "required", "message": "Ce champ est obligatoire."}],
        "reimplantation": [
            {"code": "required", "message": "Ce champ est obligatoire."}
        ],
    }
    assert "data" in error_event.metadata
    assert error_event.metadata["data"] == data

    # GIVEN an url with mtm params
    res = client.post(
        f"{url}?department=44&element=haie&travaux=destruction&mtm_campaign=campaign",
        data,
    )
    # THEN mtm_keys are in event
    error_event = Event.objects.filter(
        category="erreur", event="formulaire-simu"
    ).last()
    assert "mtm_campaign" in error_event.metadata
    assert error_event.metadata["mtm_campaign"] == "campaign"


def test_moulinette_post_form_max_hedge_length_exceeded(client):
    """The form shows an error when hedges to remove exceed MAX_HEDGES_DRAWING_TO_REMOVE_TOTAL_LENGTH."""

    DCConfigHaieFactory()
    # Create a hedge longer than the default 10 km (10000 m) limit
    hedge = HedgeFactory(length=11000, additionalData__sur_parcelle_pac=False)
    hedges = HedgeDataFactory(hedges=[hedge])

    url = reverse("moulinette_form")
    triage = urlencode(
        {
            "department": "44",
            "element": "haie",
            "travaux": "destruction",
            "contexte": "non",
        }
    )
    data = {
        "department": "44",
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "non",
        "haies": str(hedges.id),
    }
    res = client.post(f"{url}?{triage}", data)

    assert res.status_code == 200
    assert FORM_ERROR in res.content.decode()
    error_event = Event.objects.get(
        category="erreur", event="formulaire-simu", metadata__user_type="anonymous"
    )
    assert "errors" in error_event.metadata
    haies_errors = error_event.metadata["errors"]["haies"]
    error_codes = [e["code"] for e in haies_errors]
    assert (
        "max_length_exceeded" in error_codes
    ), f"Expected 'max_length_exceeded' in {error_codes}"


def test_moulinette_post_form_hedge_length_within_limit(client):
    """No max length error when hedges to remove are within the limit."""

    DCConfigHaieFactory()
    hedge = HedgeFactory(length=5000, additionalData__sur_parcelle_pac=False)
    hedges = HedgeDataFactory(hedges=[hedge])

    url = reverse("moulinette_form")
    triage = urlencode(
        {
            "department": "44",
            "element": "haie",
            "travaux": "destruction",
            "contexte": "non",
        }
    )
    data = {
        "department": "44",
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "non",
        "haies": str(hedges.id),
    }
    client.post(f"{url}?{triage}", data)

    assert not Event.objects.filter(category="erreur", event="formulaire-simu").exists()


def test_moulinette_post_form_pac_selected_hedge_not_pac(client):
    """The form shows an error when PAC is selected but no hedge is within PAC area, and
    haies are listed in localisation des haies."""

    DCConfigHaieFactory()
    hedge = HedgeFactory(length=4, additionalData__sur_parcelle_pac=False)
    hedges = HedgeDataFactory(hedges=[hedge])
    triage = urlencode(
        {
            "department": "44",
            "element": "haie",
            "travaux": "destruction",
            "contexte": "non",
        }
    )
    data = {
        "department": "44",
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "oui",
        "haies": str(hedges.id),
    }

    url = reverse("moulinette_form")
    res = client.post(f"{url}?{triage}", data)

    assert "1 tracé" in res.content.decode()
    assert "Linéaire total" in res.content.decode()
    assert "Aucune haie saisie n’a été marquée sur parcelle PAC" in res.content.decode()


def test_result_p_view_with_hedges_to_remove_outside_department(client):
    """Test if a warning is displayed on result pages when hedges to remove are outside department"""

    # GIVEN a moulinette with at least an hedge to remove outside the department
    DCConfigHaieFactory()
    DepartmentFactory(department="14", geometry=MultiPolygon([calvados_polygon]))
    hedge_14 = HedgeFactory(
        latLngs=[
            {"lat": 49.37830760743562, "lng": 0.10241746902465822},
            {"lat": 49.37828490574639, "lng": 0.10244965553283693},
        ]
    )  # this hedge is in department 14
    hedges = HedgeDataFactory(hedges=[hedge_14])
    data = {
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "oui",
        "department": "44",  # department 44 is given
        "haies": hedges.id,
        "lineaire_total": 20000,
        "transfert_parcelles": "non",
        "meilleur_emplacement": "non",
    }
    url = reverse("moulinette_result")
    query = urlencode(data)

    # WHEN requesting the result plantation page
    res = client.get(f"{url}?{query}")

    # THEN the result page is displayed with a warning
    assert res.context["is_outside_department"]
    assert "Le projet est hors du département sélectionné" in res.content.decode()

    # Given hedges in department 44 and accross the department border
    hedge_44 = HedgeFactory(
        latLngs=[
            {"lat": 47.202984120693635, "lng": -1.7100316286087038},
            {"lat": 47.201198235567496, "lng": -1.7097365856170657},
        ]
    )
    hedge_44_85 = HedgeFactory(
        latLngs=[
            {"lat": 47.05281499678513, "lng": -1.2435150146484377},
            {"lat": 47.103783870991634, "lng": -1.1837768554687502},
        ]
    )
    hedges = HedgeDataFactory(hedges=[hedge_44, hedge_44_85])
    data["haies"] = hedges.id
    query = urlencode(data)

    # WHEN requesting the result plantation page
    res = client.get(f"{url}?{query}")

    # THEN the result page is displayed without warning
    assert not res.context["is_outside_department"]
    assert "Le projet est hors du département sélectionné" not in res.content.decode()


def test_confighaie_home_view(
    client,
    herault_department,  # noqa
    loire_atlantique_department,  # noqa
    haie_user,
    haie_coordinator_no_dept,
    haie_coordinator_44,
    admin_user,
):
    """Test config haie settings homepage view"""
    DCConfigHaieFactory(department=herault_department)
    DCConfigHaieFactory(department=loire_atlantique_department)
    url = reverse("confighaie_list")

    # GIVEN an anonymous visitor
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN response is redirection to login page
    content = response.content.decode()
    assert response.status_code == 302
    assert response.url.startswith("/comptes/connexion/")

    # GIVEN a connected user but not instructor
    client.force_login(haie_user)
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN response is 403
    assert response.status_code == 403
    # AND no confighaie is listed
    content = response.content.decode()
    assert "Loire-Atlantique (44)" not in content
    assert "Hérault (34)" not in content
    # AND text "you don't have the right" is displayed
    assert (
        "Vous n'avez pas les droits pour accéder aux pages de paramétrage du portail"
        in content
    )

    # GIVEN an instructor user with right to 0 department
    client.force_login(haie_coordinator_no_dept)
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN department config page is displayed
    content = response.content.decode()
    assert response.status_code == 200
    # AND no confighaie is listed
    content = response.content.decode()
    assert "Loire-Atlantique (44)" not in content
    assert "Hérault (34)" not in content
    # AND text "you don't have the right" is displayed
    assert (
        "Vous n'avez pas les droits pour accéder aux pages de paramétrage du portail"
        in content
    )

    # GIVEN an instructor user
    client.force_login(haie_coordinator_44)
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN department config page is displayed
    content = response.content.decode()
    assert response.status_code == 302
    assert response.url == "/parametrage/44/permanent/"

    # GIVEN an admin user
    client.force_login(admin_user)
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN department config page is displayed
    content = response.content.decode()
    assert response.status_code == 200
    assert "Loire-Atlantique (44)" in content
    assert "Hérault (34)" in content


def test_confighaie_settings_view(
    client,
    loire_atlantique_department,  # noqa
    herault_department,  # noqa
    haie_user,
    haie_user_44,
    haie_coordinator_44,
    admin_user,
):
    """Test config haie settings view"""

    # Create two config haie and a department without config haie associated
    DepartmentFactory(department="24")
    DCConfigHaieFactory(department=herault_department)
    DCConfigHaieFactory(department=loire_atlantique_department)
    admin_user.departments.add(loire_atlantique_department)
    url = reverse("confighaie_settings", kwargs={"department": "44"})

    # GIVEN an anonymous visitor
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN response is redirection to login page
    content = response.content.decode()
    assert response.status_code == 302

    # GIVEN a connected user with no right to department
    client.force_login(haie_user)
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN response is redirect to confighaie list view
    assert response.status_code == 403

    # GIVEN a connected user with right to department 44 but not instructor
    client.force_login(haie_user_44)
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN response is redirect to confighaie list view
    assert response.status_code == 403

    # GIVEN an instructor user
    client.force_login(haie_coordinator_44)
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN department config page is displayed because only one is displayed
    content = response.content.decode()
    assert response.status_code == 200
    assert "Loire-Atlantique (44)" in content
    # AND instructor emails are visible, not admin ones
    assert haie_user.email not in content
    assert haie_coordinator_44.email in content
    assert admin_user.email not in content

    # GIVEN an admin user
    client.force_login(admin_user)
    # WHEN they visit department setting page
    response = client.get(url)
    # THEN department config page is displayed
    content = response.content.decode()
    assert response.status_code == 200
    assert "Loire-Atlantique (44)" in content

    # WHEN they visit existing department with no config haie
    url = reverse("confighaie_settings", kwargs={"department": "24"})
    response = client.get(url)
    # THEN redirect to confighaie list
    assert response.status_code == 404


def test_confighaie_settings_view_shows_area_coefficients(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """The settings page shows each area's coefficients, then the department's."""
    config = RUConfigHaieFactory(department=loire_atlantique_department)
    area_coefficients = {**config.compensation_coefficients, "R5_arboree_HD": 4.25}
    ConfigHaieAreaFactory(
        config=config,
        map__name="Zone ripisylve",
        compensation_coefficients=area_coefficients,
    )
    client.force_login(haie_coordinator_44)

    url = reverse("confighaie_settings", kwargs={"department": "44"})
    response = client.get(url)

    content = response.content.decode()
    assert "1,50" in content
    assert "Zone « Zone ripisylve »" in content
    assert "4,25" in content
    area_title = content.index("Zone « Zone ripisylve »")
    department_title = content.index("Coefficients applicables hors des zones")
    assert area_title < department_title


def test_confighaie_settings_view_without_areas_has_no_outside_zones_title(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """Without areas, the department's coefficients need no title."""
    RUConfigHaieFactory(department=loire_atlantique_department)
    client.force_login(haie_coordinator_44)

    url = reverse("confighaie_settings", kwargs={"department": "44"})
    response = client.get(url)

    content = response.content.decode()
    assert "1,50" in content
    assert "Coefficients applicables hors des zones" not in content


def test_confighaie_settings_view_with_zone_periods_only(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """With zone periods, a missing department period is not flagged as unset."""
    config = DCConfigHaieFactory(
        department=loire_atlantique_department, prohibition_range=None
    )
    ConfigHaieAreaFactory(
        config=config,
        prohibition_range=DateRange(date(2027, 3, 1), date(2027, 8, 1)),
    )
    client.force_login(haie_coordinator_44)

    response = client.get("/parametrage/44/")

    content = response.content.decode()
    assert "du 1er mars au 31 juillet inclus" in content
    assert "non renseignée" not in content


def test_confighaie_settings_view_map_display(
    client,
    haie_coordinator_44,
    loire_atlantique_department,  # noqa: F811
    bizous_town_center,  # noqa: F811
    france_map,  # noqa: F811
):
    """Test maps display in department setting view"""

    # GIVEN a config haie
    DCConfigHaieFactory(department=loire_atlantique_department)
    # GIVEN a map in department
    bizous_town_center.departments = [loire_atlantique_department.department]
    bizous_town_center.save()

    regulation_code_rural = RegulationFactory(
        regulation="code_rural_haie",
        evaluator="envergo.moulinette.regulations.code_rural_haie.CodeRuralHaieRegulation",
    )
    CriterionFactory(
        title="Code rural L126-3",
        regulation=regulation_code_rural,
        evaluator="envergo.moulinette.regulations.code_rural_haie.CodeRuralHru",
        activation_map=france_map,
        activation_mode="department_centroid",
    )

    regulation_reserves_naturelles = RegulationFactory(
        regulation="reserves_naturelles",
        has_perimeters=True,
    )
    perimeter_reserves_naturelles = PerimeterFactory(
        name="N2000 Bizous",
        activation_map=bizous_town_center,
        regulations=[regulation_reserves_naturelles],
    )
    CriterionFactory(
        title="Réserves Naturelles > RN Bizous",
        regulation=regulation_reserves_naturelles,
        perimeter=perimeter_reserves_naturelles,
        evaluator="envergo.moulinette.regulations.reserves_naturelles.ReservesNaturellesRu",
        activation_map=bizous_town_center,
        activation_mode="hedges_intersection",
    ),

    regulation_natura2000_haie = RegulationFactory(
        regulation="natura2000_haie",
        has_perimeters=True,
        evaluator="envergo.moulinette.regulations.natura2000_haie.Natura2000HaieRegulation",
        weight=2,
    )
    perimeter_natura2000_haie = PerimeterFactory(
        name="N2000 Bizous",
        activation_map=bizous_town_center,
        regulations=[regulation_natura2000_haie],
    )
    CriterionFactory(
        title="Natura 2000 Haie > Haie Bizous",
        regulation=regulation_natura2000_haie,
        perimeter=perimeter_natura2000_haie,
        evaluator="envergo.moulinette.regulations.natura2000_haie.Natura2000HaieHru",
        activation_map=bizous_town_center,
        activation_mode="hedges_intersection",
        evaluator_settings={"result": "soumis"},
        validity_range=DateRange(None, date(2020, 1, 1), "[)"),
    )
    CriterionFactory(
        title="Natura 2000 Haie > Haie Bizous après 2020",
        regulation=regulation_natura2000_haie,
        perimeter=perimeter_natura2000_haie,
        evaluator="envergo.moulinette.regulations.natura2000_haie.Natura2000HaieHru",
        activation_map=bizous_town_center,
        activation_mode="hedges_intersection",
        evaluator_settings={"result": "soumis"},
        validity_range=DateRange(date(2020, 1, 1), None, "[)"),
    )

    # AS instructor user in 44
    client.force_login(haie_coordinator_44)
    # WHEN they visit department setting page
    url = reverse("confighaie_settings", kwargs={"department": "44"})
    response = client.get(url)
    # THEN department config page is displayed
    assert response.status_code == 200
    # AND only one criterion is in context_data
    # When re-adding Natura2000Haie maps, change following assertion to == 2
    assert len(response.context_data["grouped_criteria"]) == 2
    # AND activation map bizou is in page
    content = response.content.decode()
    assert bizous_town_center.name in content
    assert france_map.name not in content


def test_result_p_view_with_hedges_to_plant_intersecting_perimeters(
    client, bizous_town_center  # noqa
):

    # GIVEN a moulinette with an hedge to plant inside N2000 perimeters and site proteges perimeter
    sites_proteges_regulation = RegulationFactory(
        regulation="sites_proteges_haie",
        has_perimeters=True,
        evaluator="envergo.moulinette.regulations.sites_proteges_haie.SitesProtegesRegulation",
    )
    n2000_regulation = RegulationFactory(
        regulation="natura2000_haie",
        has_perimeters=True,
        evaluator="envergo.moulinette.regulations.natura2000_haie.Natura2000HaieRegulation",
    )
    spr_perimeter = PerimeterFactory(
        name="MH Bizous",
        activation_map=bizous_town_center,
        regulations=[sites_proteges_regulation],
    )
    n2000_perimeter = PerimeterFactory(
        name="N2000 Bizous",
        activation_map=bizous_town_center,
        regulations=[n2000_regulation],
    )

    CriterionFactory(
        title="Sites Patrimoniaux Remarquables",
        regulation=sites_proteges_regulation,
        perimeter=spr_perimeter,
        evaluator="envergo.moulinette.regulations.sites_proteges_haie.SitesPatrimoniauxRemarquablesHaieHru",
        activation_map=bizous_town_center,
        activation_mode="hedges_intersection",
    )

    CriterionFactory(
        title="Natura 2000 Haie > Haie Bizous",
        regulation=n2000_regulation,
        perimeter=n2000_perimeter,
        evaluator="envergo.moulinette.regulations.natura2000_haie.Natura2000HaieHru",
        activation_map=bizous_town_center,
        activation_mode="hedges_intersection",
        evaluator_settings={"result": "soumis"},
    )
    hedge_inside = HedgeFactory(
        type="TO_PLANT",
        latLngs=[
            {"lat": 43.06930871579473, "lng": 0.4421436860179369},
            {"lat": 43.069162248282396, "lng": 0.44236765047068033},
        ],
        additionalData__type_haie="mixte",
    )
    hedge_outside = HedgeFactory(
        type="TO_REMOVE",
        latLngs=[
            {"lat": 43.09248072614743, "lng": 0.48007431760217484},
            {"lat": 43.09280782621999, "lng": 0.48095944654749073},
        ],
        additionalData__type_haie="mixte",
    )
    hedges = HedgeDataFactory(hedges=[hedge_inside, hedge_outside])
    data = {
        "element": "haie",
        "travaux": "destruction",
        "contexte": "non",
        "motif": "amelioration_culture",
        "reimplantation": "remplacement",
        "localisation_pac": "oui",
        "department": "44",
        "haies": hedges.id,
        "lineaire_total": 20000,
        "transfert_parcelles": "non",
        "meilleur_emplacement": "non",
    }
    url = reverse("moulinette_result")
    query = urlencode(data)

    # WHEN requesting the result plantation page with droit constant
    config_44 = DCConfigHaieFactory()
    res = client.get(f"{url}?{query}")

    # THEN the result page is displayed with a warning listing all regulations
    assert (
        sites_proteges_regulation
        in res.context["hedges_to_plant_intersecting_regulations_perimeter"]
    )
    assert (
        n2000_regulation
        in res.context["hedges_to_plant_intersecting_regulations_perimeter"]
    )
    assert "La plantation se situe en zone sensible " in res.content.decode()

    # # Given a department configured as régime unique
    config_44.delete()
    RUConfigHaieFactory()
    # WHEN requesting the result plantation page with RU config
    ru_data = {k: v for k, v in data.items() if k != "reimplantation"}
    ru_query = urlencode(ru_data)
    res = client.get(f"{url}?{ru_query}")

    # THEN the result page is displayed with a warning listing only regulations that can be in "autorisation"
    assert (
        sites_proteges_regulation
        in res.context["hedges_to_plant_intersecting_regulations_perimeter"]
    )
    assert (
        n2000_regulation
        not in res.context["hedges_to_plant_intersecting_regulations_perimeter"]
    )
    assert "La plantation se situe en zone sensible " in res.content.decode()


def test_confighaie_settings_view_with_multiple_configs(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """Settings view redirects to config list view when multiple exist."""
    from datetime import timedelta

    today = date.today()
    yesterday = today - timedelta(days=1)  # noqa
    tomorrow = today + timedelta(days=1)
    one_year_ago = today - timedelta(days=365)

    DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(one_year_ago, today, "[)"),
    )
    DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(today, tomorrow, "[)"),
    )

    client.force_login(haie_coordinator_44)
    url = reverse("confighaie_settings", kwargs={"department": "44"})
    response = client.get(url, follow=True)
    # THEN redirection to confighaie list page
    assert response.status_code == 200
    assert "Plusieurs configurations" in response.content.decode()
    assert response.redirect_chain[0][0] == "/parametrage/"


def test_confighaie_detail_by_date_slug(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """Accessing /parametrage/{dep}/{date_slug}/ returns the matching config."""
    from datetime import timedelta

    today = date.today()
    tomorrow = today + timedelta(days=1)
    one_year_ago = today - timedelta(days=365)

    old_config = DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(one_year_ago, today, "[)"),
    )
    DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(today, tomorrow, "[)"),
    )

    client.force_login(haie_coordinator_44)

    # Access the old config by its date slug ({start}_{end})
    slug = f"{one_year_ago.isoformat()}_{today.isoformat()}"
    url = reverse(
        "confighaie_detail",
        kwargs={"department": "44", "date_slug": slug},
    )
    response = client.get(url)

    assert response.status_code == 200
    assert response.context["object"].pk == old_config.pk


def test_confighaie_detail_permanent_slug(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """The 'permanent' slug matches a config with no validity_range."""
    permanent_config = DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=None,
    )

    client.force_login(haie_coordinator_44)
    url = reverse(
        "confighaie_detail",
        kwargs={"department": "44", "date_slug": "permanent"},
    )
    response = client.get(url)

    assert response.status_code == 200
    assert response.context["object"].pk == permanent_config.pk


def test_confighaie_detail_invalid_slug_returns_404_with_link_to_config_list_view(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """An unknown date slug returns 404."""
    DCConfigHaieFactory(department=loire_atlantique_department)

    client.force_login(haie_coordinator_44)

    # Well-formed slug that matches no config
    url = reverse(
        "confighaie_detail",
        kwargs={"department": "44", "date_slug": "9999-01-01_9999-12-31"},
    )
    response = client.get(url)
    assert response.status_code == 404
    assert "Aucune configuration n'a été trouvée." in response.content.decode()

    # Malformed slug
    url = reverse(
        "confighaie_detail",
        kwargs={"department": "44", "date_slug": "garbage"},
    )
    response = client.get(url)
    assert response.status_code == 404
    assert "Aucune configuration n'a été trouvée." in response.content.decode()


def test_confighaie_settings_by_date_query_param(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """?date= returns the config valid at that date."""
    from datetime import timedelta

    today = date.today()
    tomorrow = today + timedelta(days=1)
    one_year_ago = today - timedelta(days=365)

    old_config = DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(one_year_ago, today, "[)"),
    )
    current_config = DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(today, tomorrow, "[)"),
    )

    client.force_login(haie_coordinator_44)
    url = reverse("confighaie_settings", kwargs={"department": "44"})

    # A date inside the old range returns the old config
    a_date = (one_year_ago + timedelta(days=1)).isoformat()
    response = client.get(url, {"date": a_date})
    assert response.status_code == 200
    assert response.context["object"].pk == old_config.pk

    # Today falls in the current config's range
    response = client.get(url, {"date": today.isoformat()})
    assert response.status_code == 200
    assert response.context["object"].pk == current_config.pk


def test_confighaie_settings_by_date_matches_permanent_config(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """?date= matches a config with no validity_range (always valid)."""
    permanent_config = DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=None,
    )

    client.force_login(haie_coordinator_44)
    url = reverse("confighaie_settings", kwargs={"department": "44"})
    response = client.get(url, {"date": date.today().isoformat()})

    assert response.status_code == 200
    assert response.context["object"].pk == permanent_config.pk


def test_confighaie_settings_by_date_no_match_returns_404(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """?date= with no config valid at that date, or a malformed date, returns 404."""
    from datetime import timedelta

    today = date.today()
    one_year_ago = today - timedelta(days=365)
    DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(one_year_ago, today, "[)"),
    )

    client.force_login(haie_coordinator_44)
    url = reverse("confighaie_settings", kwargs={"department": "44"})

    # No config valid at a far-future date
    response = client.get(url, {"date": "9999-01-01"})
    assert response.status_code == 404
    assert "Aucune configuration n'a été trouvée." in response.content.decode()

    # Malformed date
    response = client.get(url, {"date": "garbage"})
    assert response.status_code == 404
    assert "Aucune configuration n'a été trouvée." in response.content.decode()


def test_confighaie_date_slug_takes_precedence_over_date_query_param(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """When both date_slug and ?date= are present, date_slug wins."""
    from datetime import timedelta

    today = date.today()
    tomorrow = today + timedelta(days=1)
    one_year_ago = today - timedelta(days=365)

    old_config = DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(one_year_ago, today, "[)"),
    )
    DCConfigHaieFactory(
        department=loire_atlantique_department,
        validity_range=DateRange(today, tomorrow, "[)"),
    )

    client.force_login(haie_coordinator_44)
    slug = f"{one_year_ago.isoformat()}_{today.isoformat()}"
    url = reverse(
        "confighaie_detail",
        kwargs={"department": "44", "date_slug": slug},
    )
    # ?date= points at today (the current config), but date_slug targets the old one
    response = client.get(url, {"date": today.isoformat()})

    assert response.status_code == 200
    assert response.context["object"].pk == old_config.pk


def test_old_parametrage_url_redirects(
    client,
    loire_atlantique_department,  # noqa
    haie_coordinator_44,
):
    """The old /moulinette/parametrage/{dep}/ URL permanently redirects."""
    DCConfigHaieFactory(department=loire_atlantique_department)

    client.force_login(haie_coordinator_44)
    response = client.get("/simulateur/parametrage/44/")

    assert response.status_code == 301
    assert response.url == "/parametrage/44/"


def test_triage_result_destruction_contexte_non(client):
    """destruction + contexte=non → redirige vers le formulaire principal."""
    DCConfigHaieFactory()
    url = reverse("moulinette_result")
    params = "department=44&element=haie&travaux=destruction&contexte=non"
    res = client.get(f"{url}?{params}")
    assert res.status_code == 302
    assert res["Location"].startswith("/simulateur/formulaire/")


def test_triage_result_destruction_contexte_projet_no_autorisation(client):
    """destruction + contexte=projet sans autorisation → triage_projet_result.html."""
    DCConfigHaieFactory()
    url = reverse("moulinette_result")
    params = "department=44&element=haie&travaux=destruction&contexte=projet"
    res = client.get(f"{url}?{params}")
    assert res.status_code == 200
    assert "haie/moulinette/triage_projet_result.html" in [
        t.name for t in res.templates
    ]


def test_triage_result_destruction_contexte_projet_urba(client):
    """destruction + contexte=projet-urba → redirige vers le formulaire principal."""
    DCConfigHaieFactory()
    url = reverse("moulinette_result")
    params = "department=44&element=haie&travaux=destruction&contexte=projet-urba"
    res = client.get(f"{url}?{params}")
    assert res.status_code == 302
    assert res["Location"].startswith("/simulateur/formulaire/")


def test_triage_result_destruction_contexte_projet_autre(client):
    """destruction + contexte=projet-autre → redirige vers le formulaire principal."""
    DCConfigHaieFactory()
    url = reverse("moulinette_result")
    params = "department=44&element=haie&travaux=destruction&contexte=projet-autre"
    res = client.get(f"{url}?{params}")
    assert res.status_code == 302
    assert res["Location"].startswith("/simulateur/formulaire/")


def test_triage_get_initial_normalizes_projet_specifique_to_projet(client):
    """Visiter le triage avec contexte=projet-urba ou projet-autre préremplit contexte=projet."""
    DCConfigHaieFactory()
    triage_url = reverse("triage")

    for contexte in ("projet-urba", "projet-autre"):
        res = client.get(f"{triage_url}?department=44&contexte={contexte}")
        assert res.status_code == 200
        form = res.context["form"]
        assert (
            form.initial.get("contexte") == "projet"
        ), f"Expected initial contexte='projet' when URL has contexte='{contexte}'"


def test_triage_nul_byte_in_department(client):
    """NUL bytes in the department param should not cause a DataError (Sentry #267046)."""
    DCConfigHaieFactory()
    url = reverse("triage")
    res = client.get(f"{url}?department=44%00")
    assert res.status_code in (200, 302)


class TestReimplantationFieldRemoval:
    """In regime unique, the reimplantation question is removed from the
    main form. When regime unique is not activated, it stays visible and
    required.

    When absent from the submitted data (RU or saved simulations),
    criteria that need it fall back to "replantation".
    """

    REIMPLANTATION_LABEL = "Est-il prévu de planter une nouvelle haie"

    def test_field_not_shown_on_form_page_ru(self, client):
        """Regime unique: the reimplantation question does not appear."""
        RUConfigHaieFactory()
        url = reverse("moulinette_form")
        params = "department=44&element=haie&travaux=destruction&contexte=non"
        res = client.get(f"{url}?{params}")

        assert res.status_code == 200
        assert self.REIMPLANTATION_LABEL not in res.content.decode()

    def test_simulation_valid_without_reimplantation_ru(self, client):
        """Regime unique: a simulation is valid without reimplantation."""
        RUConfigHaieFactory()
        hedges = HedgeDataFactory(
            hedges=[
                HedgeFactory(
                    length=4,
                    additionalData__sur_parcelle_pac=False,
                    additionalData__type_haie="buissonnante",
                )
            ]
        )
        url = reverse("moulinette_form")
        triage = urlencode(
            {
                "department": "44",
                "element": "haie",
                "travaux": "destruction",
                "contexte": "non",
            }
        )
        data = {
            "department": "44",
            "element": "haie",
            "travaux": "destruction",
            "contexte": "non",
            "motif": "amelioration_culture",
            "localisation_pac": "non",
            "haies": str(hedges.id),
        }
        res = client.post(f"{url}?{triage}", data)

        assert FORM_ERROR not in res.content.decode()

    def test_field_shown_on_form_page_dc(self, client):
        """Regime unique not activated: the reimplantation question appears."""
        DCConfigHaieFactory()
        url = reverse("moulinette_form")
        params = "department=44&element=haie&travaux=destruction&contexte=non"
        res = client.get(f"{url}?{params}")

        assert res.status_code == 200
        assert self.REIMPLANTATION_LABEL in res.content.decode()

    def test_default_value_used_when_absent_ru_bcae8(self, client):
        """Regime unique + BCAE8: without reimplantation in the data,
        the criterion falls back to 'replantation'."""
        RUConfigHaieFactory()
        hedges = HedgeDataFactory(
            hedges=[
                HedgeFactory(
                    length=4,
                    additionalData__sur_parcelle_pac=True,
                    additionalData__type_haie="buissonnante",
                )
            ]
        )
        url = reverse("moulinette_result")
        data = {
            "element": "haie",
            "travaux": "destruction",
            "contexte": "non",
            "motif": "amelioration_culture",
            "localisation_pac": "oui",
            "department": "44",
            "haies": hedges.id,
            "lineaire_total": 100,
            "transfert_parcelles": "non",
            "meilleur_emplacement": "non",
        }
        query = urlencode(data)
        res = client.get(f"{url}?{query}")

        assert res.status_code == 200
        moulinette = res.context["moulinette"]
        assert moulinette.catalog["reimplantation"] == "replantation"

    def test_provided_value_used_when_present_dc_bcae8(self, client):
        """When reimplantation is in the URL (saved simulation),
        the provided value is used."""
        DCConfigHaieFactory()
        hedges = HedgeDataFactory(
            hedges=[HedgeFactory(length=4, additionalData__sur_parcelle_pac=True)]
        )
        url = reverse("moulinette_result")
        data = {
            "element": "haie",
            "travaux": "destruction",
            "contexte": "non",
            "motif": "amelioration_culture",
            "reimplantation": "non",
            "localisation_pac": "oui",
            "department": "44",
            "haies": hedges.id,
            "lineaire_total": 100,
            "transfert_parcelles": "non",
            "meilleur_emplacement": "non",
        }
        query = urlencode(data)
        res = client.get(f"{url}?{query}")

        assert res.status_code == 200
        moulinette = res.context["moulinette"]
        assert moulinette.catalog["reimplantation"] == "non"

    def test_stale_reimplantation_stripped_from_result_url_in_ru(self, client):
        """Regime unique: when the result URL contains a stale
        reimplantation param, the result view redirects to the same
        result URL with that param stripped. Following the redirect
        renders the result with the default value."""
        RUConfigHaieFactory()
        hedges = HedgeDataFactory(
            hedges=[
                HedgeFactory(
                    length=4,
                    additionalData__sur_parcelle_pac=True,
                    additionalData__type_haie="buissonnante",
                )
            ]
        )
        url = reverse("moulinette_result")
        data = {
            "element": "haie",
            "travaux": "destruction",
            "contexte": "non",
            "motif": "amelioration_culture",
            "reimplantation": "non",
            "localisation_pac": "oui",
            "department": "44",
            "haies": hedges.id,
            "lineaire_total": 100,
            "transfert_parcelles": "non",
            "meilleur_emplacement": "non",
        }
        query = urlencode(data)
        res = client.get(f"{url}?{query}")

        assert res.status_code == 302
        assert "reimplantation" not in res["Location"]

        res = client.get(res["Location"])
        assert res.status_code == 200
        moulinette = res.context["moulinette"]
        assert moulinette.catalog["reimplantation"] == "replantation"

    def test_reimplantation_stripped_from_redirect_url_in_ru(self, client):
        """Regime unique: when the form view builds a redirect URL
        (e.g. to the result page), the stale reimplantation param
        from the original URL is stripped."""
        RUConfigHaieFactory()
        hedges = HedgeDataFactory(
            hedges=[
                HedgeFactory(
                    length=4,
                    additionalData__sur_parcelle_pac=False,
                    additionalData__type_haie="buissonnante",
                )
            ]
        )
        url = reverse("moulinette_form")
        triage = urlencode(
            {
                "department": "44",
                "element": "haie",
                "travaux": "destruction",
                "contexte": "non",
                "reimplantation": "non",
            }
        )
        data = {
            "department": "44",
            "element": "haie",
            "travaux": "destruction",
            "contexte": "non",
            "motif": "amelioration_culture",
            "localisation_pac": "non",
            "haies": str(hedges.id),
        }
        res = client.post(f"{url}?{triage}", data)

        assert res.status_code == 302
        assert "reimplantation" not in res["Location"]
