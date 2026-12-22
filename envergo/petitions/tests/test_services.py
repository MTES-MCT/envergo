import copy
import datetime
import re
from decimal import Decimal
from unittest.mock import ANY, patch

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.backends.postgresql.psycopg_any import DateRange
from django.test import override_settings
from gql.transport.exceptions import TransportQueryError

from envergo.analytics.models import Event
from envergo.geodata.conftest import france_map  # noqa
from envergo.hedges.models import TO_PLANT, TO_REMOVE, HedgeTypeBase
from envergo.hedges.services import PlantationEvaluator
from envergo.hedges.tests.factories import HedgeDataFactory
from envergo.moulinette.models import MoulinetteHaie
from envergo.moulinette.regulations.conditionnalitepac import (
    Bcae8BeforeRu,
    Bcae8Hru,
    Bcae8L3503,
    Bcae8Ru,
)
from envergo.moulinette.tests.factories import (
    ConfigHaieAreaFactory,
    CriterionFactory,
    DCConfigHaieFactory,
    DemarcheConfigFactory,
    RegulationFactory,
    RUConfigHaieFactory,
)
from envergo.moulinette.tests.utils import (
    make_hedge,
    make_hedge_factory,
    make_moulinette_haie_data,
)
from envergo.petitions.demarche_numerique.models import Dossier, DossierState
from envergo.petitions.models import PetitionProject
from envergo.petitions.regulations import _evaluator_instructors_information_registry
from envergo.petitions.regulations.alignementarbres import (
    alignement_arbres_get_instructor_view_context,
    alignement_arbres_regulation_get_instructor_view_context,
)
from envergo.petitions.regulations.conditionnalitepac import (
    bcae8_before_ru_get_instructor_view_context,
    bcae8_get_instructor_view_context,
)
from envergo.petitions.regulations.ep import (
    ep_aisne_get_instructor_view_context,
    ep_normandie_get_instructor_view_context,
)
from envergo.petitions.regulations.loi_sur_leau_haie import (
    loi_sur_leau_haie_get_instructor_view_context,
)
from envergo.petitions.services import (
    UNTRACKED_SUBMISSION_SESSION_KEY,
    attestation_non_opposition_html,
    attestation_non_opposition_pdf,
    compute_instructor_informations_ds,
    declaration_receipt_message,
    get_context_from_dn,
    get_demarche_numerique_dossier,
    get_messages_and_senders_from_ds,
    keep_line_breaks_on_demarche_numerique,
    send_message_dossier_ds,
    update_demarche_numerique_status,
)
from envergo.petitions.tests.factories import (
    CREATEUPLOAD_FAKE_RESPONSE,
    DEMARCHE_NUMERIQUE_FAKE,
    DEMARCHE_NUMERIQUE_FAKE_DISABLED,
    DOSSIER_SEND_MESSAGE_ATTACHMENT_FAKE_RESPONSE,
    DOSSIER_SEND_MESSAGE_FAKE_RESPONSE,
    DOSSIER_SEND_MESSAGE_FAKE_RESPONSE_ERROR,
    FILE_TEST_PATH,
    GET_DOSSIER_FAKE_RESPONSE,
    PetitionProjectFactory,
)

pytestmark = pytest.mark.django_db


@pytest.mark.haie
@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_fetch_project_details_from_demarche_numerique(mock_post, haie_user, site):
    """Test fetch project details from Démarche numérique"""
    # GIVEN a project with a valid dossier in « Démarche numérique »
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    demarche_numerique = DemarcheConfigFactory()
    demarche_numerique.display_fields.update(
        {
            "project_url": "ABC123",
            "city": "Q2hhbXAtNDcyOTE4Nw==",
            "organization": "Q2hhbXAtNDcyOTE3MQ==",
            "pacage": "Q2hhbXAtNDU0MzkzOA==",
        }
    )
    demarche_numerique.save()
    DCConfigHaieFactory(demarche_numerique_config=demarche_numerique)
    petition_project = PetitionProjectFactory()

    # WHEN I fetch it from « Démarche numérique » for the first time
    dossier = get_demarche_numerique_dossier(petition_project)
    # THEN the dossier is returned and an event is created
    assert dossier is not None
    assert Event.objects.get(
        category="demande", event="depot", session_key=UNTRACKED_SUBMISSION_SESSION_KEY
    )

    # AND the project details are correctly populated
    project_details = get_context_from_dn(petition_project)

    assert project_details["ds_info"]["city"] == "Laon (02000)"
    assert project_details["ds_info"]["pacage"] == "123456789"
    assert project_details["ds_info"]["organization"] == "GAEC Choupi"
    assert project_details["ds_info"]["applicant"] == "LAMARR Hedy"
    assert project_details["ds_info"]["applicant_email"] == "hedy.lamarr@example.com"
    assert project_details["ds_info"]["usager"] == "grace.hopper@example.com"
    assert project_details["ds_info"]["representative"] == "HOPPER Grace"

    petition_project.refresh_from_db()
    assert petition_project.demarche_numerique_date_depot == datetime.datetime(
        2025, 3, 21, 10, 8, 34, tzinfo=datetime.timezone.utc
    )
    assert petition_project.demarche_numerique_last_sync is not None

    # WHEN I fetch it again less than one hour later
    dossier = get_demarche_numerique_dossier(petition_project)
    # THEN the same dossier is returned from cache, and the « Démarche numérique » Api is not called again
    assert dossier is not None
    mock_post.assert_called_once()

    # WHEN I fetch it again more than one hour later
    petition_project.demarche_numerique_last_sync = datetime.datetime.now(
        datetime.timezone.utc
    ) - datetime.timedelta(hours=2)
    petition_project.save()
    dossier = get_demarche_numerique_dossier(petition_project)
    # THEN the cache is not used, and the « Démarche numérique » Api called
    assert dossier is not None
    assert mock_post.call_count == 2

    # GIVEN a new dossier in Draft status With an existing creation event
    petition_project = PetitionProjectFactory(reference="DEF456")
    Event.objects.create(
        category="demande",
        event="creation",
        session_key="a given user",
        metadata={"reference": "DEF456"},
        site_id=site.id,
    )

    # WHEN I synchronize it with « Démarche numérique » for the first time
    get_demarche_numerique_dossier(petition_project)

    # THEN an event is created with the same session key as the creation event
    assert Event.objects.get(
        category="demande", event="depot", session_key="a given user"
    )
    assert mock_post.call_count == 3


