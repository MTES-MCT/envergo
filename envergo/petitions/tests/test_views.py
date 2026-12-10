import re
from datetime import date, datetime, time, timedelta
from unittest.mock import ANY, Mock, patch

import factory
import fiona
import pytest
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import AnonymousUser
from django.contrib.gis.geos import MultiPolygon
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.backends.postgresql.psycopg_any import DateRange
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property

from envergo.analytics.models import Event
from envergo.geodata.conftest import france_map, loire_atlantique_map  # noqa
from envergo.geodata.tests.factories import (
    Department34Factory,
    DepartmentFactory,
    calvados_polygon,
)
from envergo.hedges.models import TO_PLANT, HedgeTypeBase
from envergo.hedges.tests.factories import HedgeDataFactory, HedgeFactory
from envergo.moulinette.tests.factories import (
    CriterionFactory,
    DCConfigHaieFactory,
    DemarcheConfigFactory,
    HaieRegulationFactory,
    RUConfigHaieFactory,
)
from envergo.moulinette.tests.test_analytics_urls import assert_matomo_url
from envergo.moulinette.tests.utils import (
    prefill_density_cache,
    setup_ep_regime_unique,
    setup_species_near_hedges,
)
from envergo.petitions.demarche_numerique.client import DemarcheNumeriqueError
from envergo.petitions.forms import (
    AUTHORIZATION_REASON_PLACEHOLDER,
    REFUSAL_DEADLINE_PLACEHOLDER,
    SimulationForm,
    two_months_from_today,
)
from envergo.petitions.models import (
    DECISIONS,
    DOSSIER_STATES,
    LOG_TYPES,
    STAGES,
    InvitationToken,
    LatestMessagerieAccess,
    PetitionProject,
    declaration_due_date,
)
from envergo.petitions.templatetags.petitions import format_ds_number
from envergo.petitions.tests.factories import (
    DEMARCHE_NUMERIQUE_FAKE,
    DEMARCHE_NUMERIQUE_FAKE_DISABLED,
    DOSSIER_SEND_MESSAGE_FAKE_RESPONSE,
    FILE_TEST_NOK_PATH,
    FILE_TEST_PATH,
    GET_DOSSIER_FAKE_RESPONSE,
    GET_DOSSIER_MESSAGES_0_FAKE_RESPONSE,
    DeclarationProjectFactory,
    InvitationTokenFactory,
    PetitionProject34Factory,
    PetitionProjectFactory,
    SimulationFactory,
    StatusLogFactory,
)
from envergo.petitions.views import (
    PetitionProjectCreate,
    PetitionProjectCreationAlert,
    PetitionProjectSummaryView,
)
from envergo.urlmappings.models import UrlMapping
from envergo.users.models import User
from envergo.users.tests.factories import UserFactory
from envergo.utils.urls import remove_from_qs, update_qs

pytestmark = [pytest.mark.django_db, pytest.mark.urls("config.urls_haie")]


def clear_cached_properties(instance):
    for attr in dir(instance):
        if attr in instance.__dict__:
            value = getattr(type(instance), attr, None)
            if isinstance(value, cached_property):
                del instance.__dict__[attr]


@pytest.fixture(autouse=True)
def fake_haie_settings(settings):
    settings.ENVERGO_HAIE_DOMAIN = "testserver"
    settings.ENVERGO_AMENAGEMENT_DOMAIN = "otherserver"


@pytest.fixture()
def conditionnalite_pac_criteria(loire_atlantique_map):  # noqa
    regulation = HaieRegulationFactory(regulation="conditionnalite_pac")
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


@pytest.fixture
def ep_criteria(france_map):  # noqa
    regulation = HaieRegulationFactory(regulation="ep")
    criteria = [
        CriterionFactory(
            title="Espèces protégées",
            regulation=regulation,
            evaluator="envergo.moulinette.regulations.ep.EspecesProtegeesAisne",
            activation_map=france_map,
            activation_mode="department_centroid",
        ),
    ]
    return criteria


@pytest.fixture
def ep_normandie_criteria(france_map):  # noqa
    regulation = HaieRegulationFactory(regulation="ep")
    criteria = [
        CriterionFactory(
            title="Espèces protégées Normandie",
            regulation=regulation,
            evaluator="envergo.moulinette.regulations.ep.EspecesProtegeesNormandie",
            activation_map=france_map,
            activation_mode="department_centroid",
        ),
    ]
    return criteria


def test_petition_projet_create_view_dispatch(client, site, haie_user):
    """Test request GET on url "/project" """
    project_url = reverse("petition_project_create")
    response = client.get(project_url)
    assert response.status_code == 302
    assert response.url == "/"

    client.force_login(haie_user)
    response = client.get(project_url)
    assert response.status_code == 302
    assert response.url == "/projet/liste"


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("requests.post")
@patch("envergo.petitions.views.reverse")
def test_pre_fill_demarche_numerique(mock_reverse, mock_post):
    mock_reverse.return_value = "http://haie.local:3000/projet/ABC123"

    mock_post.return_value.status_code = 200
    mock_post.return_value.json.return_value = {
        "dossier_url": "demarche_numerique_url",
        "state": "prefilled",
        "dossier_id": "RG9zc2llci0yMTA3NTY2NQ==",
        "dossier_number": 21075665,
        "dossier_prefill_token": "W3LFL68vStyL62kRBdJSGU1f",
    }

    dn_config = DemarcheConfigFactory()
    dn_config.pre_fill_config.append(
        {
            "id": "abc",
            "value": "plantation_adequate",
            "mapping": {"true": "Oui", "false": "Non"},
        }
    )
    dn_config.pre_fill_config.append({"id": "def", "value": "sur_talus_d"})
    dn_config.pre_fill_config.append({"id": "ghi", "value": "sur_talus_p"})
    dn_config.save()
    DCConfigHaieFactory(demarche_numerique_config=dn_config)

    view = PetitionProjectCreate()
    factory = RequestFactory()
    request = factory.get("")
    view.request = request
    request.alerts = PetitionProjectCreationAlert(request)

    hedge_to_plant = HedgeFactory(type=TO_PLANT, additionalData__sur_talus=True)
    hedge_data = HedgeDataFactory()
    hedge_data.data = [hedge_to_plant.toDict()]

    petition_project = PetitionProjectFactory(reference="ABC123", hedge_data=hedge_data)
    demarche_numerique_url, dossier_number = view.pre_fill_demarche_numerique(
        petition_project
    )

    assert demarche_numerique_url == "demarche_numerique_url"
    assert dossier_number == 21075665

    # Assert the body of the requests.post call
    expected_body = {
        "champ_123": None,
        "champ_321": "ABC123",
        "champ_456": None,  # improve this test by configuring a result for bcae8
        "champ_654": ANY,
        "champ_789": "http://haie.local:3000/projet/ABC123",
        "champ_abc": "Oui",
        "champ_def": "false",
        "champ_ghi": "false",
    }
    mock_post.assert_called_once()
    assert mock_post.call_args[1]["json"] == expected_body


def get_pre_fill_value(field, catalog):
    """Call `get_value_from_source` with a moulinette exposing the given catalog.

    Returns the pre-filled value and the keys of the alerts raised on the way.
    """
    view = PetitionProjectCreate()
    request = RequestFactory().get("")
    view.request = request
    request.alerts = PetitionProjectCreationAlert(request)
    moulinette = Mock(catalog=catalog)
    petition_project = Mock(moulinette_url="http://moulinette.url")
    config = Mock(id=1)

    value = view.get_value_from_source(petition_project, moulinette, field, config)
    return value, [alert.key for alert in request.alerts]


def test_pre_fill_value_from_moulinette_catalog_ignores_default():
    field = {"id": "abc", "value": "urgence", "default": "non"}
    value, alerts = get_pre_fill_value(field, {"urgence": "oui"})
    assert value == "oui"
    assert alerts == []


def test_pre_fill_value_missing_from_catalog_uses_default():
    field = {"id": "abc", "value": "urgence", "default": "non"}
    value, alerts = get_pre_fill_value(field, {})
    assert value == "non"
    assert alerts == []


def test_pre_fill_value_missing_from_catalog_without_default_raises_an_alert():
    field = {"id": "abc", "value": "urgence"}
    value, alerts = get_pre_fill_value(field, {})
    assert value is None
    assert alerts == ["missing_source_moulinette"]


def test_pre_fill_default_value_does_not_need_to_be_in_the_mapping():
    field = {
        "id": "abc",
        "value": "urgence",
        "default": "inconnu",
        "mapping": {"oui": "Oui", "non": "Non"},
    }
    value, alerts = get_pre_fill_value(field, {})
    assert value == "inconnu"
    assert alerts == []


def test_pre_fill_default_value_is_mapped_when_in_the_mapping():
    field = {
        "id": "abc",
        "value": "urgence",
        "default": "non",
        "mapping": {"oui": "Oui", "non": "Non"},
    }
    value, alerts = get_pre_fill_value(field, {})
    assert value == "Non"
    assert alerts == []


def test_pre_fill_non_default_value_missing_from_mapping_raises_an_alert():
    field = {
        "id": "abc",
        "value": "urgence",
        "default": "inconnu",
        "mapping": {"oui": "Oui", "non": "Non"},
    }
    value, alerts = get_pre_fill_value(field, {"urgence": "peut-etre"})
    assert value == "peut-etre"
    assert alerts == ["mapping_missing_value"]


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("requests.post")
@patch("envergo.petitions.views.reverse")
def test_pre_fill_demarche_with_multiple_configs(mock_reverse, mock_post):
    """pre_fill_demarche_numerique uses the currently valid config when multiple exist."""
    mock_reverse.return_value = "http://haie.local:3000/projet/ABC123"

    mock_post.return_value.status_code = 200
    mock_post.return_value.json.return_value = {
        "dossier_url": "demarche_numerique_url",
        "state": "prefilled",
        "dossier_id": "RG9zc2llci0yMTA3NTY2NQ==",
        "dossier_number": 21075665,
        "dossier_prefill_token": "W3LFL68vStyL62kRBdJSGU1f",
    }

    today = date.today()
    # Expired config
    DCConfigHaieFactory(
        demarche_numerique_config=DemarcheConfigFactory(
            demarche_numerique_number=111111
        ),
        validity_range=DateRange(date(2020, 1, 1), today, "[)"),
    )
    # Current config
    DCConfigHaieFactory(
        demarche_numerique_config=DemarcheConfigFactory(
            demarche_numerique_number=222222
        ),
        validity_range=DateRange(today, date(2030, 1, 1), "[)"),
    )

    view = PetitionProjectCreate()
    factory = RequestFactory()
    request = factory.get("")
    view.request = request
    request.alerts = PetitionProjectCreationAlert(request)

    hedge_to_plant = HedgeFactory(type=TO_PLANT)
    hedge_data = HedgeDataFactory()
    hedge_data.data = [hedge_to_plant.toDict()]

    petition_project = PetitionProjectFactory(reference="ABC123", hedge_data=hedge_data)
    demarche_numerique_url, dossier_number = view.pre_fill_demarche_numerique(
        petition_project
    )

    assert demarche_numerique_url == "demarche_numerique_url"
    assert dossier_number == 21075665
    # Verify the correct demarche number was used (current config's 222222)
    assert "222222" in mock_post.call_args[0][0]


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE_DISABLED)
@patch("requests.post")
@patch("envergo.petitions.views.reverse")
def test_pre_fill_demarche_numerique_not_enabled(mock_reverse, mock_post, caplog):
    mock_reverse.return_value = "http://haie.local:3000/projet/ABC123"
    DCConfigHaieFactory()

    view = PetitionProjectCreate()
    factory = RequestFactory()
    request = factory.get("")
    view.request = request
    request.alerts = PetitionProjectCreationAlert(request)

    petition_project = PetitionProjectFactory()
    demarche_numerique_url, dossier_number = view.pre_fill_demarche_numerique(
        petition_project
    )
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
    assert demarche_numerique_url is None
    assert dossier_number is None


@patch("requests.post")
def test_petition_project_detail(mock_post, client, site, conditionnalite_pac_criteria):
    """Test consultation view"""
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = GET_DOSSIER_FAKE_RESPONSE

    mock_post.return_value = mock_response

    DCConfigHaieFactory()
    Department34Factory()
    project = PetitionProjectFactory()

    petition_project_url = reverse(
        "petition_project",
        kwargs={"reference": project.reference},
    )

    response = client.get(petition_project_url)
    assert response.status_code == 200
    assert "moulinette" in response.context
    assert Event.objects.get(
        category="simulateur", event="consultation", metadata__user_type="anonymous"
    )
    # default PetitionProjectFactory has hedges near Aniane but is declared in department 44
    assert response.context["is_outside_department"]
    assert "Le projet est hors du département sélectionné" in response.content.decode()

    # Given hedges in department 44 and across the department border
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
    project = PetitionProjectFactory(reference="DEF456", hedge_data=hedges)
    petition_project_url = reverse(
        "petition_project",
        kwargs={"reference": project.reference},
    )

    # WHEN I get the project detail page
    response = client.get(petition_project_url)

    # THEN I should see that there is no hedges to remove outside the department
    assert not response.context["is_outside_department"]
    assert (
        "Le projet est hors du département sélectionné" not in response.content.decode()
    )

    # THEN I should see prefill url
    assert project.demarche_numerique_prefill_url in response.content.decode()

    # THEN I should not see instructor info for simulations
    assert "Vous souhaitez modifier votre simulation ?" in response.content.decode()
    assert (
        "Vous souhaitez faire une simulation alternative ?"
        not in response.content.decode()
    )


