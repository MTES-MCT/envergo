import json
from datetime import date, timedelta

import pytest
from django.contrib.sites.models import Site
from django.db.backends.postgresql.psycopg_any import DateRange
from django.urls import reverse

from envergo.contrib.sites.tests.factories import SiteFactory
from envergo.hedges.models import HedgeData
from envergo.hedges.tests.factories import HedgeDataFactory, HedgeFactory
from envergo.moulinette.models import ConfigHaie
from envergo.moulinette.tests.factories import DCConfigHaieFactory
from envergo.moulinette.utils import MoulinetteUrl
from envergo.petitions.models import DOSSIER_STATES, UNSUBMITTED_DOSSIER_STATES
from envergo.petitions.tests.factories import PetitionProjectFactory, SimulationFactory
from envergo.utils.urls import remove_from_qs

pytestmark = [pytest.mark.django_db, pytest.mark.haie]


@pytest.fixture(autouse=True)
def site() -> Site:
    return SiteFactory()


def get_page_title(res):
    """Return the content of the page's <title> tag."""
    return res.content.decode().split("<title>")[1].split("</title>")[0]


def test_hedge_input_without_config_should_have_default_hedge_properties_form(client):
    """When dept. contact info is not set, eval is unavailable."""

    url = reverse("input_hedges", args=["02", "plantation"])
    res = client.get(url)

    assert res.status_code == 200
    assert 'name="plantation-sur_parcelle_pac"' in res.content.decode()
    assert 'name="plantation-connexion_boisement"' not in res.content.decode()


def test_hedge_input_with_config_should_have_set_hedge_properties_form(client):
    """When dept. contact info is not set, eval is unavailable."""
    DCConfigHaieFactory(
        hedge_to_plant_properties_form="envergo.hedges.forms.HedgeToPlantPropertiesAisneForm",
        hedge_to_remove_properties_form="envergo.hedges.forms.HedgeToRemovePropertiesCalvadosForm",
    )
    url = reverse("input_hedges", args=["44", "plantation"])
    res = client.get(url)

    assert res.status_code == 200
    assert 'name="plantation-sur_parcelle_pac"' in res.content.decode()
    assert 'name="plantation-connexion_boisement"' in res.content.decode()
    assert 'name="plantation-essences_non_bocageres"' not in res.content.decode()

    # The removal dialog is read only in plantation mode, so it has no inputs
    removal_form = res.context["hedge_to_remove_data_form"]
    assert "connexion_boisement" not in removal_form.fields
    assert "essences_non_bocageres" in removal_form.fields


def test_hedge_input_uses_config_matching_simulation_date(client):
    """The date query param selects the correct config for hedge form properties."""
    today = date.today()
    one_year_ago = today - timedelta(days=365)
    one_year_later = today + timedelta(days=365)

    # Old config with custom form properties (e.g. Calvados)
    DCConfigHaieFactory(
        hedge_to_plant_properties_form="envergo.hedges.forms.HedgeToPlantPropertiesAisneForm",
        validity_range=DateRange(one_year_ago, today, "[)"),
    )
    # Current config with default form properties
    DCConfigHaieFactory(
        validity_range=DateRange(today, one_year_later, "[)"),
    )

    # Simulation with a past date → should use the old config's form
    past_date = (today - timedelta(days=30)).strftime("%Y%m%d")
    url = reverse("input_hedges", args=["44", "plantation"])
    res = client.get(url, {"department": "44", "date": past_date})
    assert res.status_code == 200
    assert 'name="plantation-connexion_boisement"' in res.content.decode()

    # Simulation with today's date → should use the current config's default form
    today_str = today.strftime("%Y%m%d")
    res = client.get(url, {"department": "44", "date": today_str})
    assert res.status_code == 200
    assert 'name="plantation-connexion_boisement"' not in res.content.decode()


def test_hedge_conditions_get_returns_405(client):
    url = reverse("hedge_conditions")
    res = client.get(url, {"department": "44"})
    assert res.status_code == 405


def test_get_conditions_url_removal_mode_returns_empty(client):
    url = reverse("input_hedges", args=["44", "removal"])
    res = client.get(url)
    assert res.status_code == 200
    assert res.context["hedge_conditions_url"] == ""