@pytest.mark.haie
@pytest.mark.parametrize(
    "state,expect_error",
    [("draft", False), ("prefilled", False), ("en_construction", True)],
)
@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.Client.execute")
@patch("envergo.petitions.demarche_numerique.client.notify")
def test_dossier_not_found_on_demarche_numerique(
    mock_notify, mock_execute, state, expect_error, caplog, haie_user
):
    """A missing dossier is only an error for a submitted project."""
    # GIVEN a dossier that does not exist on « Démarche numérique »
    mock_execute.side_effect = TransportQueryError(
        "Dossier not found",
        errors=[
            {
                "message": "Dossier not found",
                "path": ["dossier"],
                "extensions": {"code": "not_found"},
            }
        ],
    )
    petition_project = PetitionProjectFactory(demarche_numerique_state=state)

    # WHEN I fetch it
    dossier = get_demarche_numerique_dossier(petition_project)

    # THEN nothing is returned
    assert dossier is None
    # AND an error is logged only if the project is submitted
    errors = [
        r
        for r in caplog.records
        if r.levelname == "ERROR" and "Could not get the dossier" in r.getMessage()
    ]
    assert bool(errors) is expect_error
    mock_notify.assert_not_called()


@pytest.mark.haie
@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE_DISABLED)
def test_fetch_project_details_from_demarche_numerique_not_enabled(caplog, haie_user):
    petition_project = PetitionProjectFactory()
    DCConfigHaieFactory()

    details = get_demarche_numerique_dossier(petition_project)

    assert (
        len(
            [
                rec.message
                for rec in caplog.records
                if "« Démarche numérique » is not enabled" in rec.message
            ]
        )
        > 0
    )
    fake_dossier = GET_DOSSIER_FAKE_RESPONSE.get("data", {}).get("dossier")
    assert details == Dossier.from_dict(fake_dossier)


@pytest.mark.haie
@patch("envergo.petitions.services.notify")
def test_get_instructor_view_context_should_notify_if_config_is_incomplete(
    mock_notify, haie_user
):
    petition_project = PetitionProjectFactory()

    incomplete_dn_config = DemarcheConfigFactory(
        display_fields={
            "project_url": "ABC123",
        }
    )
    DCConfigHaieFactory(demarche_numerique_config=incomplete_dn_config)

    get_context_from_dn(petition_project)

    args, kwargs = mock_notify.call_args
    assert (
        "Les identifiants des champs PACAGE, commune principale et/ou structure ne sont pas renseignés"
        in args[0]
    )
    assert "haie" in args[1]

    mock_notify.assert_called_once()


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.notify")
@patch("gql.client.Client.execute")
def test_fetch_project_details_from_demarche_numerique_should_notify_API_error(
    mock_post, mock_notify, haie_user
):
    mock_post.side_effect = TransportQueryError(
        "Mocked transport error", errors=[{"message": "Mocked error"}]
    )

    petition_project = PetitionProjectFactory()
    DCConfigHaieFactory()

    details = get_demarche_numerique_dossier(petition_project)

    assert details is None

    args, kwargs = mock_notify.call_args
    assert (
        "L'API de « Démarche numérique » a retourné une erreur lors de la récupération du dossier"
        in args[0]
    )
    assert "haie" in args[1]

    mock_notify.assert_called_once()


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.notify")
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_fetch_project_details_from_demarche_numerique_should_notify_unexpected_response(
    mock_post, mock_notify, haie_user
):
    mock_post.return_value = {"data": {"weirdely_formatted": "response"}}
    petition_project = PetitionProjectFactory()
    DCConfigHaieFactory()

    details = get_demarche_numerique_dossier(petition_project)

    assert details is None

    args, kwargs = mock_notify.call_args
    assert (
        "La réponse de l'API de « Démarche numérique » ne répond pas au format attendu."
        in args[0]
    )
    assert "haie" in args[1]

    mock_notify.assert_called_once()


@patch("envergo.petitions.services.get_demarche_numerique_dossier")
def test_compute_instructor_information(mock_get_dossier):
    """Test compute instructor information from Démarche numérique dossier data"""
    mock_get_dossier.return_value = Dossier.from_dict(
        GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"]
    )

    DCConfigHaieFactory()

    petition_project = PetitionProjectFactory()

    # When I compute instructor information for a given petition project
    project_details = compute_instructor_informations_ds(petition_project)

    # Then I should have header sections from demarche champ descriptors
    header_sections = project_details.header_sections
    assert header_sections == [
        "Identité",
        "Description du projet",
        "Autorisation du propriétaire",
        "Conditionnalité PAC – BCAE8",
        "Réglementation «\xa0Espèces protégées\xa0»",
        "Description des haies à détruire",
        "Description de la plantation",
    ]

    # Then I should have correct data for each field type
    champs = project_details.champs
    [yesno_champ_yes] = [
        c
        for c in champs
        if c.label
        == "Êtes-vous propriétaire de tous les terrains sur lesquels se situent les haies à détruire ?"
    ]
    [yesno_champ_no] = [
        c for c in champs if c.label == "Présence de vieux arbres fissurés ou à cavité"
    ]
    [checkbox_champ_checked] = [
        c
        for c in champs
        if c.label
        == "Je m'engage à ne démarrer mes travaux qu'en cas d'acceptation de ma demande"
    ]

    assert yesno_champ_yes.value == "oui"
    assert yesno_champ_no.value == "non"
    assert checkbox_champ_checked.value == "oui"


def test_ep_aisne_get_instructor_view_context(france_map):  # noqa
    hedges = HedgeDataFactory(
        data=[
            {
                "id": "D1",
                "type": "TO_REMOVE",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "interchamp": True,
                    "sur_talus": False,
                    "vieil_arbre": True,
                    "type_haie": "arbustive",
                    "ripisylve": False,
                    "mode_plantation": "plantation",
                    "sur_parcelle_pac": True,
                    "sous_ligne_electrique": True,
                    "connexion_boisement": False,
                },
            },
            {
                "id": "P1",
                "type": "TO_PLANT",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "interchamp": True,
                    "sur_talus": False,
                    "type_haie": "arbustive",
                    "ripisylve": True,
                    "mode_destruction": "coupe_a_blanc",
                    "sur_parcelle_pac": True,
                    "recemment_plantee": False,
                    "connexion_boisement": True,
                },
            },
        ]
    )
    data = {
        "motif": "chemin_acces",
        "reimplantation": "replantation",
        "localisation_pac": "oui",
        "haies": hedges,
        "travaux": "destruction",
        "contexte": "non",
        "element": "haie",
        "department": 44,
        "numero_pacage": "123456789",
    }
    moulinette_data = {"initial": data, "data": data}

    regulation = RegulationFactory(regulation="ep")
    CriterionFactory(
        title="Espèces protégées",
        regulation=regulation,
        evaluator="envergo.moulinette.regulations.ep.EspecesProtegeesAisne",
        activation_map=france_map,
        activation_mode="department_centroid",
    )
    petition_project = PetitionProjectFactory(hedge_data=hedges)
    DCConfigHaieFactory(
        hedge_to_plant_properties_form="envergo.hedges.forms.HedgeToPlantPropertiesAisneForm",
        hedge_to_remove_properties_form="envergo.hedges.forms.HedgeToRemovePropertiesAisneForm",
    )

    moulinette = MoulinetteHaie(moulinette_data)
    assert moulinette.is_valid(), moulinette.form_errors
    info = ep_aisne_get_instructor_view_context(
        moulinette.ep.hru__ep_aisne._evaluator, petition_project, moulinette
    )

    expected_result = {
        "hedges_properties": {
            "bord_batiment": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "En bordure de bâtiment",
            },
            "connexion_boisement": {
                "TO_PLANT": [ANY],
                "TO_REMOVE": [],
                "label": "Connectée à un boisement ou à une autre haie",
            },
            "parc_jardin": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "Dans un jardin ou un parc d'une habitation",
            },
            "place_publique": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "Sur une place publique",
            },
            "bord_voie": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "En bordure de route, voie ou chemin ouvert au public",
            },
            "proximite_mare": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "Mare ou pièce d’eau à moins de 500\xa0m",
            },
            "ripisylve": {
                "TO_PLANT": [ANY],
                "TO_REMOVE": [],
                "label": "En bordure de cours d'eau ou de plan d'eau (haie ripisylve)",
            },
            "sous_ligne_electrique": {
                "TO_PLANT": [],
                "TO_REMOVE": None,
                "label": "Sous une ligne " "électrique ou " "téléphonique",
            },
            "vieil_arbre": {
                "TO_PLANT": None,
                "TO_REMOVE": [ANY],
                "label": "Contient un ou plusieurs vieux arbres, fissurés ou avec cavités",
            },
        },
        "replantation_coefficient": Decimal("1.5"),
    }
    assert info == expected_result