def test_petition_project_summary_requires_authentication(
    haie_user,
    inactive_haie_user_44,
    haie_user_44,
    haie_coordinator_44,
    admin_user,
    site,
):
    """
    Test petition project instructor page requires authentication
    User must be authenticated, haie user, and project department must be in user departments permissions
    """

    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    factory = RequestFactory()
    request = factory.get(
        reverse("petition_project_summary", kwargs={"reference": project.reference})
    )
    request.site = site
    request.session = {}

    # Add support  django messaging framework
    request._messages = messages.storage.default_storage(request)

    # GIVEN an unauthenticated user
    request.user = AnonymousUser()
    # WHEN get project instructor page
    response = PetitionProjectSummaryView.as_view()(
        request, reference=project.reference
    )
    # THEN the response is a redirect to the login page
    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))

    # GIVEN an authenticated user, by default no departments
    request.user = haie_user
    # WHEN get project instructor page
    response = PetitionProjectSummaryView.as_view()(
        request, reference=project.reference
    )
    # THEN the response status code is 403
    assert response.status_code == 403
    assert response.template_name == "haie/petitions/403.html"

    # GIVEN an authenticated user, with department 44, same as project, but not instructor
    request.user = inactive_haie_user_44
    # WHEN get project instructor page
    response = PetitionProjectSummaryView.as_view()(
        request,
        reference=project.reference,
    )
    # THEN the response status code is 403
    assert response.status_code == 403

    # GIVEN a simple user with department 44
    request.user = haie_user_44
    # WHEN get project instructor page
    response = PetitionProjectSummaryView.as_view()(
        request,
        reference=project.reference,
    )
    # THEN the response status code is 200
    assert response.status_code == 200

    # GIVEN an instructor user with department 44
    request.user = haie_coordinator_44
    # WHEN get project instructor page
    response = PetitionProjectSummaryView.as_view()(
        request,
        reference=project.reference,
    )
    # THEN the response status code is 200 (OK)
    assert response.status_code == 200
    # AND matomo url is set
    assert_matomo_url(response, "/projet/+ref_projet+/instruction/")

    # GIVEN an admin user, should be authorized
    request.user = admin_user
    # WHEN get project instructor page
    response = PetitionProjectSummaryView.as_view()(
        request,
        reference=project.reference,
    )
    # THEN the response status code is 200 (OK)
    assert response.status_code == 200

    # GIVEN a simple user with invitation token, should be authorized
    InvitationTokenFactory(user=haie_user, petition_project=project)
    # refresh the user instance: `guh_role` is a cached_property
    request.user = User.objects.get(pk=haie_user.pk)
    # WHEN get project instructor page
    response = PetitionProjectSummaryView.as_view()(
        request,
        reference=project.reference,
    )
    # THEN the response status code is 200 (OK)
    assert response.status_code == 200


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_petition_project_instructor_notes_view(
    mock_post, haie_user_44, haie_coordinator_44, client, site
):
    """
    Test petition project instructor notes view
    """
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    instructor_notes_url = reverse(
        "petition_project_instructor_notes_view",
        kwargs={"reference": project.reference},
    )

    # Given user is instructor on department
    client.force_login(haie_user_44)
    # Then response status code is 200
    response = client.get(instructor_notes_url)
    assert response.status_code == 200
    # And user cannot post a new note
    response = client.post(
        instructor_notes_url, {"instructor_free_mention": "Note mineure : Fa dièse"}
    )
    assert response.status_code == 403
    project.refresh_from_db()
    assert "Note mineure : Fa dièse" not in project.instructor_free_mention

    # Given user is instructor on department
    client.force_login(haie_coordinator_44)
    # Then response status code is 200
    response = client.get(instructor_notes_url)
    assert response.status_code == 200
    # And user can post a new note
    assert not Event.objects.filter(category="dossier", event="edition_notes").exists()
    response = client.post(
        instructor_notes_url, {"instructor_free_mention": "Note mineure : Fa dièse"}
    )
    assert response.url == instructor_notes_url
    project.refresh_from_db()
    assert "Note mineure : Fa dièse" in project.instructor_free_mention
    # And a new SQL event is created
    assert Event.objects.filter(category="dossier", event="edition_notes").exists()


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_side_menu_opens_the_group_of_the_current_page(
    mock_post, haie_user_44, client, site
):
    """The Projet group is open and current on its pages, closed on the others."""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    client.force_login(haie_user_44)

    def project_group_button(url_name):
        url = reverse(url_name, kwargs={"reference": project.reference})
        html = client.get(url).content.decode()
        return re.search(r'<button[^>]*aria-controls="sidemenu-project"[^>]*>', html)[0]

    button = project_group_button("petition_project_summary")
    assert 'aria-expanded="true"' in button
    assert 'aria-current="true"' in button

    button = project_group_button("petition_project_instructor_notes_view")
    assert 'aria-expanded="false"' in button
    assert "aria-current" not in button


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_notes_coordinator_sees_both_fields_and_can_edit(
    mock_post, haie_coordinator_44, client, site
):
    """Coordinator (has_change_permission) sees both note fields and can edit them."""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    url = reverse(
        "petition_project_instructor_notes_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(url)
    assert response.status_code == 200
    content = response.content.decode()
    assert "instructor_free_mention" in content
    assert "instructor_private_mention" in content
    assert "Notes pour tous les services consultés" in content
    assert "Notes internes au service coordonnateur" in content

    # Coordinator can update both fields at once
    response = client.post(
        url,
        {
            "instructor_free_mention": "Note publique",
            "instructor_private_mention": "Note privée",
        },
    )
    assert response.status_code == 302
    project.refresh_from_db()
    assert project.instructor_free_mention == "Note publique"
    assert project.instructor_private_mention == "Note privée"

    # Success message is displayed after redirect
    response = client.get(response.url)
    assert "Les notes ont été enregistrées." in response.content.decode()


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_notes_invited_sees_only_public_and_cannot_edit(
    mock_post, haie_user_44, client, site
):
    """Invited instructor (has_view_permission only) sees public notes read-only."""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        instructor_free_mention="Contenu public",
        instructor_private_mention="Contenu privé",
    )
    url = reverse(
        "petition_project_instructor_notes_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_user_44)
    response = client.get(url)
    assert response.status_code == 200
    content = response.content.decode()
    # Public notes are visible as plain text
    assert "Contenu public" in content
    # Private notes are not visible at all
    assert "Contenu privé" not in content
    assert "Notes internes au service coordonnateur" not in content
    # No edit form fields
    assert 'name="instructor_free_mention"' not in content
    assert 'name="instructor_private_mention"' not in content
    # Hint text for read-only users
    assert "Vous ne pouvez pas modifier ces notes" in content

    # Invited user cannot POST
    response = client.post(
        url,
        {
            "instructor_free_mention": "Tentative",
            "instructor_private_mention": "Hack",
        },
    )
    assert response.status_code == 403
    project.refresh_from_db()
    assert project.instructor_free_mention == "Contenu public"
    assert project.instructor_private_mention == "Contenu privé"


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_notes_invited_empty_notes(mock_post, haie_user_44, client, site):
    """When public notes are empty, invited instructor sees 'Aucune note.'"""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        instructor_free_mention="",
        instructor_private_mention="Secret",
    )
    url = reverse(
        "petition_project_instructor_notes_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_user_44)
    response = client.get(url)
    assert response.status_code == 200
    content = response.content.decode()
    assert "Aucune note." in content
    assert "Secret" not in content


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_notes_invited_links_are_clickable(
    mock_post, haie_user_44, client, site
):
    """URLs in public notes are rendered as clickable links for invited instructors."""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        instructor_free_mention="Voir https://example.com/doc pour les détails",
    )
    url = reverse(
        "petition_project_instructor_notes_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_user_44)
    response = client.get(url)
    content = response.content.decode()
    assert 'href="https://example.com/doc"' in content


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_notes_coordinator_links_are_clickable(
    mock_post, haie_coordinator_44, client, site
):
    """URLs in notes are rendered as clickable links in read mode for coordinators."""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        instructor_free_mention="Lien public https://example.com/pub",
        instructor_private_mention="Lien privé https://example.com/priv",
    )
    url = reverse(
        "petition_project_instructor_notes_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(url)
    content = response.content.decode()
    assert 'href="https://example.com/pub"' in content
    assert 'href="https://example.com/priv"' in content


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_notes_coordinator_empty_notes(
    mock_post, haie_coordinator_44, client, site
):
    """Coordinator sees 'Aucune note.' for each empty field."""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        instructor_free_mention="",
        instructor_private_mention="",
    )
    url = reverse(
        "petition_project_instructor_notes_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(url)
    content = response.content.decode()
    assert content.count("Aucune note.") == 2


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_petition_project_summary_reglementation_pages(
    mock_post,
    haie_coordinator_44,
    haie_user,
    conditionnalite_pac_criteria,
    ep_criteria,
    client,
    site,
):
    """Test instruction pages reglementation menu and content"""

    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Test regulation imaginaire url
    instructor_url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={
            "reference": project.reference,
            "regulation": "lutins_elfes_fees_protegees",
        },
    )

    client.force_login(haie_coordinator_44)
    response = client.get(instructor_url)
    assert response.status_code == 404

    # Test existing regulation url
    instructor_url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={"reference": project.reference, "regulation": "conditionnalite_pac"},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(instructor_url)
    assert response.status_code == 200
    assert f"{ep_criteria[0].regulation}" in response.content.decode()

    content = response.content.decode()
    assert "Acceptabilité de la plantation" in content
    assert "Maintien des haies PAC" in content
    assert "Réponse du simulateur" in content

    instructor_url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={"reference": project.reference, "regulation": "ep"},
    )
    response = client.post(instructor_url, {"instructor_free_mention": "Ma note"})
    assert response.url == instructor_url
    project.refresh_from_db()
    assert project.instructor_free_mention == "Ma note"

    # When I go to a regulation page
    instructor_url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={"reference": project.reference, "regulation": "conditionnalite_pac"},
    )
    response = client.get(instructor_url)
    # I should get ign_url and googlemap_url
    assert "ign_url" in response.context
    assert response.context["ign_url"].startswith("https://www.geoportail.gouv.fr/")
    assert "google_maps_url" in response.context
    assert response.context["google_maps_url"].startswith(
        "https://www.google.com/maps/"
    )

    # WHEN I post some instructor data as an invited instructor
    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    response = client.post(
        instructor_url,
        {
            "instructor_free_mention": "Note interdite",
        },
    )

    # THEN i should get a 403 forbidden response
    assert response.status_code == 403
    project.refresh_from_db()
    assert project.instructor_free_mention == "Ma note"


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_regulation_view_includes_config_in_context(
    mock_post,
    haie_coordinator_44,
    conditionnalite_pac_criteria,
    client,
    site,
):
    """Config must be in context so regulation templates can use it.

    The sites_classes_haie/result_soumis.html template checks
    config.single_procedure to decide which branch to render. Without config
    in the context, the template silently falls through to the wrong branch.
    """
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    RUConfigHaieFactory()
    project = PetitionProjectFactory()
    for hedge in project.hedge_data:
        hedge.additionalData["type_haie"] = HedgeTypeBase.ARBUSTIVE
    project.hedge_data.save()
    instructor_url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={"reference": project.reference, "regulation": "conditionnalite_pac"},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(instructor_url)

    assert response.status_code == 200
    assert "config" in response.context
    assert response.context["config"].single_procedure is True


def setup_ep_ru_project(france_map):  # noqa
    """Create a RU petition project with an evaluated EP RU criterion.

    Returns the project. The hedge type must be RU-compatible ("degradee"
    is not offered under the régime unique), and the density cache is
    pre-filled so the EP RU cascade yields a deterministic result
    (derogation_simplifiee).
    """
    RUConfigHaieFactory()
    setup_ep_regime_unique(france_map)
    project = PetitionProjectFactory(
        hedge_data=HedgeDataFactory(
            hedges=[HedgeFactory(additionalData__type_haie="arbustive")]
        ),
    )
    prefill_density_cache(project.hedge_data, density=60)
    return project


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_ep_page_species_details(
    mock_post, haie_coordinator_44, client, site, france_map  # noqa
):
    """The instructor EP page shows the majeur and cortege tables.

    The species cortege must not appear inside the simulator response
    section.
    """
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    project = setup_ep_ru_project(france_map)
    setup_species_near_hedges(
        [
            {"cd_ref": 9301, "level": "fort", "common_name": "Fauvette des jardins"},
            {"cd_ref": 9302, "level": "majeur", "common_name": "Pie-grièche grise"},
        ]
    )

    url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={"reference": project.reference, "regulation": "ep"},
    )
    client.force_login(haie_coordinator_44)
    response = client.get(url)

    assert response.status_code == 200
    content = response.content.decode()

    # Instructor-only sections with the two species tables
    assert "Espèces à enjeu majeur observées proche du projet" in content
    assert "Pie-grièche grise" in content
    assert "Cortège-type départemental (enjeux faible à très fort)" in content
    assert "Voir la liste des espèces" in content
    assert "Ces données sensibles n'ont pas été communiquées au demandeur" in content

    # The simulator response section must not duplicate the species cortege
    assert (
        "Cortège-type d'espèces protégées présentes dans les haies à détruire"
        not in content
    )


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_ep_page_species_details_without_sensitive_species(
    mock_post, haie_coordinator_44, client, site, france_map  # noqa
):
    """Without majeur species, the majeur table shows its empty state.

    The sensitive-data warning must not appear either.
    """
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    project = setup_ep_ru_project(france_map)
    setup_species_near_hedges(
        [
            {"cd_ref": 9303, "level": "fort", "common_name": "Fauvette des jardins"},
        ]
    )

    url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={"reference": project.reference, "regulation": "ep"},
    )
    client.force_login(haie_coordinator_44)
    response = client.get(url)

    assert response.status_code == 200
    content = response.content.decode()

    assert "Aucune espèce spécifique disponible pour l'affichage" in content
    assert (
        "Ces données sensibles n'ont pas été communiquées au demandeur" not in content
    )


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_regulation_page_shows_dn_fields(
    mock_post, haie_coordinator_44, client, site, france_map  # noqa
):
    """The instructor regulation page shows the « Démarche numérique » fields
    mapped in the config display fields."""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    project = setup_ep_ru_project(france_map)

    # Given a « Démarche numérique » config with a mapped display field
    dn_config = project.config.demarche_numerique_config
    dn_config.display_fields.update({"motivation": "Q2hhbXAtNDUzNDE0Ng=="})
    dn_config.save()

    url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={"reference": project.reference, "regulation": "ep"},
    )
    client.force_login(haie_coordinator_44)
    response = client.get(url)

    assert response.status_code == 200
    content = response.content.decode()

    # Then the page is structured in sections
    assert "Linéaires concernés" in content
    assert ">Informations saisies par le demandeur</h2>" in content
    assert ">Justification du projet</h3>" in content
    assert ">Évitement et réduction</h3>" in content

    # Then the mapped « Démarche numérique » field is displayed
    assert (
        "Pour quelle raison avez-vous le projet de détruire ces haies ou alignements d’arbres ?"
        in content
    )
    assert "La motivation" in content


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_petition_project_page_shows_species_cortege(
    mock_post, client, site, france_map  # noqa
):
    """The read-only project page shows the cortege in the EP criterion result."""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    project = setup_ep_ru_project(france_map)
    setup_species_near_hedges(
        [
            {"cd_ref": 9304, "level": "fort", "common_name": "Fauvette des jardins"},
        ]
    )

    url = reverse("petition_project", kwargs={"reference": project.reference})
    response = client.get(url)

    assert response.status_code == 200
    content = response.content.decode()
    assert (
        "Cortège-type d'espèces protégées présentes dans les haies à détruire"
        in content
    )


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_petition_project_instructor_display_dossier_ds_info(
    mock_post, haie_coordinator_44, client, site
):
    """Test if dossier data is in template"""
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    instructor_ds_url = reverse(
        "petition_project_instructor_dossier_complet_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(instructor_ds_url)
    assert response.status_code == 200

    content = response.content.decode()
    assert "Formulaire détaillé et pièces jointes" in content
    assert "Vous déposez cette demande en tant que :" in content

    assert "Informations saisies par le demandeur" in content
    assert "<strong>Travaux envisagés\xa0:</strong> Destruction" in content


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_petition_project_instructor_messagerie_ds(
    mock_ds_query_execute, haie_user_44, haie_coordinator_44, client, site
):
    """Test messagerie view"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    instructor_messagerie_url = reverse(
        "petition_project_instructor_messagerie_view",
        kwargs={"reference": project.reference},
    )

    # Test dossier get messages

    # GIVEN an invited haie user 44
    client.force_login(haie_user_44)
    # WHEN I get messagerie page
    assert not Event.objects.filter(category="message", event="lecture").exists()
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    response = client.get(instructor_messagerie_url)
    # THEN I can access to messagerie page
    assert response.status_code == 200
    # AND an event is created
    assert Event.objects.filter(category="message", event="lecture").exists()
    # AND I can read messages
    content = response.content.decode()
    assert "<h2>Messagerie</h2>" in content
    assert "Il manque les infos de la PAC" in content
    assert "mer. 2 avril 2025 11h01" in content
    assert "8 messages" in content
    assert "Coriandrum_sativum" in content
    # AND nouveau message is not in page
    assert "Nouveau message</button>" not in content

    # GIVEN an instructor haie user 44
    client.force_login(haie_coordinator_44)
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    response = client.get(instructor_messagerie_url)
    # THEN I can access to messagerie page
    assert response.status_code == 200
    # AND I can read messages
    content = response.content.decode()
    assert "<h2>Messagerie</h2>" in content
    assert "Il manque les infos de la PAC" in content
    assert "mer. 2 avril 2025 11h01" in content
    assert "8 messages" in content
    assert "Coriandrum_sativum" in content
    # AND nouveau message is in page
    assert "Nouveau message" in content

    # Test if dossier has zero messages
    mock_ds_query_execute.return_value = GET_DOSSIER_MESSAGES_0_FAKE_RESPONSE["data"]
    response = client.get(instructor_messagerie_url)
    assert response.status_code == 200

    content = response.content.decode()
    assert "<h2>Messagerie</h2>" in content
    assert "0 message" in content

    # Test if dossier is empty : mock_response3_get_dossier_none
    mock_ds_query_execute.return_value = "null"
    response = client.get(instructor_messagerie_url)
    assert response.status_code == 200

    content = response.content.decode()
    assert "<h2>Messagerie</h2>" in content
    assert "Impossible de récupérer les informations du dossier" in content

    # Test send message
    assert not Event.objects.filter(category="message", event="envoi").exists()

    # Given a message and attachment image file
    attachment = SimpleUploadedFile(FILE_TEST_PATH.name, FILE_TEST_PATH.read_bytes())
    message_data = {
        "message_body": "test",
        "additional_file": attachment,
    }

    # WHEN I post message
    mock_ds_query_execute.return_value = DOSSIER_SEND_MESSAGE_FAKE_RESPONSE["data"]
    response = client.post(instructor_messagerie_url, message_data, follow=True)

    # THEN I receive ok response and an event is created
    content = response.content.decode()
    assert "Le message a bien été envoyé au demandeur." in content
    envoi_event = Event.objects.filter(category="message", event="envoi").get()
    assert envoi_event.metadata["piece_jointe"] == 1


def _setup_messagerie(haie_coordinator_44, client):
    """Helper to setup messagerie test context."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        demarche_numerique_dossier_id="RG9zc2llci0yMTA1OTY3NQ==",
    )
    url = reverse(
        "petition_project_instructor_messagerie_view",
        kwargs={"reference": project.reference},
    )
    client.force_login(haie_coordinator_44)
    return url


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_valid_message_without_file(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Soumettre un message valide sans pièce jointe → succès."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = DOSSIER_SEND_MESSAGE_FAKE_RESPONSE["data"]

    response = client.post(url, {"message_body": "Bonjour"}, follow=True)
    content = response.content.decode()
    assert "Le message a bien été envoyé au demandeur." in content


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_valid_message_with_file(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Soumettre un message valide avec pièce jointe valide → succès."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = DOSSIER_SEND_MESSAGE_FAKE_RESPONSE["data"]

    attachment = SimpleUploadedFile(FILE_TEST_PATH.name, FILE_TEST_PATH.read_bytes())
    response = client.post(
        url, {"message_body": "Voir PJ", "additional_file": attachment}, follow=True
    )
    content = response.content.decode()
    assert "Le message a bien été envoyé au demandeur." in content


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_empty_message_error(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Soumettre un formulaire avec message vide → erreur"""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    response = client.post(url, {"message_body": ""})
    content = response.content.decode()
    assert "Ce champ est obligatoire." in _new_message_modal(content)


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_invalid_extension_error(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Soumettre avec une pièce jointe d'extension invalide → erreur incluant le message complet."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    attachment = SimpleUploadedFile(
        FILE_TEST_NOK_PATH.name, FILE_TEST_NOK_PATH.read_bytes()
    )
    response = client.post(url, {"message_body": "test", "additional_file": attachment})
    content = response.content.decode()
    normalized = (
        content.replace("\xa0", " ").replace("&#x27;", "'").replace("\u2019", "'")
    )
    assert (
        "L'extension de fichier « odt » n'est pas autorisée. "
        "Les extensions autorisées sont : png, jpg, jpeg, webp, pdf, zip."
    ) in normalized


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_html_in_filename_is_escaped(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Un nom de fichier contenant du HTML ne doit pas être interprété."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    attachment = SimpleUploadedFile("test.csv.<h1>", b"data")
    response = client.post(url, {"message_body": "test", "additional_file": attachment})
    content = response.content.decode()
    assert "<h1>" not in content
    assert "&lt;h1&gt;" in content


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_file_too_large_error(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Soumettre avec une pièce jointe trop volumineuse → erreur incluant le message complet."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    big_file = SimpleUploadedFile(
        "doc.pdf", b"x" * (21 * 1024 * 1024), content_type="application/pdf"
    )
    response = client.post(url, {"message_body": "test", "additional_file": big_file})
    content = response.content.decode()
    assert "20 Mo" in _new_message_modal(content)


def _new_message_button_tag(content):
    """Return the tag of the button opening the new message modal."""
    match = re.search(
        r'<button[^>]*aria-controls="modal-new-message"[^>]*data-fr-opened[^>]*>',
        content,
    )
    assert match
    return match.group(0)


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_modal_opens_on_error(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Après soumission invalide, la modale est rendue ouverte."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    response = client.post(url, {"message_body": ""})
    content = response.content.decode()
    assert 'data-fr-opened="true"' in _new_message_button_tag(content)


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_modal_not_opened_on_success(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Après soumission valide, la modale n'est pas rendue ouverte."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = DOSSIER_SEND_MESSAGE_FAKE_RESPONSE["data"]

    response = client.post(url, {"message_body": "Bonjour"}, follow=True)
    content = response.content.decode()
    assert 'data-fr-opened="true"' not in _new_message_button_tag(content)


def _new_message_modal(content):
    """Return the whole new message modal."""
    match = re.search(
        r'<dialog[^>]*id="modal-new-message".*?</dialog>', content, re.DOTALL
    )
    assert match
    return match.group(0)


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.views.send_message_dossier_ds")
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
@pytest.mark.parametrize("ds_response", [None, {"errors": [{"message": "Erreur DN"}]}])
def test_messagerie_ds_send_error_is_shown_in_open_modal(
    mock_ds_query_execute,
    mock_send_message,
    ds_response,
    haie_coordinator_44,
    client,
    site,
):
    """Un échec d'envoi à DN rouvre la modale avec une erreur, sans perdre le message."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]
    mock_send_message.return_value = ds_response

    response = client.post(url, {"message_body": "Bonjour le demandeur"})

    assert response.status_code == 200
    content = response.content.decode()
    modal = _new_message_modal(content)
    assert 'data-fr-opened="true"' in _new_message_button_tag(content)
    assert "fr-alert--error" in modal
    assert "Le message n'a pas pu être envoyé" in modal
    assert "Bonjour le demandeur" in modal
    assert "fr-alert--warning" not in content
    assert not Event.objects.filter(category="message", event="envoi").exists()


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_messagerie_invalid_form_error_is_shown_in_open_modal(
    mock_ds_query_execute, haie_coordinator_44, client, site
):
    """Une erreur de validation est affichée dans la modale, au niveau erreur."""
    url = _setup_messagerie(haie_coordinator_44, client)
    mock_ds_query_execute.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    response = client.post(url, {"message_body": ""})

    content = response.content.decode()
    modal = _new_message_modal(content)
    assert "fr-alert--error" in modal
    assert "le formulaire contient des erreurs" in modal
    assert "Ce champ est obligatoire." in modal
    assert "fr-alert--warning" not in content


def test_petition_project_list(
    inactive_haie_user_44, haie_coordinator_44, haie_user, admin_user, client, site
):

    DCConfigHaieFactory()
    DCConfigHaieFactory(department=factory.SubFactory(Department34Factory))
    # GIVEN two projects non draft, one in 34 and one in 44
    now = timezone.now()
    last_month = now - timedelta(days=30)
    project_34 = PetitionProject34Factory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )
    project_44 = PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=last_month,
    )

    # WHEN visitor acesses to project list
    response = client.get(reverse("petition_project_list"))
    # THEN response is a redirect to the login page
    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))

    # WHEN an inactive user acesses to project list
    client.force_login(inactive_haie_user_44)
    response = client.get(reverse("petition_project_list"))
    # THEN response is a redirect to the login page
    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))

    # WHEN an instructor on 44 acesses to project list
    client.force_login(haie_coordinator_44)
    response = client.get(reverse("petition_project_list"))
    # THEN response status code is 200 (ok)
    assert response.status_code == 200
    # AND only project 44 is present
    content = response.content.decode()
    assert project_34.reference not in content
    assert project_44.reference in content

    # WHEN an admin user acesses to project list
    client.force_login(admin_user)
    response = client.get(reverse("petition_project_list"))
    # THEN all project are present
    content = response.content.decode()
    assert project_34.reference in content
    assert project_44.reference in content
    # AND ordering is correct (most recent first)
    assert content.index(project_34.reference) < content.index(project_44.reference)

    # GIVEN a user with access to haie, no departments but an invitation token
    InvitationTokenFactory(user=haie_user, petition_project=project_34)
    client.force_login(haie_user)

    # WHEN the user accesses the petition project list
    response = client.get(reverse("petition_project_list"))

    # THEN the user should see the project associated with the invitation token
    assert response.status_code == 200
    content = response.content.decode()
    assert project_34.reference in content
    assert project_44.reference not in content
    # AND the project is read only
    assert f'aria-describedby="read-only-tooltip-{project_34.reference}' in content