def test_get_conditions_url_plantation_mode_returns_url_with_params(client):
    url = reverse("input_hedges", args=["44", "plantation"])
    res = client.get(url, {"department": "44", "motif": "autre"})
    assert res.status_code == 200
    conditions_url = res.context["hedge_conditions_url"]
    assert conditions_url.startswith(reverse("hedge_conditions") + "?")
    assert "department=44" in conditions_url
    assert "motif=autre" in conditions_url


@pytest.mark.parametrize(
    "mode, title",
    [
        ("removal", "Saisie des haies à détruire"),
        ("plantation", "Saisie des haies à planter"),
    ],
)
def test_hedge_input_title_depends_on_mode(client, mode, title):
    res = client.get(reverse("input_hedges", args=["44", mode]))
    assert title in get_page_title(res)


@pytest.mark.parametrize("mode", ["read_only", "public"])
def test_hedge_input_unknown_mode_is_not_found(client, mode):
    url = reverse("input_hedges", args=["44", mode])
    res = client.get(url)
    assert res.status_code == 404


class TestDossierHedgesReadOnly:
    def test_displays_dossier_hedges_with_plantation_conditions(self, client):
        DCConfigHaieFactory()
        project = PetitionProjectFactory()
        url = reverse(
            "petition_project_hedges_read_only",
            kwargs={"reference": project.reference},
        )

        res = client.get(url, {"source": "consultation"})

        assert res.status_code == 200
        assert res.context["mode"] == "read_only"
        assert res.context["department_centroid"].keys() == {"lat", "lng"}
        assert res.context["hedge_data"] == project.hedge_data.data
        assert "Conditions à respecter pour la plantation" in res.content.decode()
        conditions_url = res.context["hedge_conditions_url"]
        assert conditions_url.startswith(reverse("hedge_conditions") + "?")
        assert "department=44" in conditions_url

    def test_uses_dossier_config_hedge_properties_forms(self, client):
        DCConfigHaieFactory(
            hedge_to_plant_properties_form="envergo.hedges.forms.HedgeToPlantPropertiesAisneForm",
            hedge_to_remove_properties_form="envergo.hedges.forms.HedgeToRemovePropertiesCalvadosForm",
        )
        project = PetitionProjectFactory()
        url = reverse(
            "petition_project_hedges_read_only",
            kwargs={"reference": project.reference},
        )

        res = client.get(url)

        assert "connexion_boisement" in res.context["hedge_to_plant_data_form"].fields
        assert (
            "essences_non_bocageres" in res.context["hedge_to_remove_data_form"].fields
        )

    def test_unknown_reference_is_not_found(self, client):
        url = reverse(
            "petition_project_hedges_read_only", kwargs={"reference": "UNKNOWN"}
        )
        res = client.get(url)
        assert res.status_code == 404

    def test_dossier_without_config_is_not_found(self, client):
        project = PetitionProjectFactory()
        url = reverse(
            "petition_project_hedges_read_only",
            kwargs={"reference": project.reference},
        )
        res = client.get(url)
        assert res.status_code == 404