def test_ep_normandie_get_instructor_view_context(france_map):  # noqa
    hedges = HedgeDataFactory(
        data=[
            {
                "id": "D1",
                "type": "TO_REMOVE",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "interchamp": True,
                    "sur_talus": False,
                    "vieil_arbre": True,
                    "type_haie": "arbustive",
                    "ripisylve": False,
                    "mode_plantation": "plantation",
                    "sur_parcelle_pac": True,
                    "sous_ligne_electrique": True,
                    "connexion_boisement": False,
                },
            },
            {
                "id": "P1",
                "type": "TO_PLANT",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "interchamp": True,
                    "sur_talus": False,
                    "type_haie": "arbustive",
                    "ripisylve": True,
                    "mode_destruction": "coupe_a_blanc",
                    "sur_parcelle_pac": True,
                    "recemment_plantee": False,
                    "connexion_boisement": True,
                },
            },
        ]
    )
    data = {
        "motif": "chemin_acces",
        "reimplantation": "replantation",
        "localisation_pac": "oui",
        "haies": hedges,
        "travaux": "destruction",
        "contexte": "non",
        "element": "haie",
        "department": 44,
        "numero_pacage": "123456789",
    }
    moulinette_data = {"initial": data, "data": data}

    regulation = RegulationFactory(regulation="ep")
    CriterionFactory(
        title="Espèces protégées",
        regulation=regulation,
        evaluator="envergo.moulinette.regulations.ep.EspecesProtegeesNormandie",
        activation_map=france_map,
        activation_mode="department_centroid",
    )
    petition_project = PetitionProjectFactory(hedge_data=hedges)
    DCConfigHaieFactory(
        hedge_to_plant_properties_form="envergo.hedges.forms.HedgeToPlantPropertiesCalvadosForm",
        hedge_to_remove_properties_form="envergo.hedges.forms.HedgeToRemovePropertiesCalvadosForm",
    )

    moulinette = MoulinetteHaie(moulinette_data)
    assert moulinette.is_valid(), moulinette.form_errors
    plantation_eval = PlantationEvaluator(moulinette, moulinette.catalog["haies"])
    info = ep_normandie_get_instructor_view_context(
        moulinette.ep.hru__ep_normandie._evaluator,
        petition_project,
        moulinette,
        plantation_eval,
    )

    expected_result = {
        "hedges_properties": {
            "bord_batiment": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "En bordure de bâtiment",
            },
            "essences_non_bocageres": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "Composée " "d'essences non " "bocagères",
            },
            "bord_voie": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "En bordure de route, voie ou chemin " "ouvert au public",
            },
            "interchamp": {
                "TO_PLANT": [ANY],
                "TO_REMOVE": [ANY],
                "label": "Haie inter-champ",
            },
            "parc_jardin": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "Dans un jardin ou un parc d'une habitation",
            },
            "place_publique": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "Sur une place publique",
            },
            "proximite_mare": {
                "TO_PLANT": [],
                "TO_REMOVE": [],
                "label": "Mare ou pièce d’eau à moins de 500\xa0m",
            },
            "recemment_plantee": {
                "TO_PLANT": None,
                "TO_REMOVE": [],
                "label": "Haie récemment plantée",
            },
            "ripisylve": {
                "TO_PLANT": [ANY],
                "TO_REMOVE": [],
                "label": "En bordure de cours d'eau ou de plan d'eau (haie ripisylve)",
            },
            "sous_ligne_electrique": {
                "TO_PLANT": [],
                "TO_REMOVE": None,
                "label": "Sous une ligne " "électrique ou " "téléphonique",
            },
            "sur_talus": {"TO_PLANT": [], "TO_REMOVE": [], "label": "Haie sur talus"},
            "vieil_arbre": {
                "TO_PLANT": None,
                "TO_REMOVE": [ANY],
                "label": "Contient un ou plusieurs vieux arbres, fissurés ou avec cavités",
            },
        },
        "ordered_hedge_types": [
            HedgeTypeBase.MIXTE,
            HedgeTypeBase.ALIGNEMENT,
            HedgeTypeBase.ARBUSTIVE,
            HedgeTypeBase.BUISSONNANTE,
            HedgeTypeBase.DEGRADEE,
        ],
        "quality_condition": {
            "LC": {
                "alignement": 0.0,
                "arbustive": pytest.approx(11.020243366815471),
                "buissonnante": 0.0,
                "degradee": 0.0,
                "mixte": 0.0,
            },
            "LP": {
                "alignement": 0.0,
                "arbustive": pytest.approx(27.55060841703869),
                "buissonnante": 0.0,
                "degradee": 0.0,
                "mixte": 0.0,
            },
            "LPm": {
                "alignement": 0.0,
                "arbustive": pytest.approx(38.57085178385416),
                "buissonnante": 0.0,
                "degradee": 0.0,
                "mixte": 0.0,
            },
            "LPm_r": {
                "alignement": 0.0,
                "arbustive": pytest.approx(30.85668142708333),
                "buissonnante": 0.0,
                "degradee": 0.0,
                "mixte": 0.0,
            },
            "lm": pytest.approx(11.020243366815471),
            "lp": pytest.approx(27.55060841703869),
            "lpm": 39,
            "reduced_lpm": 31,
        },
        "replantation_coefficient": 1.40,
    }
    assert info == expected_result