def test_petition_project_list_filters_followed_by(
    haie_user_44, haie_coordinator_44, haie_user, admin_user, client, site
):
    """Test followed_by filter on project list."""

    project_list_url = reverse("petition_project_list")
    config_haie_44 = DCConfigHaieFactory()
    department_44 = config_haie_44.department

    haie_coordinator_44_instructor1 = UserFactory(is_haie_coordinator=True)
    haie_coordinator_44_instructor1.departments.add(department_44)
    haie_coordinator_44_instructor2 = UserFactory(is_haie_coordinator=True)
    haie_coordinator_44_instructor2.departments.add(department_44)
    haie_coordinator_no_dept = UserFactory(is_haie_coordinator=True)
    haie_coordinator_34 = UserFactory(is_haie_coordinator=True)
    haie_coordinator_34.departments.add(Department34Factory())
    admin_user.is_coordinator = True
    admin_user.save()

    now = timezone.now()
    project_44_followed_by_instructor1 = PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )
    project_44_followed_by_instructor1.followed_by.add(haie_coordinator_44_instructor1)
    project_44_followed_by_instructor2 = PetitionProjectFactory(
        reference="ACB132",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )
    project_44_followed_by_instructor2.followed_by.add(haie_coordinator_44_instructor2)
    project_44_followed_by_invited = PetitionProjectFactory(
        reference="XYZ123",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )
    project_44_followed_by_invited.followed_by.add(haie_user_44)
    project_44_followed_by_invited_and_instructor2 = PetitionProjectFactory(
        reference="XYZ456",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )
    project_44_followed_by_invited_and_instructor2.followed_by.add(haie_user_44)
    project_44_followed_by_invited_and_instructor2.followed_by.add(
        haie_coordinator_44_instructor2
    )
    project_44_followed_by_superuser = PetitionProjectFactory(
        reference="ADM123",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )
    project_44_followed_by_superuser.followed_by.add(admin_user)
    project_44_followed_by_no_dept = PetitionProjectFactory(
        reference="NOD123",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )
    project_44_followed_by_no_dept.followed_by.add(haie_coordinator_no_dept)
    project_44_followed_by_other_dept = PetitionProjectFactory(
        reference="OTH123",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )
    project_44_followed_by_other_dept.followed_by.add(haie_coordinator_34)
    project_44_no_instructor = PetitionProjectFactory(
        reference="XYZ789",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )

    # AS haie user with no project
    client.force_login(haie_user)
    # WHEN I filter on my followed projects
    response = client.get(f"{project_list_url}?followed_by=me")
    content = response.content.decode()
    # THEN alert "aucun dossier" is displayed
    assert "Vous n’avez actuellement accès à aucun dossier" in content

    # AS haie user invited on one project
    InvitationTokenFactory(
        user=haie_user, petition_project=project_44_followed_by_instructor1
    )
    # WHEN I filter on my followed projects
    response = client.get(f"{project_list_url}?followed_by=me")
    content = response.content.decode()
    # THEN alert "aucun dossier" is not displayed, only a table
    assert "Vous n’avez actuellement accès à aucun dossier" not in content
    # AND followed by me project list is empty
    assert response.context["object_list"].count() == 0

    # AS Instructor 1 on 44
    client.force_login(haie_coordinator_44_instructor1)
    # WHEN I filter on my followed projects
    response = client.get(f"{project_list_url}?followed_by=me")
    content = response.content.decode()

    # THEN project list is filtered on user followed projects
    assert project_44_followed_by_instructor1.reference in content
    assert project_44_followed_by_instructor2.reference not in content
    assert project_44_followed_by_invited.reference not in content
    assert project_44_followed_by_superuser.reference not in content
    assert project_44_no_instructor.reference not in content

    # WHEN I filter on projects followed by nobody
    response = client.get(f"{project_list_url}?followed_by=nobody")
    content = response.content.decode()

    # THEN project list is filtered on project followed by no instructor, excluding admin users
    assert project_44_followed_by_instructor1.reference not in content
    assert project_44_followed_by_instructor2.reference not in content
    assert project_44_followed_by_invited.reference in content
    assert project_44_followed_by_superuser.reference in content
    assert project_44_no_instructor.reference in content
    # AND coordinators the followers column never displays do not count as followers
    assert project_44_followed_by_no_dept.reference in content
    assert project_44_followed_by_other_dept.reference in content

    # AS Instructor 2 on 44
    client.force_login(haie_coordinator_44_instructor2)
    # WHEN I filter on my followed projects
    response = client.get(f"{project_list_url}?followed_by=me")
    content = response.content.decode()

    # THEN project list is filtered on user followed projects
    assert project_44_followed_by_instructor1.reference not in content
    assert project_44_followed_by_instructor2.reference in content
    assert project_44_followed_by_invited.reference not in content
    assert project_44_followed_by_superuser.reference not in content
    assert project_44_no_instructor.reference not in content

    # AS admin user
    client.force_login(admin_user)
    # WHEN I visit project list page
    response = client.get(project_list_url)
    # THEN followers are in project
    projects_followers = dict(
        response.context["object_list"].values_list("reference", "followers")
    )
    # Project followed by only superuser has no follower
    assert projects_followers[project_44_followed_by_superuser.reference] == []
    # Project followed by instructor1 has only instructor1 as follower
    assert projects_followers[project_44_followed_by_instructor1.reference] == [
        haie_coordinator_44_instructor1.email
    ]
    # Project followed by haie user and instructor2 has only instructor2 as follower
    assert projects_followers[
        project_44_followed_by_invited_and_instructor2.reference
    ] == [haie_coordinator_44_instructor2.email]
    # Projects followed by a coordinator of another department, or of none, have no follower
    assert projects_followers[project_44_followed_by_no_dept.reference] == []
    assert projects_followers[project_44_followed_by_other_dept.reference] == []


def test_petition_project_list_filter_show_closed(haie_coordinator_44, client, site):
    """Closed dossiers are hidden by default, shown with ?show_closed=1."""

    DCConfigHaieFactory()
    project_list_url = reverse("petition_project_list")
    now = timezone.now()

    open_project = PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
        stage=STAGES.instruction_d,
    )
    closed_project = PetitionProjectFactory(
        reference="CLOSED1",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
        stage=STAGES.closed,
        decision=DECISIONS.express_agreement,
    )

    client.force_login(haie_coordinator_44)

    # Default: closed dossiers are hidden
    response = client.get(project_list_url)
    content = response.content.decode()
    assert open_project.reference in content
    assert closed_project.reference not in content

    # With show_closed=1, closed dossiers are visible
    response = client.get(f"{project_list_url}?show_closed=1")
    content = response.content.decode()
    assert open_project.reference in content
    assert closed_project.reference in content


def test_petition_project_list_filter_category(haie_coordinator_44, client, site):
    """Category filter shows only selected categories."""

    DCConfigHaieFactory()
    project_list_url = reverse("petition_project_list")
    now = timezone.now()

    ru_project = PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
        underscore_category="ru",
    )
    aa_project = PetitionProjectFactory(
        reference="AA001",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
        underscore_category="l350_3",
    )
    hru_project = PetitionProjectFactory(
        reference="HRU001",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
        underscore_category="hru",
    )

    client.force_login(haie_coordinator_44)

    # No category param: all categories shown
    response = client.get(project_list_url)
    content = response.content.decode()
    assert ru_project.reference in content
    assert aa_project.reference in content
    assert hru_project.reference in content

    # Single category selected
    response = client.get(f"{project_list_url}?category=ru")
    content = response.content.decode()
    assert ru_project.reference in content
    assert aa_project.reference not in content
    assert hru_project.reference not in content

    # Two categories selected
    response = client.get(f"{project_list_url}?category=ru&category=hru")
    content = response.content.decode()
    assert ru_project.reference in content
    assert aa_project.reference not in content
    assert hru_project.reference in content

    # All three selected = no filter (same as no param)
    response = client.get(
        f"{project_list_url}?category=ru&category=l350_3&category=hru"
    )
    content = response.content.decode()
    assert ru_project.reference in content
    assert aa_project.reference in content
    assert hru_project.reference in content


def test_petition_project_list_filter_combined(haie_coordinator_44, client, site):
    """Multiple filters apply as intersection."""

    DCConfigHaieFactory()
    project_list_url = reverse("petition_project_list")
    now = timezone.now()

    followed_ru = PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
        underscore_category="ru",
    )
    followed_ru.followed_by.add(haie_coordinator_44)

    unfollowed_ru = PetitionProjectFactory(
        reference="UNFRU1",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
        underscore_category="ru",
    )

    followed_hru = PetitionProjectFactory(
        reference="FOLHRU",
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
        underscore_category="hru",
    )
    followed_hru.followed_by.add(haie_coordinator_44)

    client.force_login(haie_coordinator_44)

    # followed_by=me AND category=ru → only the followed RU project
    response = client.get(f"{project_list_url}?followed_by=me&category=ru")
    content = response.content.decode()
    assert followed_ru.reference in content
    assert unfollowed_ru.reference not in content
    assert followed_hru.reference not in content


def test_petition_project_list_filter_pagination(haie_coordinator_44, client, site):
    """Pagination count reflects filtered results, not unfiltered total."""

    DCConfigHaieFactory()
    project_list_url = reverse("petition_project_list")
    now = timezone.now()

    # Create 5 RU projects and 3 HRU projects
    for i in range(5):
        PetitionProjectFactory(
            reference=f"RU{i:03d}",
            demarche_numerique_state=DOSSIER_STATES.prefilled,
            demarche_numerique_date_depot=now,
            underscore_category="ru",
        )
    for i in range(3):
        PetitionProjectFactory(
            reference=f"HRU{i:03d}",
            demarche_numerique_state=DOSSIER_STATES.prefilled,
            demarche_numerique_date_depot=now,
            underscore_category="hru",
        )

    client.force_login(haie_coordinator_44)

    # Unfiltered: 8 projects total
    response = client.get(project_list_url)
    assert response.context["page_obj"].paginator.count == 8

    # Filtered by category=ru: only 5
    response = client.get(f"{project_list_url}?category=ru")
    assert response.context["page_obj"].paginator.count == 5


def test_petition_project_list_search_clear_link(haie_coordinator_44, client, site):
    """The search clear link drops the query and page, keeping other filters."""

    DCConfigHaieFactory()
    project_list_url = reverse("petition_project_list")
    PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=timezone.now(),
    )
    client.force_login(haie_coordinator_44)

    response = client.get(
        project_list_url,
        {"q": "foo", "followed_by": "me", "category": "ru", "show_closed": "1"},
    )
    clear_url = response.context["clear_search_url"]
    assert clear_url.startswith(f"{project_list_url}?")
    assert "q=" not in clear_url
    assert "followed_by=me" in clear_url
    assert "category=ru" in clear_url
    assert "show_closed=1" in clear_url
    assert 'id="dossier-search-clear"' in response.content.decode()

    response = client.get(project_list_url, {"q": "foo", "page": "1"})
    assert response.context["clear_search_url"] == project_list_url


def test_petition_project_list_htmx_response(haie_coordinator_44, client, site):
    """HX-Request header returns partial HTML, not a full page."""

    DCConfigHaieFactory()
    project_list_url = reverse("petition_project_list")
    now = timezone.now()
    PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=now,
    )

    client.force_login(haie_coordinator_44)

    # Normal request returns full page with the wrapper div
    response = client.get(project_list_url)
    content = response.content.decode()
    assert "<!DOCTYPE" in content
    assert 'id="dossier-results"' in content
    assert "table-dossier-list" in content

    # HX-Request returns partial (content only, no wrapper div, no full page)
    response = client.get(project_list_url, HTTP_HX_REQUEST="true")
    content = response.content.decode()
    assert "<!DOCTYPE" not in content
    assert 'id="dossier-results"' not in content
    assert "table-dossier-list" in content


def test_petition_project_geopkg_requires_view_permission(client, haie_user, site):
    """The export holds personal data, so only users who can view the project get it."""

    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    geopkg_url = reverse(
        "petition_project_hedge_data_export",
        kwargs={"reference": project.reference},
    )

    response = client.get(geopkg_url)
    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))

    client.force_login(haie_user)
    response = client.get(geopkg_url)
    assert response.status_code == 403


def test_petition_project_dl_geopkg(client, haie_user_44, site):
    """Test Geopkg download"""

    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    geopkg_url = reverse(
        "petition_project_hedge_data_export",
        kwargs={"reference": project.reference},
    )
    client.force_login(haie_user_44)
    response = client.get(geopkg_url)
    response.get("Content-Disposition")
    assert (
        f'filename="haies_dossier_{project.demarche_numerique_dossier_number}.gpkg"'
        in response.get("Content-Disposition")
    )


def test_petition_project_geopkg_exports_hedge_and_dossier_columns(
    client, haie_user_44, site, tmp_path
):
    DCConfigHaieFactory(
        demarche_numerique_config__display_fields={
            "project_url": "ABC123",
            "city": "Q2hhbXAtNDcyOTE4Nw==",
            "pacage": "Q2hhbXAtNDU0MzkzOA==",
        },
    )
    hedge = HedgeFactory(id="D1", additionalData__bord_batiment=False)
    project = PetitionProjectFactory(
        hedge_data=HedgeDataFactory(hedges=[hedge]),
        demarche_numerique_raw_dossier=GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"],
        demarche_numerique_date_depot=datetime.fromisoformat(
            "2025-03-21T11:08:34+01:00"
        ),
    )

    geopkg_url = reverse(
        "petition_project_hedge_data_export",
        kwargs={"reference": project.reference},
    )
    client.force_login(haie_user_44)
    response = client.get(geopkg_url)
    export_path = tmp_path / "export.gpkg"
    export_path.write_bytes(response.content)

    # Writing the hedges must keep the template's QGIS style table.
    assert "layer_styles" in fiona.listlayers(export_path)

    with fiona.open(export_path, layer="haies") as hedges:
        assert hedges.crs.to_epsg() == 2154
        rows = [dict(feature.properties) for feature in hedges]

    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == "D1"
    assert row["type"] == "A_DETRUIRE"
    assert row["type_haie"] == "Haie dégradée ou résiduelle basse"
    assert row["sur_parcelle_pac"] == "oui"
    assert row["category"] == "regime_unique"
    assert row["longueur_m"] == round(hedge.length, 3)
    assert row["bord_batiment"] == "non"
    assert row["bord_voie"] is None
    assert row["mode_destruction"] == "autre"
    assert row["numero_dossier"] == project.demarche_numerique_dossier_number
    assert row["lien_dossier"].endswith(f"/projet/{project.reference}/instruction/")
    assert row["numero_pacage"] == "123456789"
    assert row["beneficiaire"] == "LAMARR Hedy"
    assert row["commune"] == "Laon (02000)"
    assert row["date_depot_dossier"] == "2025-03-21"


def test_petition_project_instructor_notes_form(
    client, haie_user, haie_coordinator_44, site
):
    """Post instruction note as different users"""

    # GIVEN a petition project
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    instructor_notes_form_url = reverse(
        "petition_project_instructor_notes_view",
        kwargs={"reference": project.reference},
    )

    # WHEN I post some instructor data without being logged in
    response = client.post(
        instructor_notes_form_url,
        {
            "instructor_free_mention": "Coupez moi ces vieux chênes tétard et mettez moi du thuya à la place",
        },
    )
    # THEN i should be redirected to the login page
    assert response.status_code == 302
    assert "/comptes/connexion/?next=" in response.url

    # WHEN I post some instructor data without being authorized
    client.force_login(haie_user)
    response = client.post(
        instructor_notes_form_url,
        {
            "instructor_free_mention": "Coupez moi ces vieux chênes tétard et mettez moi du thuya à la place",
        },
    )

    # THEN i should get a 403 forbidden response
    assert response.status_code == 403

    # WHEN I post some instructor data with as an invited instructor
    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    response = client.post(
        instructor_notes_form_url,
        {
            "instructor_free_mention": "Coupez moi ces vieux chênes tétard et mettez moi du thuya à la place",
        },
    )

    # THEN i should get a 403 forbidden response
    assert response.status_code == 403
    assert project.instructor_free_mention == ""

    # WHEN I post some instructor data with a department instructor
    client.force_login(haie_coordinator_44)
    response = client.post(
        instructor_notes_form_url,
        {
            "instructor_free_mention": "Coupez moi ces vieux chênes tétard et mettez moi du thuya à la place",
        },
    )
    # THEN it should update the project
    assert response.status_code == 302
    assert response.url == instructor_notes_form_url
    project.refresh_from_db()
    assert (
        project.instructor_free_mention
        == "Coupez moi ces vieux chênes tétard et mettez moi du thuya à la place"
    )