class TestSimulationHedgesReadOnly:
    @pytest.fixture
    def simulation(self):
        DCConfigHaieFactory()
        project = PetitionProjectFactory()
        hedge_data = HedgeDataFactory(data=[HedgeFactory(length=42).toDict()])
        moulinette_url = project.moulinette_url.replace(
            str(project.hedge_data.pk), str(hedge_data.pk)
        )
        return SimulationFactory(project=project, moulinette_url=moulinette_url)

    def url(self, simulation):
        return reverse(
            "petition_project_instructor_alternative_hedges",
            kwargs={
                "reference": simulation.project.reference,
                "simulation_id": simulation.id,
            },
        )

    def test_displays_simulation_hedges(self, client, haie_coordinator_44, simulation):
        client.force_login(haie_coordinator_44)

        res = client.get(self.url(simulation), {"source": "instruction"})

        assert res.status_code == 200
        assert res.context["mode"] == "read_only"
        assert res.context["department_centroid"].keys() == {"lat", "lng"}
        simulation_hedge_data = HedgeData.objects.get(
            pk=MoulinetteUrl(simulation.moulinette_url)["haies"]
        )
        assert res.context["hedge_data"] == simulation_hedge_data.data
        assert res.context["hedge_data"] != simulation.project.hedge_data.data
        assert str(simulation_hedge_data.pk) in res.context["hedge_conditions_url"]

    def test_user_without_view_permission_is_denied(
        self, client, haie_user, simulation
    ):
        client.force_login(haie_user)
        res = client.get(self.url(simulation))
        assert res.status_code == 403

    def test_simulation_without_config_is_not_found(
        self, client, haie_coordinator_44, simulation
    ):
        ConfigHaie.objects.all().delete()
        client.force_login(haie_coordinator_44)
        res = client.get(self.url(simulation))
        assert res.status_code == 404

    def test_simulation_without_hedges_is_not_found(
        self, client, haie_coordinator_44, simulation
    ):
        simulation.moulinette_url = remove_from_qs(simulation.moulinette_url, "haies")
        simulation.save()
        client.force_login(haie_coordinator_44)
        res = client.get(self.url(simulation))
        assert res.status_code == 404

    def test_simulation_of_another_dossier_is_not_found(
        self, client, haie_coordinator_44, simulation
    ):
        client.force_login(haie_coordinator_44)
        other_simulation = SimulationFactory(
            project=PetitionProjectFactory(reference="OTHER")
        )
        url = reverse(
            "petition_project_instructor_alternative_hedges",
            kwargs={
                "reference": simulation.project.reference,
                "simulation_id": other_simulation.id,
            },
        )
        res = client.get(url)
        assert res.status_code == 404


class TestDossierHedgesPublic:
    def test_displays_submitted_dossier_hedges(self, client):
        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            demarche_numerique_state=DOSSIER_STATES.accepte
        )
        url = reverse(
            "dossier_hedges_public",
            args=[project.demarche_numerique_dossier_number],
        )

        res = client.get(url)

        assert res.status_code == 200
        assert res.context["mode"] == "read_only"
        assert res.context["department_centroid"].keys() == {"lat", "lng"}
        assert res.context["hedge_data"] == project.hedge_data.data
        assert "hedge_conditions_url" not in res.context
        assert 'id="hedge-conditions"' not in res.content.decode()

    def test_dossier_number_with_dash_is_accepted(self, client):
        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            demarche_numerique_dossier_number=21059675,
            demarche_numerique_state=DOSSIER_STATES.accepte,
        )

        res = client.get("/haies/2105-9675/")

        assert res.status_code == 200
        assert res.context["petition_project"] == project
        title = get_page_title(res)
        assert "Dossier n° 2105-9675 – Carte des haies" in title
        assert "Saisie" not in title

    def test_unknown_dossier_number(self, client):

        res = client.get("/haies/2105-9675F/")

        assert res.status_code == 404

    @pytest.mark.parametrize("state", UNSUBMITTED_DOSSIER_STATES)
    def test_unsubmitted_dossier_is_not_found(self, client, state):
        DCConfigHaieFactory()
        project = PetitionProjectFactory(demarche_numerique_state=state)
        url = reverse(
            "dossier_hedges_public",
            args=[project.demarche_numerique_dossier_number],
        )
        res = client.get(url)
        assert res.status_code == 404

    def test_post_is_not_allowed(self, client):
        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            demarche_numerique_state=DOSSIER_STATES.accepte
        )
        url = reverse(
            "dossier_hedges_public",
            args=[project.demarche_numerique_dossier_number],
        )
        res = client.post(url, data="[]", content_type="application/json")
        assert res.status_code == 405


def test_hedge_input_post_creates_a_new_snapshot(client):
    """Posting to the id-less url always creates a fresh HedgeData."""
    DCConfigHaieFactory()
    payload = [HedgeFactory().toDict()]
    url = reverse("input_hedges", args=["44", "removal"])

    res = client.post(url, data=json.dumps(payload), content_type="application/json")

    assert res.status_code == 201
    input_id = res.json()["input_id"]
    hedge_data = HedgeData.objects.get(id=input_id)
    assert hedge_data.data[0]["latLngs"] == payload[0]["latLngs"]