def test_bcae8_before_ru_get_instructor_view_context(france_map):  # noqa
    hedges = HedgeDataFactory(
        data=[
            {
                "id": "D1",
                "type": "TO_REMOVE",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "interchamp": True,
                    "sur_talus": False,
                    "vieil_arbre": True,
                    "type_haie": "arbustive",
                    "ripisylve": False,
                    "mode_plantation": "plantation",
                    "sur_parcelle_pac": True,
                    "sous_ligne_electrique": True,
                    "connexion_boisement": False,
                },
            },
            {
                "id": "P1",
                "type": "TO_PLANT",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "interchamp": True,
                    "sur_talus": False,
                    "type_haie": "arbustive",
                    "ripisylve": True,
                    "mode_destruction": "coupe_a_blanc",
                    "sur_parcelle_pac": True,
                    "recemment_plantee": False,
                    "connexion_boisement": True,
                },
            },
        ]
    )
    data = {
        "motif": "chemin_acces",
        "reimplantation": "replantation",
        "localisation_pac": "oui",
        "haies": hedges,
        "travaux": "destruction",
        "contexte": "non",
        "element": "haie",
        "department": 44,
        "lineaire_total": 5000,
        "numero_pacage": "123456789",
    }
    moulinette_data = {"initial": data, "data": data}

    regulation = RegulationFactory(regulation="conditionnalite_pac")
    CriterionFactory(
        title="Bonnes conditions agricoles et environnementales - Fiche VIII",
        regulation=regulation,
        evaluator="envergo.moulinette.regulations.conditionnalitepac.Bcae8BeforeRu",
        activation_map=france_map,
        activation_mode="department_centroid",
    )
    petition_project = PetitionProjectFactory(hedge_data=hedges)
    DCConfigHaieFactory()

    moulinette = MoulinetteHaie(moulinette_data)
    assert moulinette.is_valid(), moulinette.form_errors
    info = bcae8_before_ru_get_instructor_view_context(
        moulinette.conditionnalite_pac.bcae8_before_ru._evaluator,
        petition_project,
        moulinette,
    )
    # noqa: E501
    expected_result = {
        "lineaire_detruit_pac": pytest.approx(27.55060841703869),
        "lineaire_to_plant_pac": pytest.approx(27.55060841703869),
        "pac_destruction_detail": [ANY],
        "pac_plantation_detail": [ANY],
        "percentage_pac": ANY,
        "replanting_ratio": 1.0,
        "replanting_ratio_comment": "Linéaire à planter / linéaire à détruire, sur "
        "parcelle PAC",
    }
    assert info == expected_result


def test_aa_get_instructor_view_context(france_map):  # noqa
    """Test alignement arbre get instructor view context"""

    hedges = HedgeDataFactory(
        data=[
            {
                "id": "P1",
                "type": "TO_PLANT",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "bord_voie": True,
                    "type_haie": "alignement",
                    "proximite_mare": False,
                    "sur_parcelle_pac": False,
                    "connexion_boisement": False,
                    "ripisylve": False,
                    "sous_ligne_electrique": False,
                },
            },
            {
                "id": "P2",
                "type": "TO_PLANT",
                "latLngs": [
                    {"lat": 43.0695, "lng": 0.4423},
                    {"lat": 43.0693, "lng": 0.4426},
                ],
                "additionalData": {
                    "bord_voie": False,
                    "type_haie": "alignement",
                    "proximite_mare": False,
                    "sur_parcelle_pac": False,
                    "connexion_boisement": False,
                    "ripisylve": False,
                    "sous_ligne_electrique": False,
                },
            },
            {
                "id": "D1",
                "type": "TO_REMOVE",
                "latLngs": [
                    {"lat": 43.0698, "lng": 0.4423},
                    {"lat": 43.0695, "lng": 0.4426},
                ],
                "additionalData": {
                    "bord_voie": True,
                    "type_haie": "alignement",
                    "vieil_arbre": False,
                    "proximite_mare": False,
                    "mode_destruction": "arrachage",
                    "sur_parcelle_pac": False,
                    "connexion_boisement": False,
                    "ripisylve": False,
                },
            },
            {
                "id": "D2",
                "type": "TO_REMOVE",
                "latLngs": [
                    {"lat": 43.0698, "lng": 0.4426},
                    {"lat": 43.0695, "lng": 0.443},
                ],
                "additionalData": {
                    "bord_voie": False,
                    "type_haie": "alignement",
                    "vieil_arbre": False,
                    "proximite_mare": False,
                    "mode_destruction": "arrachage",
                    "sur_parcelle_pac": False,
                    "connexion_boisement": False,
                    "ripisylve": False,
                },
            },
            {
                "id": "D3",
                "type": "TO_REMOVE",
                "latLngs": [
                    {"lat": 43.0700, "lng": 0.4426},
                    {"lat": 43.0698, "lng": 0.4428},
                ],
                "additionalData": {
                    "bord_voie": True,
                    "type_haie": "arbustive",
                    "vieil_arbre": False,
                    "proximite_mare": False,
                    "mode_destruction": "arrachage",
                    "sur_parcelle_pac": False,
                    "connexion_boisement": False,
                    "ripisylve": False,
                },
            },
        ]
    )

    data = {
        "motif": "amelioration_culture",
        "reimplantation": "replantation",
        "localisation_pac": "non",
        "haies": hedges,
        "travaux": "destruction",
        "contexte": "non",
        "element": "haie",
        "department": 44,
    }
    moulinette_data = {"initial": data, "data": data}

    regulation = RegulationFactory(regulation="alignement_arbres")
    CriterionFactory(
        title="Alignements arbres L350-3",
        regulation=regulation,
        evaluator="envergo.moulinette.regulations.alignementarbres.AlignementsArbresCalvadosBeforeRu",
        activation_map=france_map,
        activation_mode="department_centroid",
    )
    petition_project = PetitionProjectFactory(hedge_data=hedges)
    DCConfigHaieFactory()

    moulinette = MoulinetteHaie(moulinette_data)
    assert moulinette.is_valid(), moulinette.form_errors
    plantation_eval = PlantationEvaluator(moulinette, moulinette.catalog["haies"])
    context = alignement_arbres_regulation_get_instructor_view_context(
        moulinette.alignement_arbres._evaluator,
        petition_project,
        moulinette,
        plantation_eval,
    )
    context.update(
        alignement_arbres_get_instructor_view_context(
            moulinette.alignement_arbres.alignement_arbres_calvados_before_ru._evaluator,
            petition_project,
            moulinette,
            plantation_eval,
        )
    )
    aa_bord_voie_destruction_hedge = context["aa_bord_voie_destruction_detail"][0]
    assert (
        aa_bord_voie_destruction_hedge.length
        == context["length_to_remove_aa_bord_voie"]
    )
    assert aa_bord_voie_destruction_hedge.type == "TO_REMOVE"
    assert aa_bord_voie_destruction_hedge.hedge_type == "alignement"
    assert aa_bord_voie_destruction_hedge.prop("bord_voie") is True

    aa_non_bord_voie_destruction_hedge = context["aa_non_bord_voie_destruction_detail"][
        0
    ]
    assert (
        aa_non_bord_voie_destruction_hedge.length
        == context["length_to_remove_aa_non_bord_voie"]
    )
    assert aa_non_bord_voie_destruction_hedge.type == "TO_REMOVE"
    assert aa_non_bord_voie_destruction_hedge.hedge_type == "alignement"
    assert aa_non_bord_voie_destruction_hedge.prop("bord_voie") is False

    non_aa_bord_voie_destruction_hedge = context["non_aa_bord_voie_destruction_detail"][
        0
    ]
    assert (
        non_aa_bord_voie_destruction_hedge.length
        == context["length_to_remove_non_aa_bord_voie"]
    )
    assert non_aa_bord_voie_destruction_hedge.type == "TO_REMOVE"
    assert non_aa_bord_voie_destruction_hedge.hedge_type == "arbustive"
    assert non_aa_bord_voie_destruction_hedge.prop("bord_voie") is True

    aa_bord_voie_to_plant_hedge = context["aa_bord_voie_plantation_detail"][0]
    assert aa_bord_voie_to_plant_hedge.length == context["length_to_plant_aa_bord_voie"]
    assert aa_bord_voie_to_plant_hedge.type == "TO_PLANT"
    assert aa_bord_voie_to_plant_hedge.hedge_type == "alignement"
    assert aa_bord_voie_to_plant_hedge.prop("bord_voie") is True