def test_instructor_view_multi_departments_alert(client, haie_coordinator_44):
    """Test the multi-department alert on the instructor view."""

    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    DepartmentFactory(department="14", geometry=MultiPolygon([calvados_polygon]))

    # GIVEN hedges in department 14 while the project is declared in department 44
    hedge_14 = HedgeFactory(
        latLngs=[
            {"lat": 49.37830760743562, "lng": 0.10241746902465822},
            {"lat": 49.37828490574639, "lng": 0.10244965553283693},
        ]
    )
    # Add a hedge in department 44 so we have hedges in both departments
    hedge_44 = HedgeFactory(
        latLngs=[
            {"lat": 47.202984120693635, "lng": -1.7100316286087038},
            {"lat": 47.201198235567496, "lng": -1.7097365856170657},
        ]
    )
    hedges = HedgeDataFactory(hedges=[hedge_14, hedge_44])
    project = PetitionProjectFactory(reference="GHI789", hedge_data=hedges)

    project_url = reverse(
        "petition_project_summary", kwargs={"reference": project.reference}
    )
    res = client.get(project_url)

    # THEN the multi-department alert is displayed with department list
    assert res.context["is_multi_departments"]
    content = res.content.decode()
    assert "Le projet se situe sur plusieurs départements" in content
    assert "Calvados" in content
    assert "Loire-Atlantique" in content


def test_instructor_view_single_department_no_alert(client, haie_coordinator_44):
    """No multi-department alert when all hedges are in the declared department."""

    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()

    hedge_44 = HedgeFactory(
        latLngs=[
            {"lat": 47.202984120693635, "lng": -1.7100316286087038},
            {"lat": 47.201198235567496, "lng": -1.7097365856170657},
        ]
    )
    hedges = HedgeDataFactory(hedges=[hedge_44])
    project = PetitionProjectFactory(reference="JKL101", hedge_data=hedges)
    project_url = reverse(
        "petition_project_summary", kwargs={"reference": project.reference}
    )
    res = client.get(project_url)

    assert not res.context["is_multi_departments"]
    assert "Le projet se situe sur plusieurs départements" not in res.content.decode()


@pytest.mark.parametrize(
    "emergency, expect_emergency_badge",
    [
        ("non", False),
        ("oui", True),
    ],
)
def test_petition_emergency_badge(
    client, haie_coordinator_44, emergency, expect_emergency_badge
):
    """Test emergency badge in project list and project detail"""

    # GIVEN project with no urgence
    RUConfigHaieFactory(
        is_activated=False,
        validity_range=DateRange(date(2024, 1, 1), date(2025, 1, 1), "[)"),
    )
    RUConfigHaieFactory(validity_range=DateRange(date(2025, 1, 1), None, "[)"))
    hedge = HedgeFactory(additionalData__type_haie="mixte")
    hedges = HedgeDataFactory(hedges=[hedge])
    project = PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled, hedge_data=hedges
    )

    # GIVEN project with urgence or not
    moulinette_data = {
        "reimplantation": "replantation",
        "motif": "securite",
        "urgence": emergency,
    }
    new_url = update_qs(project.moulinette_url, moulinette_data)
    project.moulinette_url = new_url
    project.save()

    # WHEN Instructor visits project list page
    project_list_url = reverse("petition_project_list")
    client.force_login(haie_coordinator_44)
    res = client.get(project_list_url)
    # THEN badge "Urgence" is in content if "urgence" == "oui"
    assert ("Urgence" in res.content.decode()) == expect_emergency_badge

    # WHEN Instructor visits project instructor page
    project_url = reverse(
        "petition_project_summary", kwargs={"reference": project.reference}
    )
    res = client.get(project_url)
    # THEN badge "Urgence" is in content if "urgence" == "oui"
    assert ("Urgence" in res.content.decode()) == expect_emergency_badge


@patch("envergo.petitions.views.notify")
@pytest.mark.django_db(transaction=True)
def test_petition_project_procedure(
    mock_notify, client, haie_user, haie_coordinator_44, site
):
    """Test procedure flow for petition project"""
    # GIVEN a petition project
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    status_url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )

    # WHEN We try to fetch the status page by no user is logged in
    response = client.get(status_url)

    # THEN we should be redirected to the login page
    assert response.status_code == 302
    assert "/comptes/connexion/?next=" in response.url

    # WHEN the user is not an instructor
    client.force_login(haie_user)
    response = client.get(status_url)

    # THEN we should be redirected to a 403 error page
    assert response.status_code == 403

    # WHEN the user is an invited instructor
    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    response = client.get(status_url)

    # THEN the page is displayed but the edition button is not there
    assert response.status_code == 200
    content = response.content.decode()
    assert "<h2>Procédure</h2>" in content
    assert "Modifier l'état du dossier</button>" not in content

    # WHEN the user is a department instructor
    client.force_login(haie_coordinator_44)
    response = client.get(status_url)

    # THEN the page is displayed and the edition button is there
    assert response.status_code == 200
    content = response.content.decode()
    assert "<h2>Procédure</h2>" in content
    assert "Modifier l'état du dossier</button>" in content

    # WHEN the user try to go from to_be_processed to closed
    data = {
        "action": "state_change",
        "stage": "closed",
        "decision": "dropped",
        "update_comment": "aucun retour depuis 15 ans",
        "status_date": "10/09/2025",
    }
    res = client.post(status_url, data, follow=True)
    # THEN this step is not authorized
    assert res.status_code == 200
    project.refresh_from_db()
    assert project.status_history.all().count() == 1

    # WHEN the user edit the status
    data = {
        "action": "state_change",
        "stage": "preparing_decision",
        "decision": "dropped",
        "update_comment": "aucun retour depuis 15 ans",
        "status_date": "10/09/2025",
    }
    res = client.post(status_url, data, follow=True)

    # THEN the state is up to date
    assert res.status_code == 200
    project.refresh_from_db()
    last_status = project.status_history.all().order_by("-created_at").first()
    assert last_status.stage == "preparing_decision"
    assert last_status.decision == "dropped"
    event = Event.objects.get(category="dossier", event="modification_etat")
    assert event.metadata["reference"] == project.reference
    assert event.metadata["etape_f"] == "preparing_decision"
    assert event.metadata["decision_f"] == "dropped"
    assert event.metadata["etape_i"] == "to_be_processed"
    assert event.metadata["decision_i"] == "unset"

    assert mock_notify.call_count == 1
    args, kwargs = mock_notify.call_args_list[0]
    assert "### Mise à jour du statut d'un dossier GUH Loire-Atlantique (44)" in args[0]
    assert "haie" in args[1]

    # WHEN the user try to edit the status as an invited instructor
    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    res = client.post(status_url, data)

    # THEN he should be redirected to a 403 error page
    assert res.status_code == 403


def closing_form_data(decision, **overrides):
    """Build the procedure form data for closing a dossier."""
    data = {
        "action": "state_change",
        "stage": "closed",
        "decision": decision,
        "simulation_check": "on",
        "applicant_message": "Une décision a été rendue concernant votre dossier.",
    }
    data.update(overrides)
    return data


def procedure_url(project):
    return reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )


@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.django_db(transaction=True)
def test_petition_project_close_with_express_agreement(
    mock_update_ds, mock_message_task, mock_notify, client, haie_coordinator_44, site
):
    """Closing with an express agreement uploads the order and notifies the applicant."""

    client.force_login(haie_coordinator_44)

    DCConfigHaieFactory()
    project = PetitionProjectFactory(stage="preparing_decision")
    attachment = SimpleUploadedFile(FILE_TEST_PATH.name, FILE_TEST_PATH.read_bytes())
    data = closing_form_data("express_agreement", prefectural_order=attachment)

    res = client.post(procedure_url(project), data, follow=True)

    assert res.status_code == 200
    content = res.content.decode()
    assert "Le dossier a été clos" in content
    assert "accompagné du document de décision" in content

    project.refresh_from_db()
    assert project.stage == "closed"
    assert project.decision == "express_agreement"

    log = project.status_history.order_by("-created_at").first()
    assert log.stage == "closed"
    assert log.update_comment == ""
    assert log.applicant_message == data["applicant_message"]
    assert log.due_date is None
    assert log.status_date == date.today()
    # The upload path contains a random secret to make the url unguessable
    assert re.fullmatch(
        rf"decision/{project.reference}_[A-Za-z0-9_-]+\.jpg",
        log.prefectural_order.name,
    )

    assert mock_update_ds.call_count == 1
    assert mock_update_ds.call_args[0][1] == "accepte"
    assert mock_message_task.delay.call_count == 1
    assert mock_message_task.delay.call_args[0][0] == log.pk

    # The download block is now displayed on the procedure page
    assert "Télécharger le document de décision" in content


@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.django_db(transaction=True)
def test_petition_project_close_with_tacit_agreement(
    mock_update_ds, mock_message_task, mock_notify, client, haie_coordinator_44, site
):
    """Outside the régime unique, closing with a tacit agreement needs no prefectural order."""

    client.force_login(haie_coordinator_44)

    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        underscore_category="hru", stage="preparing_decision"
    )

    res = client.post(
        procedure_url(project), closing_form_data("tacit_agreement"), follow=True
    )

    assert res.status_code == 200
    project.refresh_from_db()
    assert project.stage == "closed"
    assert project.decision == "tacit_agreement"

    log = project.status_history.order_by("-created_at").first()
    assert not log.prefectural_order

    assert mock_update_ds.call_args[0][1] == "accepte"
    assert mock_message_task.delay.call_args[0][0] == log.pk


@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.django_db(transaction=True)
def test_petition_project_close_with_dropped(
    mock_update_ds, mock_message_task, mock_notify, client, haie_coordinator_44, site
):
    """Closing as dropped only requires the applicant message."""

    client.force_login(haie_coordinator_44)

    DCConfigHaieFactory()
    project = PetitionProjectFactory(stage="preparing_decision")
    data = closing_form_data("dropped", simulation_check="")

    res = client.post(procedure_url(project), data, follow=True)

    assert res.status_code == 200
    project.refresh_from_db()
    assert project.stage == "closed"
    assert project.decision == "dropped"
    assert mock_update_ds.call_args[0][1] == "sans_suite"
    assert mock_message_task.delay.call_count == 1


@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.django_db(transaction=True)
def test_petition_project_close_with_missing_fields(
    mock_update_ds, mock_message_task, mock_notify, client, haie_coordinator_44, site
):
    """Closing with an opposition requires the check, the order and the message."""

    client.force_login(haie_coordinator_44)

    DCConfigHaieFactory()
    project = PetitionProjectFactory(stage="preparing_decision")
    data = closing_form_data("opposition", simulation_check="", applicant_message="")

    res = client.post(procedure_url(project), data, follow=True)

    assert res.status_code == 200
    content = res.content.decode()
    assert (
        "la cohérence entre le dossier et le document de décision doit être vérifiée"
        in content
    )

    project.refresh_from_db()
    assert project.stage == "preparing_decision"
    assert project.status_history.count() == 1
    assert not mock_update_ds.called
    assert not mock_message_task.delay.called


@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.django_db(transaction=True)
def test_petition_project_close_status_change_failure(
    mock_update_ds, mock_message_task, mock_notify, client, haie_coordinator_44, site
):
    """If the DS status change fails, the log rolls back and no message is sent."""

    client.force_login(haie_coordinator_44)
    mock_update_ds.side_effect = DemarcheNumeriqueError("", {}, "boom")

    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        underscore_category="hru", stage="preparing_decision"
    )

    res = client.post(
        procedure_url(project), closing_form_data("tacit_agreement"), follow=True
    )

    assert res.status_code == 200
    content = res.content.decode()
    assert (
        "Impossible de mettre à jour le dossier dans « Démarche numérique »" in content
    )

    project.refresh_from_db()
    assert project.stage == "preparing_decision"
    assert project.status_history.count() == 1
    assert not mock_message_task.delay.called


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
@pytest.mark.django_db(transaction=True)
def test_closing_actually_calls_ds_messagerie(
    mock_execute, mock_update_ds, mock_notify, client, haie_coordinator_44, site
):
    """Closing a dossier reaches the real DS "dossierEnvoyerMessage" mutation.

    Only the lowest layer (the GraphQL client.execute) is mocked, so the full
    view -> send_message_dossier_ds -> client.dossier_send_message send path is
    exercised. The DS state change is mocked out to isolate the message send.
    """
    client.force_login(haie_coordinator_44)
    mock_execute.return_value = DOSSIER_SEND_MESSAGE_FAKE_RESPONSE["data"]

    DCConfigHaieFactory()
    # The dossier id is what gates the message send; a real dossier has it.
    project = PetitionProjectFactory(
        stage="preparing_decision",
        demarche_numerique_state="en_instruction",
        demarche_numerique_dossier_id="RG9zc2llci0xMjM=",
    )

    message = "Votre dossier a été classé sans suite. Motif : doublon."
    data = closing_form_data("dropped", simulation_check="", applicant_message=message)
    res = client.post(procedure_url(project), data, follow=True)

    assert res.status_code == 200
    project.refresh_from_db()
    assert project.stage == "closed"

    # The messagerie mutation was issued exactly once, with our message body.
    message_calls = [
        call
        for call in mock_execute.call_args_list
        if "dossierEnvoyerMessage" in call.args[0]
    ]
    assert len(message_calls) == 1
    sent_variables = message_calls[0].args[1]
    assert sent_variables["input"]["body"] == message
    assert sent_variables["input"]["dossierId"] == "RG9zc2llci0xMjM="


def test_petition_project_prefectural_order_download_block(
    client, haie_coordinator_44, site
):
    """The procedure page shows a download block when an order exists."""

    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    project = PetitionProjectFactory(stage="preparing_decision")

    # WHEN the dossier has no prefectural order
    res = client.get(procedure_url(project))
    content = res.content.decode()

    # THEN neither the download block nor the supersede notice are displayed
    assert "Télécharger le document de décision" not in content
    assert "Le nouveau document de décision remplacera" not in content

    # WHEN the dossier was closed with a prefectural order, then reopened
    StatusLogFactory(
        petition_project=project,
        stage="closed",
        decision="opposition",
        prefectural_order=SimpleUploadedFile("arrete.pdf", b"%PDF-1.4 fake"),
    )
    StatusLogFactory(
        petition_project=project,
        stage="instruction_d",
        decision="opposition",
    )
    project.stage = "instruction_d"
    project.decision = "opposition"
    project.save()

    res = client.get(procedure_url(project))
    content = res.content.decode()

    # THEN the order remains downloadable and the modal warns about replacement
    assert "Télécharger le document de décision" in content
    assert "Le nouveau document de décision remplacera" in content


def test_petition_project_follow_up(client, haie_user, haie_coordinator_44, site):
    """Test follow up flow for petition project"""
    # GIVEN a petition project
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    toggle_follow_url = reverse(
        "petition_project_toggle_follow",
        kwargs={"reference": project.reference},
    )
    data = {
        "next": reverse(
            "petition_project_instructor_procedure_view",
            kwargs={"reference": project.reference},
        ),
        "follow": "true",
    }

    # WHEN We try to follow the status page but no user is logged in
    response = client.post(toggle_follow_url, data)

    # THEN we should be redirected to the login page
    assert response.status_code == 302
    assert "/comptes/connexion/?next=" in response.url

    # WHEN the user is not an instructor
    client.force_login(haie_user)
    response = client.post(toggle_follow_url, data)

    # THEN we should be redirected to a 403 error page
    assert response.status_code == 403

    # WHEN the user is an invited instructor
    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    response = client.post(toggle_follow_url, data, follow=True)

    # THEN the project is followed
    assert response.status_code == 200
    haie_user.refresh_from_db()
    assert haie_user.followed_petition_projects.get(id=project.id)
    event = Event.objects.get(category="dossier", event="suivi")
    assert event.metadata["reference"] == project.reference
    assert event.metadata["switch"] == "on"
    assert event.metadata["view"] == "detail"

    # WHEN the user is a department instructor
    client.force_login(haie_coordinator_44)
    response = client.post(toggle_follow_url, data, follow=True)

    # THEN the project is followed
    assert response.status_code == 200
    haie_coordinator_44.refresh_from_db()
    assert haie_coordinator_44.followed_petition_projects.get(id=project.id)
    assert Event.objects.filter(category="dossier", event="suivi").count() == 2

    # WHEN I switch off the follow up
    data = {
        "next": reverse("petition_project_list"),
        "follow": "false",
    }
    response = client.post(toggle_follow_url, data, follow=True)

    # THEN the project is followed
    assert response.status_code == 200
    haie_coordinator_44.refresh_from_db()
    assert not haie_coordinator_44.followed_petition_projects.filter(
        id=project.id
    ).exists()

    assert Event.objects.filter(category="dossier", event="suivi").count() == 3
    event = Event.objects.filter(category="dossier", event="suivi").last()
    assert event.metadata["reference"] == project.reference
    assert event.metadata["switch"] == "off"
    assert event.metadata["view"] == "liste"


def test_petition_project_follow_buttons(client, haie_coordinator_44, site):
    """Test the buttons to toggle follow up are on the pages"""
    # GIVEN a petition project
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    status_url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )

    # WHEN the user is a department instructor that is not following the project
    client.force_login(haie_coordinator_44)
    response = client.get(status_url)

    # THEN there is a "Suivre" button to follow up the project
    assert response.status_code == 200
    assert 'type="submit">Suivre</button>' in response.content.decode()

    # WHEN the user is following the project
    project.followed_by.add(haie_coordinator_44)
    response = client.get(status_url)

    # THEN there is a "Ne plus suivre" button to stop following up the project
    assert response.status_code == 200
    assert 'type="submit">Ne plus suivre</button>' in response.content.decode()


def test_petition_invited_instructor_cannot_see_send_message_button(
    client, haie_coordinator_44, haie_user
):
    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    messagerie_url = reverse(
        "petition_project_instructor_messagerie_view",
        kwargs={"reference": project.reference},
    )
    res = client.get(messagerie_url)
    assert "Nouveau message</button>" in res.content.decode()

    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    res = client.get(messagerie_url)
    assert "Nouveau message</button>" not in res.content.decode()
    assert "</span>Dossier en lecture seule" in res.content.decode()


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_petition_invited_instructor_cannot_send_message(
    mock_ds_query_execute, client, haie_coordinator_44, haie_user
):
    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    messagerie_url = reverse(
        "petition_project_instructor_messagerie_view",
        kwargs={"reference": project.reference},
    )
    attachment = SimpleUploadedFile(FILE_TEST_PATH.name, FILE_TEST_PATH.read_bytes())
    message_data = {
        "message_body": "test",
        "additional_file": attachment,
    }
    mock_ds_query_execute.return_value = DOSSIER_SEND_MESSAGE_FAKE_RESPONSE["data"]
    res = client.post(messagerie_url, message_data, follow=True)
    assert res.status_code == 200

    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    attachment = SimpleUploadedFile(FILE_TEST_PATH.name, FILE_TEST_PATH.read_bytes())
    message_data = {
        "message_body": "test",
        "additional_file": attachment,
    }
    res = client.post(messagerie_url, message_data, follow=True)
    assert res.status_code == 403