def test_hedge_input_post_to_existing_uuid_is_rejected(client):
    """Updating an existing snapshot via its shareable uuid is forbidden."""
    hedge_data = HedgeDataFactory()
    original_data = hedge_data.data
    tampered = [HedgeFactory(length=999).toDict()]
    url = reverse("input_hedges", args=["44", "removal", hedge_data.id])

    res = client.post(url, data=json.dumps(tampered), content_type="application/json")

    assert res.status_code == 405
    hedge_data.refresh_from_db()
    assert hedge_data.data == original_data


class TestStoredXSS:
    """YWH-PGM10356-251: stored XSS via unvalidated HedgeData JSON."""

    XSS_PAYLOAD = "x'><script>alert('XSS')</script><div id='y"

    def test_payload_is_escaped_on_public_page(self, client):
        hedge_data = HedgeDataFactory(
            data=[HedgeFactory(additionalData__note=self.XSS_PAYLOAD).toDict()]
        )
        url = reverse("input_hedges", args=["44", "removal", hedge_data.id])

        res = client.get(url)

        assert res.status_code == 200
        assert b"<script>alert" not in res.content

    def test_payload_is_escaped_on_admin_map(self, admin_client):
        hedge_data = HedgeDataFactory(
            data=[HedgeFactory(additionalData__note=self.XSS_PAYLOAD).toDict()]
        )
        url = reverse("admin:hedges_hedgedata_map", args=[hedge_data.id])

        res = admin_client.get(url)

        assert res.status_code == 200
        assert b"<script>alert" not in res.content

    def test_payload_in_post_is_rejected(self, client):
        """The exact attack from the bug bounty report: only a note field, no valid data."""
        DCConfigHaieFactory()
        entry = HedgeFactory().toDict()
        entry["additionalData"] = {"note": self.XSS_PAYLOAD}
        url = reverse("input_hedges", args=["44", "removal"])

        res = client.post(
            url, data=json.dumps([entry]), content_type="application/json"
        )

        assert res.status_code == 400

    def test_unknown_additional_data_keys_are_stripped(self, client):
        DCConfigHaieFactory()
        payload = [HedgeFactory(additionalData__injected_key="malicious").toDict()]
        url = reverse("input_hedges", args=["44", "removal"])

        res = client.post(
            url, data=json.dumps(payload), content_type="application/json"
        )

        assert res.status_code == 201
        stored = HedgeData.objects.get(id=res.json()["input_id"])
        assert "injected_key" not in stored.data[0]["additionalData"]

    def test_invalid_type_haie_is_rejected(self, client):
        DCConfigHaieFactory()
        payload = [HedgeFactory(additionalData__type_haie="not_a_real_type").toDict()]
        url = reverse("input_hedges", args=["44", "removal"])

        res = client.post(
            url, data=json.dumps(payload), content_type="application/json"
        )

        assert res.status_code == 400

    def test_invalid_hedge_type_is_rejected(self, client):
        DCConfigHaieFactory()
        entry = HedgeFactory().toDict()
        entry["type"] = "INVALID"
        url = reverse("input_hedges", args=["44", "removal"])

        res = client.post(
            url, data=json.dumps([entry]), content_type="application/json"
        )

        assert res.status_code == 400

    def test_invalid_latlngs_is_rejected(self, client):
        DCConfigHaieFactory()
        entry = HedgeFactory().toDict()
        entry["latLngs"] = "not a list"
        url = reverse("input_hedges", args=["44", "removal"])

        res = client.post(
            url, data=json.dumps([entry]), content_type="application/json"
        )

        assert res.status_code == 400

    def test_absent_booleans_are_normalized_to_false(self, client):
        DCConfigHaieFactory()
        entry = HedgeFactory().toDict()
        del entry["additionalData"]["sur_parcelle_pac"]
        del entry["additionalData"]["vieil_arbre"]
        url = reverse("input_hedges", args=["44", "removal"])

        res = client.post(
            url, data=json.dumps([entry]), content_type="application/json"
        )

        assert res.status_code == 201
        stored = HedgeData.objects.get(id=res.json()["input_id"])
        stored_additional = stored.data[0]["additionalData"]
        assert stored_additional["sur_parcelle_pac"] is False
        assert stored_additional["vieil_arbre"] is False