def test_loi_sur_leau_haie_get_instructor_view_context(france_map):  # noqa
    """The getter exposes only the ripisylve hedges (to remove and to plant)."""

    regulation = RegulationFactory(
        regulation="loi_sur_leau_haie",
        evaluator="envergo.moulinette.regulations.loi_sur_leau_haie.LoiSurLeauHaieRegulation",
    )
    for title, evaluator in [
        ("Loi sur l'eau Haie HRU", "LoiSurLeauHaieHru"),
        ("Loi sur l'eau Haie L350-3", "LoiSurLeauHaieL3503"),
        ("Loi sur l'eau Haie RU", "LoiSurLeauHaieRu"),
    ]:
        CriterionFactory(
            title=title,
            regulation=regulation,
            evaluator=f"envergo.moulinette.regulations.loi_sur_leau_haie.{evaluator}",
            activation_map=france_map,
            activation_mode="department_centroid",
        )

    data = make_moulinette_haie_data(
        hedge_data=[
            make_hedge(hedge_id="D1", type_haie="mixte", ripisylve=True),
            make_hedge(hedge_id="D2", type_haie="mixte", ripisylve=False),
            make_hedge(
                hedge_id="P1",
                hedge_type="TO_PLANT",
                type_haie="mixte",
                ripisylve=True,
            ),
        ],
        reimplantation="replantation",
    )
    petition_project = PetitionProjectFactory(hedge_data=data["data"]["haies"])
    DCConfigHaieFactory()

    moulinette = MoulinetteHaie(data)
    assert moulinette.is_valid(), moulinette.form_errors
    plantation_eval = PlantationEvaluator(moulinette, moulinette.catalog["haies"])

    context = loi_sur_leau_haie_get_instructor_view_context(
        moulinette.loi_sur_leau_haie.get_evaluator(),
        petition_project,
        moulinette,
        plantation_eval,
    )

    ripisylve_ids = {hedge.id for hedge in context["ripisylve_hedges"]}
    assert ripisylve_ids == {"D1", "P1"}
    assert "D2" not in ripisylve_ids


@pytest.mark.haie
@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("gql.Client.execute")
def test_get_message_project_via_demarche_numerique(mock_gql_execute, haie_user, site):
    """Test send message for project via Démarche numérique"""
    # GIVEN a project with a valid dossier in « Démarche numérique »
    mock_gql_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    DCConfigHaieFactory()

    petition_project = PetitionProjectFactory()

    # Fetch project from « Démarche numérique » to create it
    dossier = get_demarche_numerique_dossier(petition_project)
    assert dossier.id == "RG9zc2llci0yMzE3ODQ0Mw=="

    # WHEN I get messages for this dossier
    mock_gql_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    messages, instructor_emails, petitioner_email = get_messages_and_senders_from_ds(
        petition_project
    )
    # THEN Messages are returned
    assert len(messages) == 8
    assert instructor_emails == ["instructeur@guh.gouv.fr"]
    assert petitioner_email == "grace.hopper@example.com"


@pytest.mark.haie
@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("gql.Client.execute")
def test_send_message_project_via_demarche_numerique(mock_gql_execute, haie_user, site):
    """Test send message for project via Démarche numérique"""

    DCConfigHaieFactory()

    petition_project = PetitionProjectFactory()

    # Fetch project from « Démarche numérique » to create it
    mock_gql_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    dossier = get_demarche_numerique_dossier(petition_project)
    assert dossier.id == "RG9zc2llci0yMzE3ODQ0Mw=="

    # WHEN I send message for this dossier
    mock_gql_execute.return_value = DOSSIER_SEND_MESSAGE_FAKE_RESPONSE["data"]
    message_body = "Bonjour ! Un nouveau message"
    result = send_message_dossier_ds(petition_project, message_body)

    # THEN messages has this new message
    assert result == {
        "clientMutationId": "1234",
        "errors": None,
        "message": {"body": "Bonjour ! Un nouveau message"},
    }

    # WHEN I send malformated
    mock_gql_execute.side_effect = None
    mock_gql_execute.return_value = DOSSIER_SEND_MESSAGE_FAKE_RESPONSE_ERROR["data"]
    message_body = "Bonjour ! Un nouveau message"
    result = send_message_dossier_ds(petition_project, message_body)

    # THEN I receive an error
    assert result is None