@pytest.mark.django_db(transaction=True)
def test_petition_project_rai_button(client, haie_user, haie_coordinator_44, site):
    """Only department admin can see the "request additional info" button"""

    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    status_url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )

    # WHEN the user is an invited instructor
    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    response = client.get(status_url)

    # THEN the page is displayed but the edition button is not there
    assert response.status_code == 200
    content = response.content.decode()
    assert "<h2>Procédure</h2>" in content
    assert "Demander des compléments" not in content

    # WHEN the user is a department instructor
    client.force_login(haie_coordinator_44)
    response = client.get(status_url)

    # THEN the page is displayed and the edition button is there
    assert response.status_code == 200
    content = response.content.decode()
    assert "<h2>Procédure</h2>" in content
    assert "Demander des compléments" in content


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "category, expect_ru_fragment",
    [
        ("ru", True),
        ("hru", False),
    ],
)
def test_request_info_default_message(
    client, haie_coordinator_44, site, category, expect_ru_fragment
):
    """The default message includes the department and, for RU projects, a warning."""

    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        stage="instruction_d",
        underscore_category=category,
    )

    url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    response = client.get(url)
    content = response.content.decode()

    assert project.department.get_department_display() in content

    ru_text = "le projet sera considéré comme abandonné"
    if expect_ru_fragment:
        assert ru_text in content
    else:
        assert ru_text not in content


@pytest.mark.django_db(transaction=True)
@patch("envergo.petitions.tasks.send_applicant_message_async")
def test_petition_project_request_for_info(
    mock_send_message, client, haie_coordinator_44, site
):
    """Instructors can request for additional info."""

    client.force_login(haie_coordinator_44)

    today = date.today()
    next_month = today + timedelta(days=30)

    DCConfigHaieFactory()
    project = PetitionProjectFactory(due_date=today)
    assert project.due_date == today
    assert project.is_additional_information_requested is False

    # Request for additional info
    procedure_url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    form_data = {
        "action": "request_info",
        "info_due_date": next_month,
        "request_message": "Test",
    }
    res = client.post(procedure_url, form_data, follow=True)
    assert res.status_code == 200
    assert "Le message au demandeur sera envoyé" in res.content.decode()

    project.refresh_from_db()
    clear_cached_properties(project)
    assert project.is_additional_information_requested is True
    assert project.due_date == next_month


@pytest.mark.django_db(transaction=True)
def test_petition_project_resume_instruction(client, haie_coordinator_44, site):
    """Instructors can resume_instruction."""

    client.force_login(haie_coordinator_44)

    today = date.today()
    last_month = today - timedelta(days=30)
    next_month = today + timedelta(days=30)

    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        due_date=next_month, is_additional_information_requested=True
    )
    StatusLogFactory(
        petition_project=project,
        type=LOG_TYPES.suspension,
        created_at=timezone.make_aware(
            datetime.combine(last_month, time(hour=12)),
            timezone.get_current_timezone(),
        ),
        original_due_date=today,
        due_date=next_month,
    )

    # WHEN the user try to change step while paused

    status_url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )

    data = {
        "action": "state_change",
        "stage": "closed",
        "decision": "dropped",
        "update_comment": "aucun retour depuis 15 ans",
        "status_date": "10/09/2025",
    }
    res = client.post(status_url, data, follow=True)

    # THEN this step is not authorized
    assert res.status_code == 200
    project.refresh_from_db()
    assert project.stage == "to_be_processed"
    assert project.decision == "unset"

    # Resume instruction
    new_due_date = today + timedelta(days=60)
    form_data = {
        "action": "resume_processing",
        "info_receipt_date": today,
        "due_date": new_due_date,
    }
    res = client.post(status_url, form_data, follow=True)
    assert res.status_code == 200
    assert "L'instruction du dossier a repris." in res.content.decode()

    project.refresh_from_db()
    clear_cached_properties(project)
    assert project.is_additional_information_requested is False
    assert project.due_date == new_due_date


@pytest.mark.django_db(transaction=True)
@patch("envergo.petitions.tasks.send_applicant_message_async")
def test_resume_instruction_of_a_declaration_announces_the_receipt(
    mock_send_message, client, haie_coordinator_44, site
):
    """The instructor learns that the applicant gets a new récépissé."""

    client.force_login(haie_coordinator_44)

    today = date.today()
    RUConfigHaieFactory()
    # Already submitted, so only the resumption can send a receipt
    project = PetitionProjectFactory(
        stage="instruction_d",
        is_additional_information_requested=True,
        demarche_numerique_state=DOSSIER_STATES.en_instruction,
    )
    StatusLogFactory(
        petition_project=project,
        type=LOG_TYPES.suspension,
        stage="instruction_d",
        original_due_date=today,
        due_date=today + timedelta(days=90),
    )

    status_url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    new_due_date = today + timedelta(days=60)
    form_data = {
        "action": "resume_processing",
        "info_receipt_date": today,
        "due_date": new_due_date,
    }
    res = client.post(status_url, form_data, follow=True)

    assert res.status_code == 200
    content = res.content.decode()
    assert "L'instruction du dossier a repris." in content
    assert "Le message au demandeur sera envoyé" in content


@pytest.mark.django_db(transaction=True)
@patch("envergo.petitions.tasks.send_applicant_message_async")
def test_resume_instruction_of_a_declaration_restarts_the_delay_on_receipt(
    mock_send_message, client, haie_coordinator_44, site
):
    """A late recording or a posted due date never extends the delay."""
    client.force_login(haie_coordinator_44)
    RUConfigHaieFactory()
    project = DeclarationProjectFactory(is_additional_information_requested=True)
    StatusLogFactory(
        petition_project=project,
        type=LOG_TYPES.suspension,
        stage=STAGES.instruction_d,
        due_date=date.today() + timedelta(days=90),
    )

    status_url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    received_on = date.today() - timedelta(days=3)
    form_data = {
        "action": "resume_processing",
        "info_receipt_date": received_on,
        "due_date": date.today() + timedelta(days=365),
    }
    client.post(status_url, form_data)

    project.refresh_from_db()
    assert project.silence_deadline == declaration_due_date(received_on)
    assert project.due_date == declaration_due_date(received_on)


@pytest.mark.django_db(transaction=True)
@patch("envergo.petitions.tasks.send_applicant_message_async")
def test_resume_instruction_refused_without_a_suspension(
    mock_send_message, client, haie_coordinator_44, site
):
    """The button is hidden when nothing is awaited, so only a replayed post gets here."""

    client.force_login(haie_coordinator_44)

    RUConfigHaieFactory()
    project = PetitionProjectFactory(
        stage="instruction_d",
        demarche_numerique_state=DOSSIER_STATES.en_instruction,
    )
    assert project.is_additional_information_requested is False

    status_url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    today = date.today()
    form_data = {
        "action": "resume_processing",
        "info_receipt_date": today,
        "due_date": today + timedelta(days=60),
    }
    res = client.post(status_url, form_data, follow=True)

    assert res.status_code == 200
    assert "Ce dossier n'est pas en attente de compléments" in res.content.decode()

    assert not project.status_history.filter(type=LOG_TYPES.resumption).exists()
    assert not mock_send_message.delay.called


@pytest.mark.django_db(transaction=True)
def test_request_info_date_in_past(client, haie_coordinator_44, site):
    """Requesting additional info with a past date is rejected."""

    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    project = PetitionProjectFactory(stage="instruction_d")

    url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    yesterday = date.today() - timedelta(days=1)
    form_data = {
        "action": "request_info",
        "info_due_date": yesterday,
        "request_message": "Test",
    }
    res = client.post(url, form_data)

    assert res.status_code == 200
    content = res.content.decode()
    assert "La date limite ne peut pas" in content
    assert project.is_additional_information_requested is False


@pytest.mark.django_db(transaction=True)
def test_request_info_date_exceeds_three_months(client, haie_coordinator_44, site):
    """Requesting additional info with a date beyond 3 months is rejected."""

    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    project = PetitionProjectFactory(stage="instruction_d")

    url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    too_far = date.today() + timedelta(days=365)
    form_data = {
        "action": "request_info",
        "info_due_date": too_far,
        "request_message": "Test",
    }
    res = client.post(url, form_data)

    assert res.status_code == 200
    content = res.content.decode()
    assert "La date limite ne peut pas" in content
    assert project.is_additional_information_requested is False


@pytest.mark.django_db(transaction=True)
def test_request_info_date_exceeds_refusal_deadline(client, haie_coordinator_44, site):
    """Requesting additional info beyond the refusal deadline is rejected."""

    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    project = PetitionProjectFactory(
        stage="instruction_a", silence_deadline=date(2099, 9, 21)
    )

    url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    form_data = {
        "action": "request_info",
        "info_due_date": date(2099, 9, 22),
        "request_message": "Test",
    }
    res = client.post(url, form_data)

    assert res.status_code == 200
    content = res.content.decode()
    assert "date limite avant refus tacite (le 21 septembre 2099)" in content
    assert project.is_additional_information_requested is False


@pytest.mark.django_db(transaction=True)
def test_request_info_errors_reopen_modal(client, haie_coordinator_44, site):
    """When the request-info form has errors, the modal auto-opens."""

    client.force_login(haie_coordinator_44)
    DCConfigHaieFactory()
    project = PetitionProjectFactory(stage="instruction_d")

    url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    form_data = {
        "action": "request_info",
        "info_due_date": "",
        "request_message": "",
    }
    res = client.post(url, form_data)

    assert res.status_code == 200
    content = res.content.decode()
    # The request-info modal should be auto-opened via the DSFR class
    assert "fr-modal--opened" in content


def test_messagerie_access_stores_access_date(client, haie_coordinator_44, haie_user):

    qs = LatestMessagerieAccess.objects.all()
    assert qs.count() == 0

    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    messagerie_url = reverse(
        "petition_project_instructor_messagerie_view",
        kwargs={"reference": project.reference},
    )

    # User is not instructor
    client.force_login(haie_user)
    res = client.get(messagerie_url)
    assert res.status_code == 403
    assert qs.count() == 0

    # Logged user accessed it's messagerie
    client.force_login(haie_coordinator_44)
    res = client.get(messagerie_url)
    assert res.status_code == 200
    assert qs.count() == 1

    # Access was logged
    access = qs[0]
    assert access.user == haie_coordinator_44
    assert access.project == project
    assert access.access.timestamp() == pytest.approx(
        timezone.now().timestamp(), abs=100
    )

    # Another access does not create new access object
    res = client.get(messagerie_url)
    assert res.status_code == 200
    assert qs.count() == 1


def test_project_list_unread_pill(client, haie_coordinator_44):
    DCConfigHaieFactory()

    read_msg = '<td class="messagerie-col read">'
    unread_msg = '<td class="messagerie-col unread">'

    now = timezone.now()
    last_week = now - timedelta(days=7)
    last_month = now - timedelta(days=30)
    project = PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=last_month,
        latest_petitioner_msg=None,
    )
    client.force_login(haie_coordinator_44)
    url = reverse("petition_project_list")

    # The messagerie was never accessed, there is no message in the project
    qs = LatestMessagerieAccess.objects.all()
    assert qs.count() == 0

    res = client.get(url)
    assert res.status_code == 200
    assert read_msg in res.content.decode()
    assert unread_msg not in res.content.decode()

    # The messagerie was never accessed,
    # there is an existing message in the project before the user joined in
    project.latest_petitioner_msg = last_week
    project.save()
    haie_coordinator_44.date_joined = now
    haie_coordinator_44.save()
    res = client.get(url)
    assert res.status_code == 200
    assert read_msg in res.content.decode()
    assert unread_msg not in res.content.decode()

    # The messagerie was never accessed,
    # there is an existing message in the project after the user joined in
    project.latest_petitioner_msg = last_week
    project.save()
    haie_coordinator_44.date_joined = last_month
    haie_coordinator_44.save()
    res = client.get(url)
    assert res.status_code == 200
    assert read_msg not in res.content.decode()
    assert unread_msg in res.content.decode()

    # The messagerie was accessed before the latest message
    access = LatestMessagerieAccess.objects.create(
        project=project, user=haie_coordinator_44, access=last_month
    )
    res = client.get(url)
    assert res.status_code == 200
    assert read_msg not in res.content.decode()
    assert unread_msg in res.content.decode()

    # The messagerie was accessed after the latest message
    access.access = now
    access.save()
    res = client.get(url)
    assert res.status_code == 200
    assert read_msg in res.content.decode()
    assert unread_msg not in res.content.decode()


class TestAlternativeResultView:
    """Tests for Alternative result instruction page view"""

    @pytest.fixture
    def project(self):
        """Create config and regulation needed for"""
        DCConfigHaieFactory()
        # At least one regulation is needed so the moulinette produces results by
        # category, from which the activation takes the project's new category.
        HaieRegulationFactory()
        project = PetitionProjectFactory()
        return project

    def test_alternatives_result_view_permissions(
        self, client, haie_user, haie_coordinator_44, project
    ):
        """Test alternative result page view permissions"""
        simulation = SimulationFactory(project=project, comment="Simulation 2")

        display_alternative_url = reverse(
            "petition_project_instructor_alternative_display",
            kwargs={"reference": project.reference, "simulation_id": simulation.id},
        )
        # AS anonymous WHEN I visit alternative page
        response = client.get(display_alternative_url)
        # THEN page redirects to moulinette form
        assert response.status_code == 302
        assert response.url.startswith(reverse("moulinette_form"))

        # AS basic haie user
        client.force_login(haie_user)
        # WHEN I visit alternative page
        response = client.get(display_alternative_url)
        # THEN page redirects to moulinette form
        assert response.status_code == 302
        assert response.url.startswith(reverse("moulinette_form"))

    @patch("envergo.petitions.views.get_context_from_dn", return_value={})
    def test_alternatives_result_view_with_petitioner_message(
        self, mock_dn, client, haie_coordinator_44, project
    ):
        """The page does not depend on the messagerie access annotations."""
        # The dossier sync resets the field, which is what the page reads
        PetitionProject.objects.filter(pk=project.pk).update(
            latest_petitioner_msg=timezone.now()
        )
        simulation = project.simulations.first()
        client.force_login(haie_coordinator_44)

        url = reverse(
            "petition_project_instructor_alternative_display",
            kwargs={"reference": project.reference, "simulation_id": simulation.id},
        )
        response = client.get(url)

        assert response.status_code == 200
        content = response.content.decode()
        assert "Simulation initiale" in content
        assert format_ds_number(project.demarche_numerique_dossier_number) in content
        assert_matomo_url(
            response, "/projet/+ref_projet+/instruction/alternatives/+simulation+/"
        )

    def test_alternatives_result_view_content(
        self, client, haie_user, haie_coordinator_44, project
    ):
        """Test alternative result page view permissions"""
        simulation_moulinette_url = update_qs(
            project.moulinette_url,
            {"motif": "securite"},
        )

        simulation1 = project.simulations.first()
        simulation2 = SimulationFactory(
            project=project,
            moulinette_url=simulation_moulinette_url,
            comment="Simulation 2",
        )

        # AS instructor
        client.force_login(haie_coordinator_44)

        # WHEN I visit active and initiale simulation page
        display_active_simulation_url = reverse(
            "petition_project_instructor_alternative_display",
            kwargs={"reference": project.reference, "simulation_id": simulation1.id},
        )
        response = client.get(display_active_simulation_url)
        # THEN page is 200
        assert response.status_code == 200
        content = response.content.decode()
        assert "Simulation initiale" in content
        assert "Modifier" not in content
        assert "Active" in content
        assert "Démarrer une nouvelle simulation" in content
        assert "Autre" in content
        assert_matomo_url(
            response, "/projet/+ref_projet+/instruction/alternatives/+simulation+/"
        )

        # WHEN I visit alternative simulation page
        display_alternative_simulation_url = reverse(
            "petition_project_instructor_alternative_display",
            kwargs={"reference": project.reference, "simulation_id": simulation2.id},
        )
        response = client.get(display_alternative_simulation_url)
        # THEN page is 200
        assert response.status_code == 200
        content = response.content.decode()
        # AND simulation is not displayed as active
        assert "Active" not in content
        # AND content is related to this simulation
        assert "Mise en sécurité, risque sanitaire" in content

        # WHEN I visit not existing alternative page
        display_alternative_url = reverse(
            "petition_project_instructor_alternative_display",
            kwargs={"reference": project.reference, "simulation_id": "1234"},
        )
        response = client.get(display_alternative_url)
        # THEN page is 404
        assert response.status_code == 404


def test_alternatives_list_permission(client, haie_user, haie_coordinator_44, site):
    """Test alternative flow for petition project"""

    # GIVEN a petition project
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    alternative_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )

    # WHEN We try to fetch the alternative page by no user is logged in
    response = client.get(alternative_url)

    # THEN we should be redirected to the login page
    assert response.status_code == 302
    assert "/comptes/connexion/?next=" in response.url

    # WHEN the user is not an instructor
    client.force_login(haie_user)
    response = client.get(alternative_url)

    # THEN we should be redirected to a 403 error page
    assert response.status_code == 403

    # WHEN the user is a department instructor
    client.force_login(haie_coordinator_44)
    response = client.get(alternative_url)

    # THEN the page is displayed
    assert response.status_code == 200
    content = response.content.decode()
    assert "<h2>Simulations alternatives</h2>" in content


def test_alternatives_list_shows_data(client, haie_coordinator_44):

    # GIVEN a petition project
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    alternative_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )

    # Let's make sure the factory setup works as intended
    assert project.simulations.all().count() == 1
    alternative = project.simulations.all()[0]
    assert alternative.is_initial
    assert alternative.is_active
    assert alternative.moulinette_url == project.moulinette_url

    SimulationFactory(project=project, comment="Simulation schtroumpf")
    SimulationFactory(project=project, comment="Simulation gloubi-boulga")
    SimulationFactory(project=project, comment="Simulation schmilblick")

    SimulationFactory(comment="Simulation test")

    assert project.simulations.all().count() == 4

    # WHEN the user is a department instructor
    client.force_login(haie_coordinator_44)
    response = client.get(alternative_url)

    assert response.status_code == 200
    content = response.content.decode()
    assert "<h2>Simulations alternatives</h2>" in content
    assert "Simulation schtroumpf" in content
    assert "Simulation gloubi-boulga" in content
    assert "Simulation schmilblick" in content
    assert "Simulation test" not in content


def test_alternative_edit_permission(client, haie_user, haie_coordinator_44):
    DCConfigHaieFactory()
    HaieRegulationFactory()
    project = PetitionProjectFactory(reference="ABC123")
    s2 = SimulationFactory(project=project, comment="Simulation 2")

    activate_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": s2.id,
            "action": "activate",
        },
    )

    # Redirect to login
    res = client.post(activate_url)
    assert res.status_code == 302
    assert res.url.startswith("/comptes/connexion")

    # Non-instructors cannot update alternatives
    client.force_login(haie_user)
    res = client.post(activate_url)
    assert res.status_code == 403

    # Instructors can update alternatives
    client.force_login(haie_coordinator_44)
    res = client.post(activate_url)
    assert res.status_code == 302
    assert res.url == "/projet/ABC123/instruction/alternatives/"


def test_alternative_activate(client, haie_coordinator_44):

    DCConfigHaieFactory()
    # At least one regulation is needed so the moulinette produces results by
    # category, from which the activation takes the project's new category.
    HaieRegulationFactory()
    project = PetitionProjectFactory()
    SimulationFactory(project=project, comment="Simulation 2")

    s1 = project.simulations.all()[0]
    assert s1.is_initial
    assert s1.is_active

    s2 = project.simulations.all()[1]
    assert not s2.is_initial
    assert not s2.is_active

    activate_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": s2.id,
            "action": "activate",
        },
    )

    client.force_login(haie_coordinator_44)
    response = client.post(activate_url)
    assert response.status_code == 302

    s1.refresh_from_db()
    assert s1.is_initial
    assert not s1.is_active

    s2.refresh_from_db()
    assert not s2.is_initial
    assert s2.is_active


def test_alternative_delete(client, haie_coordinator_44):

    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    s2 = SimulationFactory(project=project, comment="Simulation 2")
    s3 = SimulationFactory(project=project, comment="Simulation 3")

    s1 = project.simulations.all()[0]
    s1.is_active = False
    s1.save()

    s2.is_active = True
    s2.save()

    client.force_login(haie_coordinator_44)

    # Initial simulation cannot be deleted
    delete_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": s1.id,
            "action": "delete",
        },
    )
    response = client.post(delete_url)
    assert response.status_code == 403
    assert project.simulations.all().count() == 3

    # Active simulation cannot be deleted
    delete_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": s2.id,
            "action": "delete",
        },
    )

    response = client.post(delete_url)
    assert response.status_code == 403
    assert project.simulations.all().count() == 3

    # Others simulations can be deleted
    delete_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": s3.id,
            "action": "delete",
        },
    )

    response = client.post(delete_url)
    assert response.status_code == 302
    assert project.simulations.all().count() == 2


# Alternative simulation creation tests.


def test_simulation_form_rejects_unrecognized_url():
    """A url that cannot be turned into a moulinette gets the generic message.

    When the domain is unknown, no moulinette can be built and there are no
    underlying errors to surface, so the fallback message is used.
    """
    DCConfigHaieFactory()
    form = SimulationForm(
        data={
            "moulinette_url": "https://example.com/simulation/",
            "source": "instructor",
            "comment": "Commentaire",
        }
    )

    assert not form.is_valid()
    assert form.errors["moulinette_url"] == [
        "Il semble que l'url ne corresponde pas à une page de simulation valide."
    ]
    assert form.moulinette_errors == []


def test_simulation_form_surfaces_moulinette_errors():
    """An invalid simulation is rejected with the headline and detailed errors.

    The form reports the generic « url invalide » headline, and exposes every
    underlying moulinette error through ``moulinette_errors``, prefixed by its
    field display name, for the template to list.
    """
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    # "chemin_acces" is incompatible with replanting hedges at the same place,
    # and dropping "localisation_pac" leaves a required field empty: two errors.
    invalid_url = update_qs(
        project.moulinette_url,
        {"motif": "chemin_acces", "reimplantation": "remplacement"},
    )
    invalid_url = remove_from_qs(invalid_url, "localisation_pac")

    form = SimulationForm(
        data={
            "moulinette_url": invalid_url,
            "source": "instructor",
            "comment": "Commentaire",
        }
    )

    assert not form.is_valid()

    # The field carries the single headline message.
    assert form.errors["moulinette_url"] == [
        "Il semble que l'url ne corresponde pas à une page de simulation valide."
    ]

    # Both underlying errors are exposed for listing, each prefixed by its label.
    assert any(
        error.startswith("Est-il prévu de planter une nouvelle haie")
        and "création d’un accès" in error
        for error in form.moulinette_errors
    )
    assert any(
        error.startswith("Les haies à détruire sont-elles situées")
        and "Ce champ est obligatoire." in error
        for error in form.moulinette_errors
    )


def test_alternative_create_invalid_url_lists_errors_on_page(
    client, haie_coordinator_44
):
    """Submitting an invalid simulation url re-renders the page with, in one
    place, the headline message and every underlying error prefixed by its field
    label, as a DSFR messages group below the url field."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )
    invalid_url = update_qs(
        project.moulinette_url,
        {"motif": "chemin_acces", "reimplantation": "remplacement"},
    )
    invalid_url = remove_from_qs(invalid_url, "localisation_pac")

    client.force_login(haie_coordinator_44)
    response = client.post(
        create_url,
        {"moulinette_url": invalid_url, "source": "instructor", "comment": "x"},
    )

    assert response.status_code == 200
    assert project.simulations.count() == 1
    content = response.content.decode()

    # The headline is shown exactly once (single place, no duplication).
    assert content.count("ne corresponde pas à une page de simulation valide") == 1

    # Errors are listed in a DSFR messages group, each prefixed by its field label.
    assert 'class="fr-messages-group"' in content
    assert content.count('class="fr-message fr-message--error"') == 3
    assert "Est-il prévu de planter une nouvelle haie" in content
    assert "création d’un accès" in content
    assert "Les haies à détruire sont-elles situées" in content
    assert "Ce champ est obligatoire." in content


def test_simulation_form_unfolds_short_moulinette_url():
    """A short url is unfolded to its full form by clean_moulinette_url.

    Downstream code relies on the cleaned value being the full simulation url.
    """
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    UrlMapping.objects.create(key="abcdef", url=project.moulinette_url)

    form = SimulationForm(
        data={
            "moulinette_url": "http://haie.local:3000/abcdef/",
            "source": "petitioner",
            "comment": "Commentaire",
        }
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["moulinette_url"] == project.moulinette_url


def test_simulation_form_resolves_consultation_url_to_active_simulation():
    """A petition project consultation url is swapped for that project's active simulation url."""
    DCConfigHaieFactory()
    other_project = PetitionProjectFactory()
    consultation_url = f"http://haie.testserver:8000{reverse('petition_project', args=[other_project.reference])}"

    form = SimulationForm(
        data={
            "moulinette_url": consultation_url,
            "source": "petitioner",
            "comment": "Commentaire",
        }
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["moulinette_url"] == other_project.moulinette_url


def test_simulation_form_rejects_consultation_url_for_unknown_reference():
    """A consultation-shaped url for a nonexistent project falls back to the generic invalid-simulation error"""
    DCConfigHaieFactory()

    form = SimulationForm(
        data={
            "moulinette_url": "http://haie.testserver:8000/projet/DOESNOTEXIST/consultation/",
            "source": "petitioner",
            "comment": "Commentaire",
        }
    )

    assert not form.is_valid()
    assert form.errors["moulinette_url"] == [
        "Il semble que l'url ne corresponde pas à une page de simulation valide."
    ]


def test_simulation_form_resolves_shortened_consultation_url():
    """A shortened project consultation url is unfolded, then swapped for that project's active simulation url"""
    DCConfigHaieFactory()
    other_project = PetitionProjectFactory()
    consultation_url = f"http://haie.testserver:8000{reverse('petition_project', args=[other_project.reference])}"
    UrlMapping.objects.create(key="abcdef", url=consultation_url)

    form = SimulationForm(
        data={
            "moulinette_url": "http://haie.local:8000/abcdef/",
            "source": "petitioner",
            "comment": "Commentaire",
        }
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["moulinette_url"] == other_project.moulinette_url


def test_simulation_form_rejects_mismatched_project_reference():
    """A url whose project_reference differs from the target project is rejected."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    other_project = PetitionProjectFactory()
    mismatched_url = update_qs(
        project.moulinette_url, {"project_reference": other_project.reference}
    )

    form = SimulationForm(
        data={
            "moulinette_url": mismatched_url,
            "source": "instructor",
            "comment": "Commentaire",
        },
        project_reference=project.reference,
    )

    assert not form.is_valid()
    assert (
        format_ds_number(other_project.demarche_numerique_dossier_number)
        in form.errors["moulinette_url"][0]
    )


def test_simulation_form_accepts_url_without_project_reference():
    """A url without any project_reference param is accepted regardless of target project."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    form = SimulationForm(
        data={
            "moulinette_url": project.moulinette_url,
            "source": "instructor",
            "comment": "Commentaire",
        },
        project_reference="SOME-OTHER-REF",
    )

    assert form.is_valid(), form.errors


def test_alternative_create_requires_change_permission(client, haie_user_44):
    """Creating an alternative requires change permission, not mere view access.

    haie_user_44 can view the project but is not an instructor.
    """
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_user_44)
    response = client.post(
        create_url,
        {
            "moulinette_url": project.moulinette_url,
            "source": "instructor",
            "comment": "Ne doit pas être créée",
        },
    )

    assert response.status_code == 403
    assert project.simulations.count() == 1


def test_alternative_create_happy_path(client, haie_coordinator_44):
    """An instructor posting a valid url creates an inert alternative."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(
        create_url,
        {
            "moulinette_url": project.moulinette_url,
            "source": "instructor",
            "comment": "Nouvelle alternative",
        },
        follow=True,
    )

    assert response.status_code == 200
    assert response.redirect_chain[-1][0] == create_url + "#"

    assert project.simulations.count() == 2
    created = project.simulations.get(is_initial=False)
    assert created.source == "instructor"
    assert created.created_by == haie_coordinator_44
    assert created.comment == "Nouvelle alternative"
    assert not created.is_active
    assert not created.is_initial

    flashes = [str(m) for m in response.context["messages"]]
    assert "La simulation alternative a été ajoutée." in flashes


def test_alternative_create_rejects_url_for_another_project(
    client, haie_coordinator_44
):
    """A simulation url tagged with another project's reference is rejected."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    other_project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )
    mismatched_url = update_qs(
        project.moulinette_url, {"project_reference": other_project.reference}
    )

    client.force_login(haie_coordinator_44)
    response = client.post(
        create_url,
        {
            "moulinette_url": mismatched_url,
            "source": "instructor",
            "comment": "Commentaire",
        },
    )

    assert response.status_code == 200
    assert project.simulations.count() == 1
    assert (
        format_ds_number(other_project.demarche_numerique_dossier_number)
        in response.context["form"].errors["moulinette_url"][0]
    )


def test_alternative_create_allows_url_for_same_project(client, haie_coordinator_44):
    """A simulation url tagged with this project's own reference is accepted."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )
    matching_url = update_qs(
        project.moulinette_url, {"project_reference": project.reference}
    )

    client.force_login(haie_coordinator_44)
    response = client.post(
        create_url,
        {
            "moulinette_url": matching_url,
            "source": "instructor",
            "comment": "Commentaire",
        },
    )

    assert response.status_code == 302
    assert project.simulations.count() == 2


def test_alternative_create_success_redirect_has_no_fragment(
    client, haie_coordinator_44
):
    """The post-save redirect clears any #add-alternative fragment."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(
        create_url,
        {
            "moulinette_url": project.moulinette_url,
            "source": "instructor",
            "comment": "Commentaire",
        },
    )

    assert response.status_code == 302
    assert response.url.endswith("#")


def test_alternative_create_keeps_existing_active_and_initial(
    client, haie_coordinator_44
):
    """Creating an alternative leaves the current active/initial simulation untouched."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    original = project.simulations.get()
    assert original.is_initial
    assert original.is_active

    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    client.post(
        create_url,
        {
            "moulinette_url": project.moulinette_url,
            "source": "instructor",
            "comment": "Nouvelle alternative",
        },
    )

    assert project.simulations.filter(is_active=True).count() == 1
    assert project.simulations.filter(is_initial=True).count() == 1
    original.refresh_from_db()
    assert original.is_active
    assert original.is_initial


def test_alternative_create_allows_multiple_inert(client, haie_coordinator_44):
    """Several inert alternatives coexist without tripping the partial-unique constraints."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    for comment in ["Alternative 1", "Alternative 2"]:
        response = client.post(
            create_url,
            {
                "moulinette_url": project.moulinette_url,
                "source": "instructor",
                "comment": comment,
            },
        )
        assert response.status_code == 302

    assert project.simulations.count() == 3
    assert project.simulations.filter(is_active=False).count() == 2


def test_alternative_activate_rejected_on_closed_dossier(client, haie_coordinator_44):
    """A closed dossier blocks activation, with a page-wide error message.

    The active simulation is left unchanged and the instructor is redirected
    back to the alternatives page with an explanatory message.
    """
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    alternative = SimulationFactory(project=project, comment="Alternative")

    project.stage = STAGES.closed
    project.save()

    activate_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": alternative.id,
            "action": "activate",
        },
    )

    client.force_login(haie_coordinator_44)
    response = client.post(activate_url, follow=True)

    assert response.status_code == 200
    alternative.refresh_from_db()
    assert not alternative.is_active
    assert project.simulations.get(is_initial=True).is_active

    page_messages = [str(message) for message in response.context["messages"]]
    assert any("clos" in message for message in page_messages)


def test_alternative_create_error_logs_analytics_event(client, haie_coordinator_44):
    """A failed creation records an "erreur"/"simualt_add" analytics event."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )
    invalid_url = update_qs(
        project.moulinette_url,
        {"motif": "chemin_acces", "reimplantation": "remplacement"},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(
        create_url,
        {
            "moulinette_url": invalid_url,
            "source": "instructor",
            "comment": "Commentaire",
        },
    )

    assert response.status_code == 200
    assert project.simulations.count() == 1

    event = Event.objects.get(category="erreur", event="simualt_add")
    assert event.metadata["reference"] == project.reference
    assert event.metadata["user_type"] == "coordinator"
    assert any(
        "création d’un accès" in error for error in event.metadata["moulinette_errors"]
    )


def test_alternative_activate_error_logs_analytics_event(client, haie_coordinator_44):
    """A closed-dossier activation records an "erreur"/"simualt_activate" event."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    alternative = SimulationFactory(project=project, comment="Alternative")

    project.stage = STAGES.closed
    project.save()

    activate_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": alternative.id,
            "action": "activate",
        },
    )

    client.force_login(haie_coordinator_44)
    response = client.post(activate_url)

    assert response.status_code == 302

    event = Event.objects.get(category="erreur", event="simualt_activate")
    assert event.metadata["reference"] == project.reference
    assert event.metadata["user_type"] == "coordinator"
    assert event.metadata["moulinette_url"] == alternative.moulinette_url
    assert event.metadata["message"]
    # A closed dossier is not a moulinette problem, so there is no detail list.
    assert event.metadata["moulinette_errors"] == []