@pytest.mark.haie
@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("requests.sessions.Session.request")
@patch("gql.Client.execute")
def test_send_message_project_via_demarches_numerique_with_attachments(
    mock_gql_execute, mock_request_put, haie_user, site
):
    """Test send message for project via Démarche numérique"""

    DCConfigHaieFactory()

    petition_project = PetitionProjectFactory()

    # Fetch project from « Démarche numérique » to create it
    mock_gql_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    dossier = get_demarche_numerique_dossier(petition_project)
    assert dossier.id == "RG9zc2llci0yMzE3ODQ0Mw=="

    # WHEN I send message for this dossier with attachment
    mock_gql_execute.side_effect = [
        CREATEUPLOAD_FAKE_RESPONSE["data"],
        DOSSIER_SEND_MESSAGE_ATTACHMENT_FAKE_RESPONSE["data"],
    ]
    mock_request_put.result = "lala"

    message_body = "Bonjour ! Un nouveau message"
    attachment = SimpleUploadedFile(FILE_TEST_PATH.name, FILE_TEST_PATH.read_bytes())
    result = send_message_dossier_ds(
        petition_project, message_body, attachment_file=attachment
    )

    # The client must not close the borrowed attachment: the closing flow
    # reuses it afterwards (saved to storage), and closing it here breaks that
    # save on object-storage backends ("read of closed file").
    assert not attachment.closed

    # THEN messages has this new message
    assert result == {
        "clientMutationId": "1234",
        "errors": None,
        "message": {"body": "Bonjour ! Un nouveau message"},
        "attachments": [
            {
                "__typename": "File",
                "filename": "Coriandrum_sativum.jpg",
                "contentType": "image/jpeg",
                "checksum": "RiNssRjMcFaITvQMLk6zNw==",
                "byteSize": "21053",
                "url": "https://upload.wikimedia.org/wikipedia/commons/1/13/Coriandrum_sativum_-_K%C3%B6hler%E2%80%93s_Medizinal-Pflanzen",  # noqa: 501
                "createdAt": "2025-07-17T17:25:13+02:00",
            }
        ],
    }


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE_DISABLED)
def test_update_demarches_numerique_state():
    # GIVEN a petition project in "en construction" state
    petition_project = PetitionProjectFactory(
        demarche_numerique_state="en_construction"
    )

    # WHEN I update its status to "en instruction"
    update_demarche_numerique_status(
        petition_project, DossierState.en_instruction.value
    )

    # THEN the status is updated
    petition_project.refresh_from_db()
    assert (
        petition_project.demarche_numerique_state == DossierState.en_instruction.value
    )
    assert petition_project.prefetched_dossier.state == DossierState.en_instruction

    # WHEN I update its status to "Accepté"
    update_demarche_numerique_status(petition_project, DossierState.accepte.value)

    # THEN the status is updated
    petition_project.refresh_from_db()
    assert petition_project.demarche_numerique_state == DossierState.accepte.value
    assert petition_project.prefetched_dossier.state == DossierState.accepte

    # WHEN I update its status to "Refusé"
    update_demarche_numerique_status(petition_project, DossierState.refuse.value)

    # THEN the status is updated
    petition_project.refresh_from_db()
    assert petition_project.demarche_numerique_state == DossierState.refuse.value
    assert petition_project.prefetched_dossier.state == DossierState.refuse

    # WHEN I update its status to "Classé sans suite"
    update_demarche_numerique_status(petition_project, DossierState.sans_suite.value)

    # THEN the status is updated
    petition_project.refresh_from_db()
    assert petition_project.demarche_numerique_state == DossierState.sans_suite.value
    assert petition_project.prefetched_dossier.state == DossierState.sans_suite


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE_DISABLED)
@patch("envergo.petitions.tasks.notify")
def test_update_demarches_numerique_state_sends_no_outside_change_alert(
    mock_notify, django_capture_on_commit_callbacks
):
    """A status change made from the guichet is not reported as made outside it."""
    petition_project = PetitionProjectFactory(
        demarche_numerique_state="en_construction"
    )

    with django_capture_on_commit_callbacks(execute=True):
        update_demarche_numerique_status(
            petition_project, DossierState.en_instruction.value
        )

    assert not mock_notify.called


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.services.DemarcheNumeriqueClient.pass_dossier_to_instruction")
def test_status_change_keeps_a_message_date_saved_meanwhile(mock_mutation):
    """A status change does not overwrite data another sync committed after the page loaded."""
    petition_project = PetitionProjectFactory(
        demarche_numerique_state="en_construction",
        demarche_numerique_dossier_id="RG9zc2llci0yMzE3ODQ0Mw==",
    )
    # State-change mutations return the dossier without its messages
    mock_mutation.return_value = {
        "dossier": {"id": "RG9zc2llci0yMzE3ODQ0Mw==", "state": "en_instruction"}
    }
    newer_message_date = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
    PetitionProject.objects.filter(pk=petition_project.pk).update(
        latest_petitioner_msg=newer_message_date
    )

    update_demarche_numerique_status(
        petition_project, DossierState.en_instruction.value
    )

    petition_project.refresh_from_db()
    assert petition_project.latest_petitioner_msg == newer_message_date
    assert petition_project.demarche_numerique_state == "en_instruction"


def test_bcae8_get_instructor_view_context():  # noqa
    """bcae8_get_instructor_view_context (Ru/Hru/L3503) only reads petition_project.hedge_data,
    dispatching hedges into three category buckets (régime unique, alignements
    d'arbres, hors régime unique), each split into pac / non_pac and
    to_plant / to_remove. evaluator and moulinette aren't used by this getter,
    so they're passed as None.
    """
    hedges = HedgeDataFactory(
        data=[
            {
                "id": "D-ru-pac",
                "type": "TO_REMOVE",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {"type_haie": "arbustive", "sur_parcelle_pac": True},
            },
            {
                "id": "P-ru-nonpac",
                "type": "TO_PLANT",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "type_haie": "arbustive",
                    "sur_parcelle_pac": False,
                },
            },
            {
                "id": "D-aa-pac",
                "type": "TO_REMOVE",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "type_haie": "alignement",
                    "bord_voie": True,
                    "sur_parcelle_pac": True,
                },
            },
            {
                "id": "P-hru-nonpac",
                "type": "TO_PLANT",
                "latLngs": [
                    {"lat": 43.0693, "lng": 0.4421},
                    {"lat": 43.0691, "lng": 0.4423},
                ],
                "additionalData": {
                    "type_haie": "mixte",
                    "bord_batiment": True,
                    "sur_parcelle_pac": False,
                },
            },
        ]
    )
    petition_project = PetitionProjectFactory(hedge_data=hedges)

    info = bcae8_get_instructor_view_context(None, petition_project, None)

    details = info["pac_hedges_details"]

    def ids(hedge_list):
        return {h.id for h in hedge_list}

    assert ids(details["Haies régime unique"]["pac"][TO_REMOVE]) == {"D-ru-pac"}
    assert ids(details["Haies régime unique"]["pac"][TO_PLANT]) == set()
    assert ids(details["Haies régime unique"]["non_pac"][TO_PLANT]) == {"P-ru-nonpac"}
    assert ids(details["Haies régime unique"]["non_pac"][TO_REMOVE]) == set()

    assert ids(details["Alignements d'arbres"]["pac"][TO_REMOVE]) == {"D-aa-pac"}
    assert ids(details["Alignements d'arbres"]["pac"][TO_PLANT]) == set()
    assert ids(details["Alignements d'arbres"]["non_pac"][TO_PLANT]) == set()
    assert ids(details["Alignements d'arbres"]["non_pac"][TO_REMOVE]) == set()

    assert ids(details["Haies hors régime uniques"]["non_pac"][TO_PLANT]) == {
        "P-hru-nonpac"
    }
    assert ids(details["Haies hors régime uniques"]["non_pac"][TO_REMOVE]) == set()
    assert ids(details["Haies hors régime uniques"]["pac"][TO_PLANT]) == set()
    assert ids(details["Haies hors régime uniques"]["pac"][TO_REMOVE]) == set()


@pytest.mark.parametrize(
    "evaluator_class,expected_getter",
    [
        (Bcae8BeforeRu, bcae8_before_ru_get_instructor_view_context),
        (Bcae8Hru, bcae8_get_instructor_view_context),
        (Bcae8L3503, bcae8_get_instructor_view_context),
        (Bcae8Ru, bcae8_get_instructor_view_context),
    ],
)
def test_every_bcae8_evaluator_has_an_instructor_view_context(
    evaluator_class, expected_getter
):
    """Instructor-view context getters are dispatched on the exact evaluator class.

    A BCAE8 evaluator that is not registered silently loses the PAC figures on
    the instructor page, so the registration is asserted for each of them.
    Bcae8BeforeRu has its own dedicated getter, distinct from the other three
    evaluators (which share one).
    """
    assert (
        _evaluator_instructors_information_registry.get(evaluator_class)
        is expected_getter
    )