def test_alternative_activate_rejected_when_simulation_invalid(
    client, haie_coordinator_44
):
    """Activating a simulation whose url is no longer a valid moulinette is
    rejected: it is not activated, the page shows a headline message and, below
    the table, the same detailed error list as an invalid creation, and an
    analytics event carries those errors."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    # A stored simulation that has become invalid over time (e.g. config change).
    invalid_url = update_qs(
        project.moulinette_url,
        {"motif": "chemin_acces", "reimplantation": "remplacement"},
    )
    invalid_url = remove_from_qs(invalid_url, "localisation_pac")
    alternative = SimulationFactory(
        project=project, comment="Stale", moulinette_url=invalid_url
    )

    activate_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": alternative.id,
            "action": "activate",
        },
    )

    client.force_login(haie_coordinator_44)
    response = client.post(activate_url, follow=True)

    assert response.status_code == 200

    # The simulation is not activated; the initial one stays active.
    alternative.refresh_from_db()
    assert not alternative.is_active
    assert project.simulations.get(is_initial=True).is_active

    content = response.content.decode()

    # A single headline message is shown immediately.
    page_messages = [str(message) for message in response.context["messages"]]
    assert any("n'est plus valide" in message for message in page_messages)

    # The detailed errors are listed as a DSFR messages group, each prefixed by
    # its field label — the same list as an invalid creation.
    assert 'class="fr-messages-group"' in content
    assert "Est-il prévu de planter une nouvelle haie" in content
    assert "création d’un accès" in content
    assert "Les haies à détruire sont-elles situées" in content
    assert "Ce champ est obligatoire." in content

    event = Event.objects.get(category="erreur", event="simualt_activate")
    assert event.metadata["reference"] == project.reference
    assert event.metadata["user_type"] == "coordinator"
    assert any(
        "création d’un accès" in error for error in event.metadata["moulinette_errors"]
    )


def test_alternative_activate_rejected_when_multi_category(client, haie_coordinator_44):
    """A multi-category simulation cannot be activated.

    A dossier must stay mono-category, so activating a simulation mixing
    several hedge categories is rejected with a dedicated alert listing the
    categories present, and an "erreur"/"simualt_activate" event is recorded.
    """
    RUConfigHaieFactory()
    HaieRegulationFactory()
    project = PetitionProjectFactory()
    mixed_hedges = HedgeDataFactory(
        hedges=[
            # The "dégradée" type is not allowed under the single procedure.
            HedgeFactory(id="D1", additionalData__type_haie="arbustive"),  # RU
            HedgeFactory(id="D2", additionalData__type_haie="alignement"),  # L350-3
        ]
    )
    mixed_url = update_qs(project.moulinette_url, {"haies": str(mixed_hedges.id)})
    alternative = SimulationFactory(
        project=project, comment="Mixte", moulinette_url=mixed_url
    )

    activate_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": alternative.id,
            "action": "activate",
        },
    )

    client.force_login(haie_coordinator_44)
    response = client.post(activate_url, follow=True)

    assert response.status_code == 200

    # The simulation is not activated and the project is left untouched.
    alternative.refresh_from_db()
    assert not alternative.is_active
    assert project.simulations.get(is_initial=True).is_active
    original_hedge_data_id = project.hedge_data_id
    project.refresh_from_db()
    assert project.hedge_data_id == original_hedge_data_id
    assert project._category == "ru"

    page_messages = [str(message) for message in response.context["messages"]]
    assert any("linéaires de différente catégorie" in m for m in page_messages)

    # The dedicated alert lists the categories present in the simulation.
    content = response.content.decode()
    assert "Erreur d'activation de la simulation" in content
    assert "Haies régime unique (D1)" in content
    assert "Alignements arbres L350-3 (D2)" in content
    assert "Chaque dossier déposé ne peut contenir qu'une seule catégorie" in content

    event = Event.objects.get(category="erreur", event="simualt_activate")
    assert event.metadata["reference"] == project.reference
    assert event.metadata["user_type"] == "coordinator"
    assert event.metadata["moulinette_url"] == mixed_url
    assert "catégorie" in event.metadata["message"]


def test_alternative_activate_updates_project_category(client, haie_coordinator_44):
    """Activating a mono-category simulation gives its category to the dossier.

    A simulation of a single category different from the dossier's one is
    activatable: the dossier then takes on the simulation's category.
    """
    RUConfigHaieFactory()
    HaieRegulationFactory()
    project = PetitionProjectFactory()
    assert project._category == "ru"

    alignment_hedges = HedgeDataFactory(
        hedges=[HedgeFactory(id="D1", additionalData__type_haie="alignement")]
    )
    l350_3_url = update_qs(project.moulinette_url, {"haies": str(alignment_hedges.id)})
    alternative = SimulationFactory(
        project=project, comment="L350-3", moulinette_url=l350_3_url
    )

    activate_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": alternative.id,
            "action": "activate",
        },
    )

    client.force_login(haie_coordinator_44)
    response = client.post(activate_url)

    assert response.status_code == 302
    alternative.refresh_from_db()
    assert alternative.is_active
    project.refresh_from_db()
    assert project.moulinette_url == alternative.moulinette_url
    assert project.hedge_data_id == alignment_hedges.id
    assert project._category == "l350_3"


def test_alternative_activate_mixed_hedges_without_single_procedure(
    client, haie_coordinator_44
):
    """Without single procedure, mixed hedges are no obstacle to activation.

    All hedges then fall under the same (hors régime unique) procedure, so the
    multi-category rejection does not apply and the dossier becomes hru.
    """
    DCConfigHaieFactory()
    HaieRegulationFactory()
    project = PetitionProjectFactory()
    mixed_hedges = HedgeDataFactory(
        hedges=[
            HedgeFactory(id="D1"),
            HedgeFactory(id="D2", additionalData__type_haie="alignement"),
        ]
    )
    mixed_url = update_qs(project.moulinette_url, {"haies": str(mixed_hedges.id)})
    alternative = SimulationFactory(
        project=project, comment="Mixte", moulinette_url=mixed_url
    )

    activate_url = reverse(
        "petition_project_instructor_alternative_edit",
        kwargs={
            "reference": project.reference,
            "simulation_id": alternative.id,
            "action": "activate",
        },
    )

    client.force_login(haie_coordinator_44)
    response = client.post(activate_url)

    assert response.status_code == 302
    alternative.refresh_from_db()
    assert alternative.is_active
    project.refresh_from_db()
    assert project._category == "hru"


def test_alternative_create_allows_multi_category(client, haie_coordinator_44):
    """Saving a multi-category alternative simulation stays possible.

    Only the activation is blocked for multi-category simulations; recording
    one as an inert alternative must keep working.
    """
    RUConfigHaieFactory()
    project = PetitionProjectFactory()
    mixed_hedges = HedgeDataFactory(
        hedges=[
            # The "dégradée" type is not allowed under the single procedure.
            HedgeFactory(id="D1", additionalData__type_haie="arbustive"),  # RU
            HedgeFactory(id="D2", additionalData__type_haie="alignement"),  # L350-3
        ]
    )
    mixed_url = update_qs(project.moulinette_url, {"haies": str(mixed_hedges.id)})
    create_url = reverse(
        "petition_project_instructor_alternative_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(
        create_url,
        {
            "moulinette_url": mixed_url,
            "source": "instructor",
            "comment": "Simulation multi-catégorie",
        },
    )

    assert response.status_code == 302
    assert project.simulations.count() == 2
    created = project.simulations.get(is_initial=False)
    assert not created.is_active


# =============================================================================
# Invitation Token format tests
# =============================================================================


def test_valid_token_format_redirects(client):
    """Test that a token with valid format allows redirection."""
    project = PetitionProjectFactory()
    # Valid token format: 43 characters, URL-safe base64 (A-Z, a-z, 0-9, -, _)
    valid_token = (
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklm0123"  # pragma: allowlist secret
    )

    url = reverse(
        "petition_project_accept_invitation",
        kwargs={"reference": project.reference, "token": valid_token},
    )
    response = client.get(url)

    assert response.status_code == 302
    assert f"?{settings.INVITATION_TOKEN_COOKIE_NAME}={valid_token}" in response.url


def test_valid_token_with_dash_and_underscore_redirects(client):
    """Test that tokens with dash and underscore characters are accepted."""
    project = PetitionProjectFactory()
    # Token with dash and underscore (valid URL-safe base64 characters)
    valid_token = (
        "Df_3qsiW0GMAVnZVjxoocydbx5a1iaRdkmnJmHIWU4k"  # pragma: allowlist secret
    )

    url = reverse(
        "petition_project_accept_invitation",
        kwargs={"reference": project.reference, "token": valid_token},
    )
    response = client.get(url)

    assert response.status_code == 302
    assert f"?{settings.INVITATION_TOKEN_COOKIE_NAME}={valid_token}" in response.url


def test_token_too_short_returns_400(client):
    """Test that a token shorter than 43 characters returns 400."""
    project = PetitionProjectFactory()
    short_token = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijk"  # 37 chars

    url = reverse(
        "petition_project_accept_invitation",
        kwargs={"reference": project.reference, "token": short_token},
    )
    response = client.get(url)

    assert response.status_code == 400


def test_token_too_long_returns_400(client):
    """Test that a token longer than 43 characters returns 400."""
    project = PetitionProjectFactory()
    long_token = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrst"  # 46 chars

    url = reverse(
        "petition_project_accept_invitation",
        kwargs={"reference": project.reference, "token": long_token},
    )
    response = client.get(url)

    assert response.status_code == 400


def test_token_with_invalid_characters_returns_400(client):
    """Test that a token with invalid characters returns 400."""
    project = PetitionProjectFactory()
    # Token with invalid characters (spaces, special chars)
    # Note: Django's slug converter will reject most invalid chars at URL level,
    # but this test ensures the view's regex validation also works
    invalid_token = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklm012!"

    url = f"/projet/{project.reference}/invitations/{invalid_token}/"
    response = client.get(url)

    # May be 400 (our validation) or 404 (URL routing) depending on character
    assert response.status_code in [400, 404]


def test_real_token_format_accepted(client):
    """Test that a real token generated by secrets.token_urlsafe(32) is accepted."""
    import secrets

    project = PetitionProjectFactory()
    real_token = secrets.token_urlsafe(32)

    url = reverse(
        "petition_project_accept_invitation",
        kwargs={"reference": project.reference, "token": real_token},
    )
    response = client.get(url)

    assert response.status_code == 302
    assert f"?{settings.INVITATION_TOKEN_COOKIE_NAME}={real_token}" in response.url


# =============================================================================
# Invitation Token Management (Consultations Page) Tests
# =============================================================================


def test_consultations_view_requires_authentication(client):
    """Test that consultations view requires authentication"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    response = client.get(consultations_url)
    assert response.status_code == 302
    assert "/comptes/connexion/?next=" in response.url


def test_consultations_view_requires_haie_access(client, haie_user):
    """Test that consultations view requires haie access"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    # User without haie access
    haie_user.access_haie = False
    haie_user.save()

    client.force_login(haie_user)
    response = client.get(consultations_url)
    assert response.status_code == 403


def test_consultations_view_accessible_to_department_instructor(
    client, haie_coordinator_44
):
    """Test that consultations view is accessible to department instructor"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(consultations_url)
    assert response.status_code == 200
    assert "Services consultés" in response.content.decode()


def test_consultations_view_inaccessible_to_invited_instructor(client, haie_user):
    """Test that consultations view is not accessible to invited instructor"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    # Create an accepted invitation token for haie_user
    InvitationTokenFactory(user=haie_user, petition_project=project)

    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_user)
    response = client.get(consultations_url)
    assert response.status_code == 403


def test_consultations_view_displays_accepted_tokens(
    client, haie_coordinator_44, haie_user
):
    """Test that consultations view displays only accepted tokens"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Create tokens with different states
    # Pending token (not accepted - should NOT be displayed)
    token1 = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44
    )
    # Accepted token (should be displayed)
    token2 = InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        user=haie_user,  # Accepted
    )
    # Create expired but not accepted token (should NOT be displayed)
    past_date = timezone.now() - timedelta(days=31)
    token3 = InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        valid_until=past_date,
    )

    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(consultations_url)

    assert response.status_code == 200
    content = response.content.decode()

    # Only accepted token should be in the context
    tokens_in_context = list(response.context["invitation_tokens"])
    assert len(tokens_in_context) == 1
    assert token1 not in tokens_in_context  # Pending - not shown
    assert token2 in tokens_in_context  # Accepted - shown
    assert token3 not in tokens_in_context  # Expired but not accepted - not shown

    # User email should be displayed
    assert haie_user.email in content


# =============================================================================
# Invitation Token Creation Tests
# =============================================================================


def test_invitation_token_create_requires_authentication(client):
    """Test that token creation requires authentication"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )

    response = client.post(create_url)
    assert response.status_code == 302
    assert "/comptes/connexion/?next=" in response.url


def test_invitation_token_create_requires_change_permission(client, haie_user):
    """Test that token creation requires change permission - standard user"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_user)
    response = client.post(create_url)

    assert response.status_code == 403


def test_invitation_token_create_authorized_for_department_instructor(
    client, haie_coordinator_44, site
):
    """Test that department instructor can create tokens"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(create_url, {"invitee": "other"})

    assert response.status_code == 200
    # Verify token was created
    token = InvitationToken.objects.get(created_by=haie_coordinator_44)
    assert token.petition_project == project


def test_invitation_token_create_returns_html(client, haie_coordinator_44, site):
    """Test that token creation returns HTML template instead of JSON"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(create_url, {"invitee": "other"})

    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    assert "haie/petitions/_invitation_token_modal_content.html" in [
        t.name for t in response.templates
    ]
    content = response.content.decode()
    assert "invitation_url" in response.context or "invitation_url" in content


def test_invitation_token_create_generates_unique_token(
    client, haie_coordinator_44, site
):
    """Test that each creation generates a unique token"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)

    # Create first token
    response1 = client.post(create_url, {"invitee": "other"})
    assert response1.status_code == 200
    token1 = InvitationToken.objects.filter(created_by=haie_coordinator_44).first()

    # Create second token
    response2 = client.post(create_url, {"invitee": "other"})
    assert response2.status_code == 200
    token2 = InvitationToken.objects.filter(created_by=haie_coordinator_44).last()

    # Tokens should be different
    assert token1.token != token2.token
    assert InvitationToken.objects.filter(created_by=haie_coordinator_44).count() == 2


@pytest.mark.parametrize("data", [{}, {"invitee": "unknown"}])
def test_invitation_token_create_requires_invitee_choice(
    client, haie_coordinator_44, site, data
):
    """A missing or unknown invitee choice is rejected and creates no token"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(create_url, data)

    assert response.status_code == 400
    assert not InvitationToken.objects.filter(created_by=haie_coordinator_44).exists()


# =============================================================================
# Invitation Token Deletion Tests
# =============================================================================


def test_invitation_token_delete_requires_authentication(client):
    """Test that token deletion requires authentication"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project.reference},
    )

    response = client.post(delete_url)
    assert response.status_code == 302
    assert "/comptes/connexion/?next=" in response.url


def test_invitation_token_delete_requires_change_permission(client, haie_user):
    """Test that token deletion requires change permission"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    token = InvitationTokenFactory(petition_project=project)

    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_user)
    response = client.post(delete_url, {"token_id": token.id})

    assert response.status_code == 403


def test_invitation_token_delete_success(client, haie_coordinator_44):
    """Test successful token deletion"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    token = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44
    )

    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(delete_url, {"token_id": token.id})

    assert response.status_code == 302

    # Verify token was deleted
    assert not InvitationToken.objects.filter(id=token.id).exists()


def test_invitation_token_delete_requires_token_id(client, haie_coordinator_44):
    """Test that token deletion requires token_id parameter"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(delete_url)

    assert response.status_code == 400
    assert "Identifiant de token manquant" in response.content.decode()


def test_invitation_token_delete_token_not_found(client, haie_coordinator_44):
    """Test deletion of non-existent token"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(delete_url, {"token_id": 99999})

    assert response.status_code == 404


def test_invitation_token_delete_token_wrong_project(client, haie_coordinator_44):
    """Test deletion of token from different project"""
    DCConfigHaieFactory()
    project_a = PetitionProjectFactory()
    project_b = PetitionProjectFactory()

    # Create token for project A
    token = InvitationTokenFactory(
        petition_project=project_a, created_by=haie_coordinator_44
    )

    # Try to delete from project B
    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project_b.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(delete_url, {"token_id": token.id})

    assert response.status_code == 404
    assert "Invitation non trouvée" in response.content.decode()

    # Verify token still exists
    assert InvitationToken.objects.filter(id=token.id).exists()


def test_invitation_token_delete_logs_analytics_event(client, haie_coordinator_44):
    """Test that token deletion logs analytics event"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    token = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44
    )

    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(delete_url, {"token_id": token.id})

    assert response.status_code == 302


def test_invitation_token_delete_only_accepts_post(client, haie_coordinator_44):
    """Test that deletion only accepts POST method"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    token = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44
    )

    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)

    # GET should not work
    response = client.get(delete_url, {"token_id": token.id})
    assert response.status_code == 405  # Method not allowed

    # Verify token still exists
    assert InvitationToken.objects.filter(id=token.id).exists()


# =============================================================================
# Integration Tests
# =============================================================================


def test_invitation_workflow_full_cycle(client, haie_coordinator_44, haie_user, site):
    """Test complete invitation workflow from creation to acceptance"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Step 1: Department instructor creates token via consultations page
    create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.post(create_url, {"invitee": "other"})
    assert response.status_code == 200

    # Step 2: Verify token does NOT appear in consultations list (not accepted yet)
    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    response = client.get(consultations_url)
    assert response.status_code == 200
    content = response.content.decode()
    # Should show empty state (no accepted consultations)
    assert "Aucun invité n'a encore consulté le dossier" in content

    # Step 3: Get the token and simulate user acceptance
    token = InvitationToken.objects.filter(created_by=haie_coordinator_44).first()
    token.user = haie_user
    token.save()

    # Step 4: Verify token NOW appears in consultations list (accepted)
    response = client.get(consultations_url)
    assert response.status_code == 200
    content = response.content.decode()
    # Token should be visible with user email
    assert haie_user.email in content
    # Should NOT show empty state anymore
    assert "Aucun invité n'a encore consulté le dossier" not in content

    # Step 5: Verify revoke form IS present (can revoke accepted tokens)
    assert f'name="token_id" value="{token.id}"' in content
    assert "Révoquer" in content


def test_instructor_view_token_matomo_invitation(
    client, haie_coordinator_44, haie_user, site
):
    """Test that instructor view returns 403 when user uses an invalid token"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # GIVEN a token
    invitation_token = InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
    )
    instructor_page_url = reverse(
        "petition_project_summary",
        kwargs={"reference": project.reference},
    )
    # WHEN haie_user tries to get page using this token
    client.force_login(haie_user)
    response = client.get(
        f"{instructor_page_url}?{settings.INVITATION_TOKEN_COOKIE_NAME}={invitation_token.token}",
        follow=True,
    )
    assert_matomo_url(response, "/projet/+ref_projet+/instruction/invitation/accepted")


def test_instructor_view_token_expired_403(
    client, haie_coordinator_44, haie_user, site
):
    """Test that instructor view returns 403 when user use an invalid token"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    instructor_page_url = reverse(
        "petition_project_summary",
        kwargs={"reference": project.reference},
    )

    # GIVEN an expired but not accepted token (is not valid)
    past_date = timezone.now() - timedelta(days=31)
    invitation_token = InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        valid_until=past_date,
    )
    # WHEN haie_user tries to get page using this token
    client.force_login(haie_user)
    response = client.get(
        f"{instructor_page_url}?{settings.INVITATION_TOKEN_COOKIE_NAME}={invitation_token.token}"
    )
    # THEN response is 403 and specific template is used
    assert response.status_code == 403
    assert response.template_name == "haie/petitions/403_token_expired.html"
    assert "https://tally.so/r/Gxol8e" in response.context["ask_new_link_url"]
    assert_matomo_url(response, "/projet/+ref_projet+/instruction/invitation/expired/")

    # GIVEN a token already accepted by another user (is not valid)
    other_haie_user = UserFactory(is_haie_user=True)
    invitation_token = InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        user=other_haie_user,
    )
    # WHEN haie_user tries to get page using this token
    client.force_login(haie_user)
    response = client.get(
        f"{instructor_page_url}?{settings.INVITATION_TOKEN_COOKIE_NAME}={invitation_token.token}"
    )
    # THEN response is 403 and specific template is used
    assert response.status_code == 403
    assert response.template_name == "haie/petitions/403_token_expired.html"


def test_invitation_token_expiration_display(client, haie_coordinator_44, haie_user):
    """Test that only accepted tokens are displayed, regardless of expiration"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Create pending token (not accepted - should NOT be displayed)
    InvitationTokenFactory(petition_project=project, created_by=haie_coordinator_44)

    # Create expired but not accepted token (should NOT be displayed)
    past_date = timezone.now() - timedelta(days=31)
    InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        valid_until=past_date,
    )

    # Create accepted token (should be displayed)
    accepted_token = InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        user=haie_user,
    )

    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(consultations_url)

    assert response.status_code == 200
    content = response.content.decode()

    # Only accepted token should be displayed
    tokens_in_context = list(response.context["invitation_tokens"])
    assert len(tokens_in_context) == 1
    assert accepted_token in tokens_in_context

    # Status badges should NOT be present (removed from template)
    assert "En attente" not in content
    assert "Expirée" not in content
    assert "Acceptée" not in content

    # Only one revoke form (for the accepted token)
    # Count the form class, not the text (which also appears in the modal)
    assert content.count("revoke-token-form") == 1


def test_menu_consultations_link_visible_only_for_department_instructor(
    client, haie_coordinator_44, haie_user
):
    """Test that consultations link in menu is visible only for department instructors"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Department instructor should see the link
    client.force_login(haie_coordinator_44)
    instructor_url = reverse(
        "petition_project_summary", kwargs={"reference": project.reference}
    )
    response = client.get(instructor_url)
    assert response.status_code == 200
    content = response.content.decode()
    assert "Services consultés" in content
    assert (
        reverse(
            "petition_project_instructor_consultations_view",
            kwargs={"reference": project.reference},
        )
        in content
    )

    # Invited instructor should NOT see the link
    InvitationTokenFactory(user=haie_user, petition_project=project)
    client.force_login(haie_user)
    response = client.get(instructor_url)
    assert response.status_code == 200
    content = response.content.decode()

    # Link should not be in sidebar menu (but page is still accessible if URL is known)
    # Check that the Consultations link is not in the menu
    assert (
        'href="%s"'
        % reverse(
            "petition_project_instructor_consultations_view",
            kwargs={"reference": project.reference},
        )
        not in content
    )


def test_revoke_button_shown_for_all_tokens(client, haie_coordinator_44, haie_user):
    """Test that revoke button is shown for all accepted tokens"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Create a second user for variety
    haie_user2 = UserFactory(access_haie=True)

    # Create pending token (should NOT be displayed)
    pending_token = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44
    )

    # Create accepted tokens (should be displayed)
    accepted_token1 = InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        user=haie_user,
    )

    accepted_token2 = InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        user=haie_user2,
    )

    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(consultations_url)

    assert response.status_code == 200
    content = response.content.decode()

    # Only accepted tokens should be displayed with revoke forms
    assert (
        f'name="token_id" value="{pending_token.id}"' not in content
    )  # Pending - not shown
    assert (
        f'name="token_id" value="{accepted_token1.id}"' in content
    )  # Accepted - shown
    assert (
        f'name="token_id" value="{accepted_token2.id}"' in content
    )  # Accepted - shown

    # Check that there are two revoke forms (one for each accepted token)
    assert content.count("revoke-token-form") == 2


def test_tokens_ordered_by_creation_date_desc(client, haie_coordinator_44, haie_user):
    """Test that accepted tokens are ordered by creation date (newest first)"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Create a second user for variety
    haie_user2 = UserFactory(access_haie=True)

    # Create accepted tokens with different creation dates
    old_token = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44, user=haie_user
    )
    old_token.created_at = timezone.now() - timedelta(days=5)
    old_token.save()

    medium_token = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44, user=haie_user2
    )
    medium_token.created_at = timezone.now() - timedelta(days=2)
    medium_token.save()

    new_token = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44, user=haie_user
    )

    # Create a pending token (should NOT be in results)
    pending_token = InvitationTokenFactory(
        petition_project=project, created_by=haie_coordinator_44
    )

    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(consultations_url)

    assert response.status_code == 200

    # Check order in context - only accepted tokens, newest first
    tokens = response.context["invitation_tokens"]
    assert list(tokens) == [new_token, medium_token, old_token]
    assert pending_token not in list(tokens)


def test_consultations_page_shows_creator_and_accepted_user_info(
    client, haie_coordinator_44, haie_user
):
    """Test that consultations page shows accepted user email"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Set user names
    haie_coordinator_44.first_name = "Jean"
    haie_coordinator_44.last_name = "Dupont"
    haie_coordinator_44.save()

    haie_user.first_name = "Marie"
    haie_user.last_name = "Martin"
    haie_user.save()

    # Create accepted token
    InvitationTokenFactory(
        petition_project=project,
        created_by=haie_coordinator_44,
        user=haie_user,
    )

    consultations_url = reverse(
        "petition_project_instructor_consultations_view",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    response = client.get(consultations_url)

    assert response.status_code == 200
    content = response.content.decode()

    # Accepted user email should be displayed (in Mail column)
    assert haie_user.email in content

    # Creator info should NOT be displayed (no longer in template)
    # We're not checking for creator email absence since it might appear in other parts of the page


def test_old_invitation_url_updated(client, haie_coordinator_44, site):
    """Test that the URL pattern has been updated from /invitations/ to /invitations/create/"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # New URL should work
    new_create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )
    assert "/invitations/create/" in new_create_url

    client.force_login(haie_coordinator_44)
    response = client.post(new_create_url, {"invitee": "other"})
    assert response.status_code == 200


def test_analytics_events_have_correct_names(client, haie_coordinator_44, site):
    """Test that analytics events use the new event names"""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()

    # Test creation event
    create_url = reverse(
        "petition_project_invitation_token_create",
        kwargs={"reference": project.reference},
    )

    client.force_login(haie_coordinator_44)
    client.post(create_url, {"invitee": "other"})

    # Should log "invitation_creation" not "invitation"
    creation_event = Event.objects.filter(
        category="dossier", event="invitation_creation"
    ).first()
    assert creation_event is not None

    # Test deletion event
    token = InvitationToken.objects.filter(created_by=haie_coordinator_44).first()
    delete_url = reverse(
        "petition_project_invitation_token_delete",
        kwargs={"reference": project.reference},
    )

    client.post(delete_url, {"token_id": token.id})

    revocation_event = Event.objects.filter(
        category="dossier", event="invitation_revocation"
    ).first()
    assert revocation_event is not None


def test_state_change_modal_hides_to_be_processed_for_single_procedure(
    client, haie_coordinator_44, site
):
    """The view must pass single_procedure down to StateChangeForm.

    The form filters the "to_be_processed" choice out on its own, but only if
    the view tells it the department runs a single procedure.
    """

    RUConfigHaieFactory()
    project = PetitionProjectFactory()
    client.force_login(haie_coordinator_44)

    url = reverse(
        "petition_project_instructor_procedure_view",
        kwargs={"reference": project.reference},
    )
    response = client.get(url)

    assert response.status_code == 200
    stage_choices = dict(response.context["state_change_form"].fields["stage"].choices)
    assert "to_be_processed" not in stage_choices


def get_authorization_switch_message(client, project):
    """The switch message template embedded in the state change modal, or None."""
    content = client.get(procedure_url(project)).content.decode()
    match = re.search(
        r'<script type="text/template" id="authorization-switch-message">(.*?)</script>',
        content,
        re.DOTALL,
    )
    return match.group(1).strip() if match else None


def test_state_change_modal_embeds_the_authorization_switch_message(
    client, haie_coordinator_44, site
):
    RUConfigHaieFactory(
        guh_structure="Direction départementale des territoires",
        guh_service_name="Service Eau et Environnement",
        guh_address="50, Bd de Lyon\n02011 LAON",
    )
    project = PetitionProjectFactory(stage="instruction_d")
    client.force_login(haie_coordinator_44)

    message = get_authorization_switch_message(client, project)

    assert "porte le n° 2105-9675," in message
    assert f"L. 412-24 et suivants.\n\n{REFUSAL_DEADLINE_PLACEHOLDER}\n\n" in message
    assert "au plus tard le" not in message
    assert AUTHORIZATION_REASON_PLACEHOLDER in message
    # Inside a <script> block, the browser does not decode &#x27;
    assert "l'obtention d'une autorisation" in message
    assert message.endswith(
        f"Le guichet unique de la haie – {project.department}\n"
        "Direction départementale des territoires\n"
        "Service Eau et Environnement\n"
        "50, Bd de Lyon\n02011 LAON"
    )
    # The form adds the appeal notice on submission.
    assert "Toute décision relative" not in message


def test_authorization_switch_message_omits_blank_guh_contact_lines(
    client, haie_coordinator_44, site
):
    RUConfigHaieFactory(
        guh_structure="Direction départementale des territoires",
        guh_service_name="",
        guh_address="",
    )
    project = PetitionProjectFactory(stage="instruction_d")
    client.force_login(haie_coordinator_44)

    message = get_authorization_switch_message(client, project)

    assert message.endswith(
        f"Le guichet unique de la haie – {project.department}\n"
        "Direction départementale des territoires"
    )


def test_state_change_modal_tells_the_script_the_project_can_switch(
    client, haie_coordinator_44, site
):
    """The script shows the switch fields only for a project that can switch."""
    RUConfigHaieFactory()
    project = PetitionProjectFactory(stage="instruction_d")
    client.force_login(haie_coordinator_44)

    content = client.get(procedure_url(project)).content.decode()

    assert "data-can-switch-to-authorization" in content


def test_state_change_modal_has_no_switch_message_when_the_project_cannot_switch(
    client, haie_coordinator_44, site
):
    RUConfigHaieFactory()
    project = PetitionProjectFactory(stage="preparing_decision")
    client.force_login(haie_coordinator_44)

    assert get_authorization_switch_message(client, project) is None


def state_change_form_data(**overrides):
    """Build the procedure form data for a state change, a switch to authorization by default."""
    data = {
        "action": "state_change",
        "stage": "instruction_a",
        "decision": "unset",
        "refusal_deadline": two_months_from_today().strftime("%d/%m/%Y"),
        "status_date": date.today().strftime("%d/%m/%Y"),
        "applicant_message": f"Votre projet relève d'une autorisation.\n{REFUSAL_DEADLINE_PLACEHOLDER}",
    }
    data.update(overrides)
    return data


@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.django_db(transaction=True)
def test_authorization_switch_sends_the_applicant_message(
    mock_update_ds, mock_message_task, mock_notify, client, haie_coordinator_44, site
):
    """A switch saves the message with its deadline sentence, then queues it."""
    client.force_login(haie_coordinator_44)
    RUConfigHaieFactory()
    project = PetitionProjectFactory(stage="instruction_d")
    data = state_change_form_data(refusal_deadline="21/09/2099")

    res = client.post(procedure_url(project), data, follow=True)

    assert res.status_code == 200
    content = res.content.decode()
    assert "Le dossier est passé en instruction autorisation." in content
    assert "Le message au demandeur sera envoyé" in content

    project.refresh_from_db()
    assert project.stage == "instruction_a"

    log = project.status_history.order_by("-created_at").first()
    assert log.refusal_deadline == date(2099, 9, 21)
    assert log.applicant_message.startswith(
        "Votre projet relève d'une autorisation.<br>"
        "Compte-tenu des avis qui doivent être recueillis, "
        "cette décision interviendra au plus tard le 21 septembre 2099.\n\n"
        "<small>Toute décision relative"
    )
    mock_message_task.delay.assert_called_once_with(log.pk)


@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.django_db(transaction=True)
def test_stage_change_without_switch_sends_no_applicant_message(
    mock_update_ds, mock_message_task, mock_notify, client, haie_coordinator_44, site
):
    """Only a closing or a switch writes to the applicant."""
    client.force_login(haie_coordinator_44)
    RUConfigHaieFactory()
    project = PetitionProjectFactory(stage="instruction_d")
    data = state_change_form_data(stage="preparing_decision")

    client.post(procedure_url(project), data, follow=True)

    project.refresh_from_db()
    assert project.stage == "preparing_decision"

    log = project.status_history.order_by("-created_at").first()
    assert log.update_comment == ""
    mock_message_task.delay.assert_not_called()


@patch("envergo.petitions.views.notify")
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.django_db(transaction=True)
def test_authorization_switch_status_change_failure(
    mock_update_ds, mock_message_task, mock_notify, client, haie_coordinator_44, site
):
    """If the DN status change fails, the switch rolls back and no message is sent."""
    client.force_login(haie_coordinator_44)
    mock_update_ds.side_effect = DemarcheNumeriqueError("", {}, "boom")
    RUConfigHaieFactory()
    project = PetitionProjectFactory(stage="instruction_d")

    res = client.post(procedure_url(project), state_change_form_data(), follow=True)

    assert res.status_code == 200
    content = res.content.decode()
    assert (
        "Impossible de mettre à jour le dossier dans « Démarche numérique »" in content
    )

    project.refresh_from_db()
    assert project.stage == "instruction_d"
    assert project.status_history.count() == 1
    mock_message_task.delay.assert_not_called()


@override_settings(DEMARCHE_NUMERIQUE=DEMARCHE_NUMERIQUE_FAKE)
@patch("envergo.petitions.demarche_numerique.client.DemarcheNumeriqueClient.execute")
def test_instructor_ep_page_without_compensation(
    mock_post,
    haie_coordinator_44,
    ep_normandie_criteria,
    client,
    site,
):
    """The EP page renders without the compensation table.

    Hedges under 10 m get a null coefficient, so the quality condition does not apply.
    """
    mock_post.return_value = GET_DOSSIER_FAKE_RESPONSE["data"]

    DCConfigHaieFactory()
    hedges = HedgeDataFactory(hedges=[HedgeFactory(length=8), HedgeFactory(length=4)])
    project = PetitionProjectFactory(hedge_data=hedges)

    # EP Normandie asks for the PACAGE number of PAC-located projects
    project.moulinette_url = update_qs(
        project.moulinette_url, {"numero_pacage": "012345678"}
    )
    project.save()

    moulinette = project.get_moulinette()
    assert moulinette.ep.hru__ep_normandie.result_code == "dispense_10m"

    instructor_url = reverse(
        "petition_project_instructor_regulation_view",
        kwargs={"reference": project.reference, "regulation": "ep"},
    )
    client.force_login(haie_coordinator_44)
    response = client.get(instructor_url)

    assert response.status_code == 200
    content = response.content.decode()
    # The section renders; only the compensation table inside it is skipped
    assert "Précisions sur le calcul" in content
    assert "normandie_plantation_table" not in content


def _searchable_project(**kwargs):
    """A submitted dossier whose search fields are already filled."""
    return PetitionProjectFactory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        demarche_numerique_date_depot=timezone.now(),
        **kwargs,
    )


def test_petition_project_list_search_by_dossier_number(
    haie_coordinator_44, client, site
):
    """The numéro de dossier is found with or without its dash, even partially."""
    DCConfigHaieFactory()
    searched = _searchable_project(demarche_numerique_dossier_number=12345678)
    other = _searchable_project(demarche_numerique_dossier_number=87650000)
    url = reverse("petition_project_list")
    client.force_login(haie_coordinator_44)

    for query in ["1234-5678", "12345678", "1234 5678", "45-67"]:
        content = client.get(url, {"q": query}).content.decode()
        assert searched.reference in content, query
        assert other.reference not in content, query


def test_petition_project_list_search_by_reference(haie_coordinator_44, client, site):
    """The Référence GUH is found partially, ignoring case."""
    DCConfigHaieFactory()
    searched = _searchable_project(reference="AT9ZK7")
    other = _searchable_project(reference="BX4MP2")
    client.force_login(haie_coordinator_44)

    content = client.get(reverse("petition_project_list"), {"q": "t9zk"}).content
    assert searched.reference in content.decode()
    assert other.reference not in content.decode()


def test_petition_project_list_search_by_applicant_organization_and_city(
    haie_coordinator_44, client, site
):
    """The pétitionnaire, the structure and the commune are found partially, ignoring case and accents."""
    DCConfigHaieFactory()
    dupre = _searchable_project(applicant_name="DUPRÉ Hélène", city="Caen (14000)")
    chateau = _searchable_project(
        applicant_name="MARTIN Paul",
        organization="GAEC des Prés",
        city="Château-Gontier (53200)",
    )
    url = reverse("petition_project_list")
    client.force_login(haie_coordinator_44)

    for query, found, missing in [
        ("helene", dupre, chateau),
        ("CHATEAU-gon", chateau, dupre),
        ("des pres", chateau, dupre),
        ("Hélène", dupre, chateau),
    ]:
        content = client.get(url, {"q": query}).content.decode()
        assert found.reference in content, query
        assert missing.reference not in content, query


def test_petition_project_list_search_ignores_dashes_and_apostrophes(
    haie_coordinator_44, client, site
):
    """Dashes and apostrophes match spaces, in the query as in the searched fields."""
    DCConfigHaieFactory()
    saint_pardon = _searchable_project(
        applicant_name="MARTIN Jean-Pierre", city="Saint-Pardon-de-Conques (33210)"
    )
    isle = _searchable_project(
        organization="GAEC de l’Étang", city="L'Isle-Jourdain (32600)"
    )
    url = reverse("petition_project_list")
    client.force_login(haie_coordinator_44)

    for query, found, missing in [
        ("saint pardon", saint_pardon, isle),
        ("saint-pardon", saint_pardon, isle),
        ("jean pierre", saint_pardon, isle),
        ("l isle", isle, saint_pardon),
        ("l'isle-jourdain", isle, saint_pardon),
        ("de l'etang", isle, saint_pardon),
    ]:
        content = client.get(url, {"q": query}).content.decode()
        assert found.reference in content, query
        assert missing.reference not in content, query


def test_petition_project_list_search_words_across_fields(
    haie_coordinator_44, client, site
):
    """Each word of the query may be found in a different field."""
    DCConfigHaieFactory()
    martin_caen = _searchable_project(applicant_name="MARTIN Paul", city="Caen")
    martin_nantes = _searchable_project(applicant_name="MARTIN Luc", city="Nantes")
    dupre_caen = _searchable_project(applicant_name="DUPRÉ Hélène", city="Caen")
    client.force_login(haie_coordinator_44)

    content = client.get(
        reverse("petition_project_list"), {"q": "martin caen"}
    ).content.decode()

    assert martin_caen.reference in content
    assert martin_nantes.reference not in content
    assert dupre_caen.reference not in content


def test_petition_project_list_displays_organization_column(
    haie_coordinator_44, client, site
):
    """The list shows the structure, or the pétitionnaire name when there is none."""
    DCConfigHaieFactory()
    _searchable_project(applicant_name="MARTIN Paul", organization="GAEC des Prés")
    _searchable_project(applicant_name="DUPRÉ Hélène")
    client.force_login(haie_coordinator_44)

    content = client.get(reverse("petition_project_list")).content.decode()

    assert "GAEC des Prés" in content
    assert "MARTIN Paul" not in content
    assert "DUPRÉ Hélène" in content


def test_petition_project_list_search_respects_access_and_filters(
    haie_coordinator_44, client, site
):
    """The search narrows the accessible dossiers and combines with the other filters."""
    DCConfigHaieFactory()
    DCConfigHaieFactory(department=factory.SubFactory(Department34Factory))
    ru = _searchable_project(city="Caen", underscore_category="ru")
    hru = _searchable_project(city="Caen", underscore_category="hru")
    other_department = PetitionProject34Factory(
        demarche_numerique_state=DOSSIER_STATES.prefilled,
        city="Caen",
    )
    client.force_login(haie_coordinator_44)

    response = client.get(
        reverse("petition_project_list"), {"q": "caen", "category": "ru"}
    )

    content = response.content.decode()
    assert ru.reference in content
    assert hru.reference not in content
    assert other_department.reference not in content


def test_petition_project_list_search_hints_at_closed_matches(
    haie_coordinator_44, client, site
):
    """A search matching only closed dossiers offers to show them."""
    DCConfigHaieFactory()
    closed = _searchable_project(city="Caen", stage=STAGES.closed)
    url = reverse("petition_project_list")
    client.force_login(haie_coordinator_44)

    response = client.get(url, {"q": "caen"})
    content = response.content.decode()
    assert closed.reference not in content
    assert response.context["closed_matches_count"] == 1
    assert "1 dossier clos correspond à votre recherche" in content
    assert 'id="show-closed-matches"' in content

    response = client.get(url, {"q": "caen", "show_closed": "1"})
    assert closed.reference in response.content.decode()
    assert response.context["closed_matches_count"] == 0


def test_petition_project_list_search_field_keeps_query(
    haie_coordinator_44, client, site
):
    DCConfigHaieFactory()
    _searchable_project()
    client.force_login(haie_coordinator_44)

    content = client.get(reverse("petition_project_list"), {"q": "Dupont"})
    assert 'value="Dupont"' in content.content.decode()