class TestDeclarationReceiptMessage:
    """The receipt the applicant gets on deposit and on resumption of instruction."""

    PROHIBITION_RANGE = DateRange(datetime.date(2026, 3, 18), datetime.date(2026, 9, 1))
    RECEIVED_ON = datetime.date(2026, 10, 5)
    DUE_DATE = datetime.date(2026, 12, 5)

    CONFIG_DEFAULTS = {
        "prohibition_range": PROHIBITION_RANGE,
        "guh_structure": "Direction départementale des territoires",
        "guh_service_name": "Service Eau et Environnement",
        "guh_address": "50, Bd de Lyon\n02011 LAON",
        "guh_phone": "+33323246400",
    }

    def make_project(self, hedges=None, raw_dossier=None, **config_overrides):
        """An RU project whose département has GUH contacts and a prohibition period."""
        config = {**self.CONFIG_DEFAULTS, **config_overrides}
        RUConfigHaieFactory(**config)

        if hedges is None:
            hedges = [
                make_hedge_factory(30, type_haie="arbustive", id="D1"),
                make_hedge_factory(22, type_haie="mixte", id="D2"),
                make_hedge_factory(60, type_haie="arbustive", id="P1", to_plant=True),
            ]
        return PetitionProjectFactory(
            hedge_data=HedgeDataFactory(hedges=hedges),
            demarche_numerique_raw_dossier=raw_dossier or {},
        )

    def render(self, project, received_on=RECEIVED_ON, due_date=DUE_DATE):
        return declaration_receipt_message(project, received_on, due_date)

    def test_receipt_lists_the_hedges_to_remove_and_to_plant(self):
        message = self.render(self.make_project())

        assert "Linéaires de haie à détruire :" in message
        assert "- D1 : haie arbustive, 30\u00a0m" in message
        # Under the régime unique, a "mixte" hedge reads "arborée"
        assert "- D2 : haie arborée, 22\u00a0m" in message
        assert "Linéaires à planter en compensation :" in message
        assert "- P1 : haie arbustive, 60\u00a0m" in message

    def test_receipt_drops_the_plantation_block_when_nothing_is_planted(self):
        project = self.make_project(
            hedges=[make_hedge_factory(30, type_haie="arbustive", id="D1")]
        )

        message = self.render(project)

        assert "Linéaires de haie à détruire :" in message
        assert "Linéaires à planter en compensation" not in message

    def test_receipt_names_the_commune_declared_in_the_dossier(self):
        """The commune is the one shown in the dossier header, ds_info.city."""
        project = self.make_project(
            raw_dossier=GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"],
            demarche_numerique_config__display_fields={
                "project_url": "ABC123",
                "city": "Q2hhbXAtNDcyOTE4Nw==",
            },
        )

        message = self.render(project)

        commune_sentence = "situés principalement sur la commune de Laon (02000)."
        assert commune_sentence in message
        assert message.index(commune_sentence) < message.index(
            "Linéaires à planter en compensation :"
        )

    def test_receipt_keeps_french_apostrophes_unescaped(self):
        """The body goes to the messagerie as plain text, never as HTML."""
        project = self.make_project(guh_service_name="Service de l'Eau")

        message = self.render(project)

        assert "Service de l'Eau" in message

    def test_receipt_omits_the_commune_when_the_dossier_does_not_carry_one(self):
        message = self.render(self.make_project())

        assert "sur la commune de" not in message

    def test_receipt_states_the_reception_date_the_due_date_and_the_project_url(self):
        project = self.make_project()

        message = self.render(project)

        assert "réceptionnée le 5 octobre 2026" in message
        assert (
            "Vous ne pouvez pas commencer le projet avant le 5 décembre 2026" in message
        )
        consultation_url = (
            f"https://{settings.ENVERGO_HAIE_DOMAIN}"
            f"/projet/{project.reference}/consultation/"
        )
        assert consultation_url in message

    def test_receipt_names_the_prohibition_period(self):
        message = self.render(self.make_project())

        assert "sur les haies, du 18 mars au 31 août inclus," in message

    def test_receipt_names_the_prohibition_period_of_the_area_covering_the_hedges(self):
        """An area overriding the period over the hedges to remove sets the receipt period."""
        project = self.make_project()
        area_range = DateRange(datetime.date(2026, 3, 1), datetime.date(2026, 10, 1))
        ConfigHaieAreaFactory(config=project.config, prohibition_range=area_range)

        message = self.render(project)

        assert "du 1er mars au 30 septembre inclus" in message

    def test_receipt_falls_back_on_the_prefectural_order_without_a_prohibition_period(
        self,
    ):
        message = self.render(self.make_project(prohibition_range=None))

        assert "(fixée par arrêté préfectoral)" in message
        assert "du 18 mars au 31 août" not in message

    def test_due_date_outside_the_prohibition_period_frees_the_works(self):
        message = self.render(self.make_project())

        assert "accord tacite et vous pourrez commencer vos travaux." in message

    def test_due_date_inside_the_prohibition_period_defers_the_works(self):
        project = self.make_project()

        # The period repeats every year, so a 2026 range answers a 2027 due date.
        message = self.render(
            project,
            received_on=datetime.date(2027, 5, 1),
            due_date=datetime.date(2027, 7, 1),
        )

        deferral = "Vous pourrez commencer vos travaux à la fin de la période d’interdiction, le 1 septembre 2027."
        assert deferral in message

    def test_receipt_signs_with_the_guh_contacts_of_the_department(self):
        message = self.render(self.make_project())

        assert "Le guichet unique de la haie – Loire-Atlantique (44)" in message
        assert "Direction départementale des territoires" in message
        assert "Service Eau et Environnement" in message
        assert "50, Bd de Lyon\n02011 LAON" in message
        assert "Tel. : 03 23 24 64 00" in message

    def test_receipt_omits_the_guh_contact_lines_left_blank(self):
        """A blank contact leaves no empty line behind in the signature."""
        project = self.make_project(guh_service_name="")

        message = self.render(project)

        _, signature = message.split("Le guichet unique de la haie – ")
        assert signature.strip() == (
            "Loire-Atlantique (44)\n"
            "\n"
            "Direction départementale des territoires\n"
            "50, Bd de Lyon\n"
            "02011 LAON\n"
            "Tel. : 03 23 24 64 00"
        )


class TestAttestationNonOpposition:
    """The attestation the applicant gets once silence means agreement."""

    PROHIBITION_RANGE = DateRange(datetime.date(2026, 3, 18), datetime.date(2026, 9, 1))
    AGREEMENT_DATE = datetime.date(2026, 12, 5)

    def make_project(self, hedges=None, **config_overrides):
        """An RU project with a dossier and a prohibition period in its département."""
        config = {"prohibition_range": self.PROHIBITION_RANGE, **config_overrides}
        RUConfigHaieFactory(**config)

        if hedges is None:
            hedges = [
                make_hedge_factory(10, type_haie="arbustive", id="D1"),
                make_hedge_factory(20, type_haie="arbustive", id="D2"),
                make_hedge_factory(22, type_haie="mixte", id="D3"),
                make_hedge_factory(85, type_haie="mixte", id="P1", to_plant=True),
            ]
        return PetitionProjectFactory(
            hedge_data=HedgeDataFactory(hedges=hedges),
            demarche_numerique_raw_dossier=GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"],
        )

    def render(self, project, agreement_date=AGREEMENT_DATE):
        """The HTML with spaces and line breaks collapsed, as the PDF shows it."""
        html = attestation_non_opposition_html(project, agreement_date)
        return re.sub(r"[ \n]+", " ", html)

    def test_attestation_names_the_dossier_the_applicant_and_the_department(self):
        """The title and the opening name the dossier, its applicant and its préfet."""
        html = self.render(self.make_project())

        assert "Attestation de non-opposition" in html
        assert "Dossier n° 2105-9675" in html
        assert "présenté par LAMARR Hedy" in html
        assert "Le Préfet du département Loire-Atlantique (44)" in html

    def test_attestation_links_to_the_public_hedges_map(self, settings):
        """The hedges are located on the public map of the dossier."""
        settings.ENVERGO_HAIE_DOMAIN = "haie.example.org"
        project = self.make_project()

        html = self.render(project)

        url = (
            "https://haie.example.org/haies/"
            f"{project.demarche_numerique_dossier_number}/"
        )
        assert f'<a href="{url}">{url}</a>' in html

    def test_attestation_names_the_commune_declared_in_the_dossier(self):
        """The commune comes from the dossier field the département configured."""
        project = self.make_project(
            demarche_numerique_config__display_fields={
                "project_url": "ABC123",
                "city": "Q2hhbXAtNDcyOTE4Nw==",
            },
        )

        html = self.render(project)

        assert "destruction de haie située sur la commune de Laon (02000) lui" in html

    def test_attestation_omits_the_commune_when_the_dossier_does_not_carry_one(self):
        """Without a commune, the sentence still reads correctly."""
        html = self.render(self.make_project())

        assert "destruction de haie lui donnant droit" in html

    def test_attestation_sums_the_lengths_of_each_hedge_type(self):
        """Hedges are listed per type, with the régime unique labels."""
        html = self.render(self.make_project())

        # Under the régime unique, a "mixte" hedge reads "arborée".
        to_remove = (
            "Linéaires à détruire :</p> <ul> "
            "<li>Haie arbustive, 30\u00a0m</li> <li>Haie arborée, 22\u00a0m</li> </ul>"
        )
        to_plant = (
            "Linéaires à planter en compensation :</p> <ul> "
            "<li>Haie arborée, 85\u00a0m</li> </ul>"
        )
        assert to_remove in html
        assert to_plant in html

    def test_attestation_omits_the_plantation_list_when_nothing_is_planted(self):
        """A project without plantation shows no empty plantation list."""
        project = self.make_project(
            hedges=[make_hedge_factory(30, type_haie="arbustive", id="D1")]
        )

        html = self.render(project)

        assert "Linéaires à planter en compensation" not in html

    def test_works_start_on_the_agreement_date_outside_the_prohibition_period(self):
        """Works may start on the day the attestation is signed."""
        html = self.render(self.make_project())

        assert "à partir de la date du 5 décembre 2026" in html
        assert "<p>le 5 décembre 2026</p>" in html  # Signature date

    def test_works_start_after_the_prohibition_period_when_agreed_inside_it(self):
        """Works may start once the prohibition period ends."""
        html = self.render(
            self.make_project(), agreement_date=datetime.date(2027, 7, 1)
        )

        assert "à partir de la date du 1er septembre 2027" in html
        assert "<p>le 1er juillet 2027</p>" in html  # Signature date

    def test_attestation_names_the_prohibition_period(self):
        """The reminder gives the département's prohibition dates."""
        html = self.render(self.make_project())

        assert (
            "fixée par arrêté préfectoral, soit du 18 mars au 31 août inclus, sauf cas"
            in html
        )

    def test_attestation_names_the_prohibition_period_of_the_area_covering_the_hedges(
        self,
    ):
        """An area overriding the period over the hedges to remove sets the reminder dates."""
        project = self.make_project()
        area_range = DateRange(datetime.date(2026, 3, 1), datetime.date(2026, 10, 1))
        ConfigHaieAreaFactory(config=project.config, prohibition_range=area_range)

        html = self.render(project)

        assert "soit du 1er mars au 30 septembre inclus, sauf cas" in html

    def test_attestation_cites_the_order_alone_without_a_prohibition_period(self):
        """Without configured dates, the reminder cites the préfectoral order only."""
        html = self.render(self.make_project(prohibition_range=None))

        assert "fixée par arrêté préfectoral, sauf cas particuliers" in html

    def test_attestation_renders_as_a_pdf(self, collected_fonts):
        """The attestation renders with every font it loads."""
        pdf = attestation_non_opposition_pdf(self.make_project(), self.AGREEMENT_DATE)

        assert pdf.startswith(b"%PDF-")

    def test_attestation_requires_the_cached_dossier(self):
        """Rendering fails without the cached « Démarche numérique » dossier."""
        project = self.make_project()
        project.demarche_numerique_raw_dossier = {}

        with pytest.raises(
            ValueError, match="no cached « Démarche numérique » dossier"
        ):
            attestation_non_opposition_html(project, self.AGREEMENT_DATE)

    def test_attestation_requires_the_applicant_name(self):
        """Rendering fails when the applicant has no name."""
        project = self.make_project()
        raw_dossier = copy.deepcopy(project.demarche_numerique_raw_dossier)
        raw_dossier["demandeur"].update(nom="", prenom="")
        project.demarche_numerique_raw_dossier = raw_dossier

        with pytest.raises(ValueError, match="the applicant has no name"):
            attestation_non_opposition_html(project, self.AGREEMENT_DATE)


@pytest.mark.parametrize(
    "message, expected",
    [
        ("Guichet\nDDTM\nLAON", "Guichet<br>DDTM<br>LAON"),
        ("Guichet\r\nDDTM\r\nLAON", "Guichet<br>DDTM<br>LAON"),
        ("Un.\n\nDeux.", "Un.\n\nDeux."),
        ("Motif :\n- un\n- deux", "Motif :\n- un\n- deux"),
        ("Motif :\n\n1. un\n2. deux", "Motif :\n\n1. un\n2. deux"),
    ],
    ids=["lines", "browser line endings", "paragraphs", "bullets", "numbers"],
)
def test_keep_line_breaks_on_demarche_numerique(message, expected):
    """Lines stay in one paragraph, while paragraphs and lists keep their line breaks."""
    assert keep_line_breaks_on_demarche_numerique(message) == expected
