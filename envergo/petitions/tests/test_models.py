from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db.backends.postgresql.psycopg_any import DateRange

from envergo.analytics.models import Event
from envergo.contrib.sites.tests.factories import SiteFactory
from envergo.geodata.tests.factories import Department34Factory
from envergo.hedges.models import HedgeCategory
from envergo.hedges.tests.factories import HedgeDataFactory, HedgeFactory
from envergo.moulinette.prohibition_period import ProhibitionPeriod
from envergo.moulinette.tests.factories import (
    OUTSIDE_DEFAULT_AREA,
    ConfigHaieAreaFactory,
    DCConfigHaieFactory,
    RUConfigHaieFactory,
)
from envergo.petitions.models import (
    DECISIONS,
    DOSSIER_STATES,
    LOG_TYPES,
    STAGES,
    PetitionProject,
    ResultSnapshot,
    SilenceRule,
    StatusLog,
)
from envergo.petitions.tests.factories import (
    GET_DOSSIER_FAKE_RESPONSE,
    DeclarationProjectFactory,
    InvitationTokenFactory,
    PetitionProjectFactory,
    SimulationFactory,
    StatusLogFactory,
)
from envergo.users.tests.factories import UserFactory
from envergo.utils.urls import update_qs

pytestmark = pytest.mark.django_db


def stored_pdfs(media_root):
    """The PDF files present in media storage."""
    return list(Path(media_root).rglob("*.pdf"))


def test_set_department_on_save():
    DCConfigHaieFactory()
    petition_project = PetitionProjectFactory()
    assert petition_project.department.department == "44"


def test_petition_project_view_and_change_permissions(haie_user, admin_user):
    """Per-role matrix for has_view_permission / has_change_permission (referentiel)."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    dept = project.department
    other_dept = Department34Factory()

    # Coordinator on the project's department: can view AND change.
    coordinator = UserFactory(is_haie_coordinator=True)
    coordinator.departments.add(dept)

    # Coordinator on another department: no access at all on this project.
    other_coordinator = UserFactory(is_haie_coordinator=True)
    other_coordinator.departments.add(other_dept)

    # Consulted instructor (department access, not coordinator): view only.
    instructor = UserFactory(is_haie_user=True)
    instructor.departments.add(dept)

    # Invited on the dossier through a token: view only.
    invited = UserFactory(is_haie_user=True)
    InvitationTokenFactory(user=invited, petition_project=project)

    # Superuser: everything.
    assert project.has_view_permission(admin_user)
    assert project.has_change_permission(admin_user)

    assert project.has_view_permission(coordinator)
    assert project.has_change_permission(coordinator)

    assert project.has_view_permission(instructor)
    assert not project.has_change_permission(instructor)

    assert project.has_view_permission(invited)
    assert not project.has_change_permission(invited)

    # Guest (authenticated, no dept/token) and wrong-department coordinator: nothing.
    assert not project.has_view_permission(haie_user)
    assert not project.has_change_permission(haie_user)
    assert not project.has_view_permission(other_coordinator)
    assert not project.has_change_permission(other_coordinator)


def test_petition_project_permissions_for_anonymous_user():
    """An anonymous user has neither view nor change permission.

    AnonymousUser is not a User: it carries none of the guichet fields, so the
    permission checks must rule it out before reading them.
    """
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    anonymous = AnonymousUser()

    assert not project.has_view_permission(anonymous)
    assert not project.has_change_permission(anonymous)


@pytest.mark.parametrize(
    "category, stage, expected",
    [
        ("ru", STAGES.to_be_processed, True),
        ("ru", STAGES.instruction_d, True),
        ("ru", STAGES.instruction_a, False),
        ("ru", STAGES.instruction_h, False),
        ("ru", STAGES.preparing_decision, False),
        ("hru", STAGES.instruction_d, False),
        ("l350_3", STAGES.instruction_d, False),
    ],
)
def test_can_switch_to_authorization(category, stage, expected):
    project = PetitionProjectFactory.build(underscore_category=category, stage=stage)

    assert project.can_switch_to_authorization is expected


@pytest.mark.parametrize(
    "category, stage, expected",
    [
        ("ru", STAGES.instruction_d, SilenceRule.AGREEMENT),
        ("ru", STAGES.instruction_a, SilenceRule.REFUSAL),
        ("ru", STAGES.closed, None),
        ("hru", STAGES.instruction_d, None),
    ],
)
def test_silence_rule_in_a_stage(category, stage, expected):
    """Only the régime unique's instruction stages carry a silence rule."""
    project = PetitionProjectFactory.build(underscore_category=category)

    assert project.silence_rule_in(stage) == expected


def test_form_url_adds_alternative_param():
    """form_url appends project_reference to the query string."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    simulation = SimulationFactory(project=project)

    # Check that "project_reference" is not already in the initial url
    url = simulation.moulinette_url
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert "project_reference" not in params

    url = simulation.form_url
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert params["project_reference"] == [project.reference]


def test_form_url_does_not_duplicate_alternative_param():
    """form_url replaces an existing project_reference param instead of appending a second one."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    # Create a simulation whose moulinette_url already contains project_reference
    moulinette_url = project.moulinette_url + "&project_reference=" + project.reference
    simulation = SimulationFactory(project=project, moulinette_url=moulinette_url)
    url = simulation.form_url
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    # Should have exactly one value, not two
    assert params["project_reference"] == [project.reference]


@pytest.mark.haie
def test_result_url_adds_alternative_param():
    """result_url appends project_reference for new simulations."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    simulation = SimulationFactory(project=project, is_active=False)
    url = simulation.result_url
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert params["project_reference"] == [project.reference]


@pytest.mark.haie
def test_result_url_active_returns_project_url():
    """result_url points to the project page (without project_reference param) for active simulations."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    # Deactivate the initial simulation created by the factory
    project.simulations.update(is_active=False)
    simulation = SimulationFactory(project=project, is_active=True)
    url = simulation.result_url
    assert f"/projet/{project.reference}/" in url
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert "project_reference" not in params


def test_pinned_simulation_date_replaces_the_evaluated_date():
    """Pinning the simulation date changes the date the project is evaluated on."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    assert project.date != date(2025, 1, 29)

    project.pin_simulation_date(date(2025, 1, 29))

    assert project.date == date(2025, 1, 29)


def test_reloaded_project_is_evaluated_on_its_stored_date():
    """A reload picks up the simulation date stored in the database."""
    DCConfigHaieFactory()
    project = PetitionProjectFactory()
    assert project.date != date(2025, 1, 29)
    pinned_url = update_qs(project.moulinette_url, {"date": "2025-01-29"})
    PetitionProject.objects.filter(pk=project.pk).update(moulinette_url=pinned_url)

    project.refresh_from_db()

    assert project.date == date(2025, 1, 29)


def fake_dossier(state):
    """A « Démarche numérique » dossier, as the synchronization reads it."""
    return {
        "id": "RG9zc2llci0yMzE3ODQ0Mw==",
        "state": state,
        "dateDepot": "2025-01-29T16:25:03+01:00",
        "usager": {"email": "test@example.com"},
        "demarche": {"number": 103363},
    }


@pytest.mark.django_db(transaction=True)
class TestResultSnapshot:
    """Tests for ResultSnapshot model and automatic creation."""

    def test_create_for_project(self):
        """ResultSnapshot.create_for_project creates a snapshot with correct data."""
        DCConfigHaieFactory()
        project = PetitionProjectFactory()

        # Clear any snapshots created during project creation
        ResultSnapshot.objects.filter(project=project).delete()

        snapshot = ResultSnapshot.create_for_project(project=project)

        assert snapshot.project == project
        assert snapshot.moulinette_url == project.moulinette_url
        assert "haies" in snapshot.payload
        # The haies field should be the id (UUID) of the hedge_data
        assert snapshot.payload["haies"] == project.hedge_data.id

    def test_snapshot_created_on_new_project(self):
        """A ResultSnapshot is created when a new PetitionProject is saved."""
        DCConfigHaieFactory()

        # Count existing snapshots
        initial_count = ResultSnapshot.objects.count()

        project = PetitionProjectFactory()

        # A snapshot should have been created
        assert ResultSnapshot.objects.count() == initial_count + 1
        snapshot = ResultSnapshot.objects.filter(project=project).first()
        assert snapshot is not None
        assert snapshot.moulinette_url == project.moulinette_url

    def test_snapshot_created_on_moulinette_url_change(self):
        """A ResultSnapshot is created when moulinette_url changes."""
        DCConfigHaieFactory()
        project = PetitionProjectFactory()

        # Count snapshots after project creation
        initial_count = ResultSnapshot.objects.filter(project=project).count()

        # Change the moulinette_url
        new_url = project.moulinette_url.replace("motif=autre", "motif=chemin")
        project.moulinette_url = new_url
        project.save()

        # A new snapshot should have been created
        assert (
            ResultSnapshot.objects.filter(project=project).count() == initial_count + 1
        )
        latest_snapshot = (
            ResultSnapshot.objects.filter(project=project)
            .order_by("-created_at")
            .first()
        )
        assert latest_snapshot.moulinette_url == new_url

    def test_no_snapshot_on_unrelated_field_change(self):
        """No ResultSnapshot is created when unrelated fields change."""
        DCConfigHaieFactory()
        project = PetitionProjectFactory()

        # Count snapshots after project creation
        initial_count = ResultSnapshot.objects.filter(project=project).count()

        # Change an unrelated field
        project.reference = "NEW_REF_123"
        project.save()

        # No new snapshot should have been created
        assert ResultSnapshot.objects.filter(project=project).count() == initial_count

    def test_snapshot_payload_contains_moulinette_summary(self):
        """The snapshot payload contains data from moulinette.summary()."""
        DCConfigHaieFactory()
        project = PetitionProjectFactory()

        snapshot = ResultSnapshot.objects.filter(project=project).first()
        assert snapshot is not None

        # Check that some expected fields from moulinette.summary() are present
        # The exact fields depend on the moulinette configuration
        assert isinstance(snapshot.payload, dict)
        assert "haies" in snapshot.payload

    @pytest.mark.haie
    def test_snapshot_created_on_dossier_submission(self):
        """A ResultSnapshot is created when a dossier is submitted via synchronize_with_demarches_simplifiees."""
        SiteFactory(domain="testserver", name="testserver")

        DCConfigHaieFactory()
        # Create project in draft state (not yet submitted)
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)

        # Count snapshots after project creation
        initial_count = ResultSnapshot.objects.filter(project=project).count()

        # Simulate dossier submission from « Démarche numérique »
        project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        # A new snapshot should have been created because the moulinette_url is updated (adds date param)
        assert (
            ResultSnapshot.objects.filter(project=project).count() == initial_count + 1
        )
        latest_snapshot = (
            ResultSnapshot.objects.filter(project=project)
            .order_by("-created_at")
            .first()
        )
        # The snapshot should have the updated moulinette_url (with date param added)
        assert "date=2025-01-29" in latest_snapshot.moulinette_url


# The sync's commit callbacks only run in a real transaction.
@pytest.mark.django_db(transaction=True)
class TestDemarcheNumeriqueSync:
    """Synchronization of a project with its « Démarche numérique » dossier."""

    @pytest.mark.haie
    def test_simulations_date_updated_on_dossier_submission(self):
        """All simulations get the date param added to their moulinette_url on first submission."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)
        alternative = SimulationFactory(project=project, comment="Alternative")

        project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        alternative.refresh_from_db()
        assert "date=2025-01-29" in alternative.moulinette_url

    @pytest.mark.haie
    def test_auto_instruction_ru_sets_instruction_d_with_due_date(self):
        """A « ru » dossier arriving en_instruction is auto-moved to instruction_d
        with a due date equal to the deposit date."""
        from django.contrib.sites.models import Site

        Site.objects.get_or_create(domain="testserver", defaults={"name": "testserver"})

        DCConfigHaieFactory()
        # Default factory category is "ru"
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)
        assert project.stage == "to_be_processed"

        project.synchronize_with_demarche_numerique(fake_dossier("en_instruction"))

        status_log = StatusLog.objects.filter(
            petition_project=project,
            type=LOG_TYPES.status_change,
            stage="instruction_d",
        ).first()
        assert status_log is not None
        # Due date is the deposit date + 2 months (instruction period)
        assert status_log.due_date == date(2025, 3, 29)
        assert status_log.agreement_deadline == date(2025, 3, 29)

        project.refresh_from_db()
        assert project.stage == "instruction_d"
        assert project.due_date == date(2025, 3, 29)
        assert project.silence_deadline == date(2025, 3, 29)
        assert project.silence_rule == SilenceRule.AGREEMENT

    @pytest.mark.haie
    def test_auto_instruction_non_ru_sets_instruction_h_without_due_date(self):
        """A non-« ru » dossier arriving en_instruction is auto-moved to instruction_h
        without a due date."""
        from django.contrib.sites.models import Site

        Site.objects.get_or_create(domain="testserver", defaults={"name": "testserver"})

        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            underscore_category="hru",
            demarche_numerique_state=DOSSIER_STATES.draft,
        )
        assert project.stage == "to_be_processed"

        project.synchronize_with_demarche_numerique(fake_dossier("en_instruction"))

        status_log = StatusLog.objects.filter(
            petition_project=project,
            type=LOG_TYPES.status_change,
            stage="instruction_h",
        ).first()
        assert status_log is not None
        assert status_log.due_date is None
        assert status_log.agreement_deadline is None

        project.refresh_from_db()
        assert project.stage == "instruction_h"
        assert project.due_date is None

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_declaration_receipt_async")
    def test_ru_dossier_submission_sends_the_declaration_receipt(self, mock_task):
        """A « ru » dossier opens the two month tacit agreement delay on deposit."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        # Default factory category is "ru"
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)

        project.synchronize_with_demarche_numerique(fake_dossier("en_instruction"))

        assert mock_task.delay.call_count == 1
        # Due two months after the dépôt
        assert mock_task.delay.call_args[0] == (
            project.pk,
            "2025-01-29",
            "2025-03-29",
        )

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_declaration_receipt_async")
    def test_non_ru_dossier_submission_sends_no_receipt(self, mock_task):
        """Outside the régime unique, no tacit agreement delay, hence no receipt."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            underscore_category="hru",
            demarche_numerique_state=DOSSIER_STATES.draft,
        )

        project.synchronize_with_demarche_numerique(fake_dossier("en_instruction"))

        assert not mock_task.delay.called

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_new_dossier_email_async")
    def test_dossier_submission_sends_the_new_dossier_email(self, mock_task):
        """The GUH mailbox hears about a dossier when it is first submitted."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)

        project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        mock_task.delay.assert_called_once_with(project.pk)

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_new_dossier_email_async")
    def test_resync_of_submitted_dossier_sends_no_new_dossier_email(self, mock_task):
        """A dossier already submitted is not announced again."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            demarche_numerique_state=DOSSIER_STATES.en_construction
        )

        project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        assert not mock_task.delay.called

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.notify")
    def test_state_changed_outside_guh_alerts_the_team(self, mock_notify):
        """A state changed directly on « Démarche numérique » alerts the team."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            demarche_numerique_state=DOSSIER_STATES.en_construction
        )

        project.synchronize_with_demarche_numerique(fake_dossier("en_instruction"))

        mock_notify.assert_called_once()
        message = mock_notify.call_args[0][0]
        assert "changement de statut a eu lieu depuis" in message
        project.refresh_from_db()
        assert project.demarche_numerique_state == DOSSIER_STATES.en_instruction

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_declaration_receipt_async")
    @patch("envergo.petitions.tasks.send_new_dossier_email_async")
    @patch("envergo.petitions.tasks.notify")
    def test_resync_with_unchanged_state_has_no_effect(
        self, mock_notify, mock_email_task, mock_receipt_task
    ):
        """A sync that brings no state change alerts nobody and queues nothing."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            demarche_numerique_state=DOSSIER_STATES.en_construction
        )
        status_logs = StatusLog.objects.filter(petition_project=project)
        status_log_count = status_logs.count()

        project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        assert not mock_notify.called
        assert not mock_email_task.delay.called
        assert not mock_receipt_task.delay.called
        assert status_logs.count() == status_log_count

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_declaration_receipt_async")
    @patch("envergo.petitions.tasks.send_new_dossier_email_async")
    @patch("envergo.petitions.tasks.send_team_alert_async")
    @patch(
        "envergo.petitions.models.PetitionProject.update_demarche_numerique_cache",
        side_effect=RuntimeError,
    )
    def test_failed_sync_rolls_back_and_sends_nothing(
        self, mock_cache_update, mock_alert_task, mock_email_task, mock_receipt_task
    ):
        """A sync failing after the dépôt steps leaves the project as it was and sends nothing."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)

        with pytest.raises(RuntimeError):
            project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        project.refresh_from_db()
        assert project.demarche_numerique_state == DOSSIER_STATES.draft
        assert "date=" not in project.moulinette_url
        assert not Event.objects.filter(category="demande", event="depot").exists()
        assert not mock_alert_task.delay.called
        assert not mock_email_task.delay.called
        assert not mock_receipt_task.delay.called

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_declaration_receipt_async")
    @patch("envergo.petitions.tasks.send_new_dossier_email_async")
    @patch("envergo.petitions.tasks.send_team_alert_async")
    def test_stale_copy_does_not_replay_the_submission(
        self, mock_alert_task, mock_email_task, mock_receipt_task
    ):
        """Two syncs of the same draft project handle its dépôt only once."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)
        first_copy = PetitionProject.objects.get(pk=project.pk)
        stale_copy = PetitionProject.objects.get(pk=project.pk)
        dossier = fake_dossier("en_construction")

        first_copy.synchronize_with_demarche_numerique(dossier)
        stale_copy.synchronize_with_demarche_numerique(dossier)

        assert mock_alert_task.delay.call_count == 1
        assert mock_email_task.delay.call_count == 1
        assert mock_receipt_task.delay.call_count == 1

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_declaration_receipt_async")
    @patch("envergo.petitions.tasks.send_new_dossier_email_async")
    @patch("envergo.petitions.tasks.send_team_alert_async")
    def test_failing_alert_enqueue_still_queues_the_other_messages(
        self, mock_alert_task, mock_email_task, mock_receipt_task
    ):
        """A team alert that cannot be queued does not cost the email and receipt."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)
        mock_alert_task.delay.side_effect = ConnectionError

        project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        assert mock_email_task.delay.call_count == 1
        assert mock_receipt_task.delay.call_count == 1

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_declaration_receipt_async")
    @patch("envergo.petitions.tasks.send_new_dossier_email_async")
    @patch("envergo.petitions.tasks.send_team_alert_async")
    def test_submission_evaluates_the_project_on_its_depot_date(self, *mock_tasks):
        """After the dépôt, the project is evaluated with the rules of its dépôt date."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)
        # Evaluated before the sync, as an instructor page does.
        assert project.date != date(2025, 1, 29)
        assert project.get_moulinette().date != date(2025, 1, 29)

        project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        assert project.date == date(2025, 1, 29)
        assert project.get_moulinette().date == date(2025, 1, 29)

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_team_alert_async")
    def test_older_fetched_copy_is_skipped(self, mock_alert_task):
        """A copy fetched before the dossier's latest change does not overwrite it."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        cached_dossier = fake_dossier("en_instruction")
        cached_dossier["dateDerniereModification"] = "2025-02-01T10:00:00+01:00"
        project = PetitionProjectFactory(
            demarche_numerique_state=DOSSIER_STATES.en_instruction,
            demarche_numerique_raw_dossier=cached_dossier,
        )
        older_copy = fake_dossier("en_construction")
        older_copy["dateDerniereModification"] = "2025-01-31T10:00:00+01:00"

        project.synchronize_with_demarche_numerique(older_copy)

        project.refresh_from_db()
        assert project.demarche_numerique_state == DOSSIER_STATES.en_instruction
        assert not mock_alert_task.delay.called

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_team_alert_async")
    def test_fetched_copy_without_modification_date_is_synced(self, mock_alert_task):
        """A copy carrying no modification date is synced as usual."""
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory()
        cached_dossier = fake_dossier("en_instruction")
        cached_dossier["dateDerniereModification"] = "2025-02-01T10:00:00+01:00"
        project = PetitionProjectFactory(
            demarche_numerique_state=DOSSIER_STATES.en_instruction,
            demarche_numerique_raw_dossier=cached_dossier,
        )

        project.synchronize_with_demarche_numerique(fake_dossier("en_construction"))

        project.refresh_from_db()
        assert project.demarche_numerique_state == DOSSIER_STATES.en_construction
        assert mock_alert_task.delay.call_count == 1


@pytest.mark.haie
@patch("envergo.petitions.tasks.send_applicant_message_async")
@patch("envergo.petitions.models.update_demarche_numerique_status")
@pytest.mark.usefixtures("collected_fonts")
class TestCloseByTacitAgreement:
    """Closing a déclaration once silence means agreement."""

    AGREEMENT_DEADLINE = date(2026, 12, 5)

    def make_project(self):
        """An RU dossier in déclaration whose silence means agreement on AGREEMENT_DEADLINE."""
        RUConfigHaieFactory()
        return DeclarationProjectFactory(
            demarche_numerique_state=DOSSIER_STATES.en_instruction,
            demarche_numerique_raw_dossier=GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"],
            silence_deadline=self.AGREEMENT_DEADLINE,
        )

    def test_closing_records_a_tacit_agreement_on_the_agreement_deadline(
        self, mock_update_status, mock_send_message
    ):
        """The closing log dates the agreement on the deadline. No instructor authors it."""
        project = self.make_project()

        project.close_by_tacit_agreement()

        log = project.status_history.first()
        assert log.stage == STAGES.closed
        assert log.decision == DECISIONS.tacit_agreement
        assert log.status_date == self.AGREEMENT_DEADLINE
        assert log.update_comment.startswith(
            "Clôture automatique : silence vaut accord."
        )
        assert log.created_by is None
        assert project.stage == STAGES.closed
        assert project.decision == DECISIONS.tacit_agreement

    def test_closing_stores_the_attestation_as_the_decision_document(
        self, mock_update_status, mock_send_message
    ):
        """The attestation is kept with the dossier, like any decision document."""
        project = self.make_project()

        project.close_by_tacit_agreement()

        log = project.status_history.first()
        assert log.prefectural_order.name.endswith(".pdf")
        assert log.prefectural_order.read().startswith(b"%PDF-")

    def test_closing_marks_the_dossier_accepted_in_demarche_numerique(
        self, mock_update_status, mock_send_message
    ):
        """« Démarche numérique » shows the dossier as accepted."""
        project = self.make_project()

        project.close_by_tacit_agreement()

        mock_update_status.assert_called_once_with(project, DOSSIER_STATES.accepte)

    def test_closing_sends_the_applicant_the_tacit_agreement_message(
        self, mock_update_status, mock_send_message, django_capture_on_commit_callbacks
    ):
        """The applicant gets the fixed message once the closing is committed."""
        project = self.make_project()

        with django_capture_on_commit_callbacks(execute=True):
            project.close_by_tacit_agreement()

        log = project.status_history.first()
        assert "a fait l'objet d'un accord tacite" in log.applicant_message
        mock_send_message.delay.assert_called_once_with(log.pk)

    def test_failed_message_queuing_keeps_the_dossier_closed(
        self,
        mock_update_status,
        mock_send_message,
        django_capture_on_commit_callbacks,
        caplog,
    ):
        """A message that cannot be queued is logged, and the closing stands."""
        mock_send_message.delay.side_effect = RuntimeError
        project = self.make_project()

        with django_capture_on_commit_callbacks(execute=True):
            project.close_by_tacit_agreement()

        project.refresh_from_db()
        assert project.stage == STAGES.closed
        assert "in on_commit()" in caplog.text

    def test_failed_closing_leaves_no_attestation_in_storage(
        self, mock_update_status, mock_send_message, settings
    ):
        """A closing that « Démarche numérique » rejects keeps no attestation file."""
        mock_update_status.side_effect = RuntimeError
        project = self.make_project()

        with pytest.raises(RuntimeError):
            project.close_by_tacit_agreement()

        assert not stored_pdfs(settings.MEDIA_ROOT)


@pytest.mark.haie
class TestDueForTacitAgreement:
    """The dossiers the nightly job closes by tacit agreement."""

    TODAY = date(2026, 12, 5)

    def make_project(
        self,
        silence_deadline,
        category=HedgeCategory.ru,
        stage=STAGES.instruction_d,
        suspended=False,
    ):
        """A dossier in `stage` whose agreement delay in force ends on `silence_deadline`."""
        return PetitionProjectFactory(
            underscore_category=category,
            stage=stage,
            silence_rule=SilenceRule.AGREEMENT,
            silence_deadline=silence_deadline,
            is_additional_information_requested=suspended,
        )

    def test_dossiers_due_today_or_earlier_are_selected(self):
        """A dossier whose deadline passed while nobody answered is due."""
        due_today = self.make_project(self.TODAY)
        overdue = self.make_project(self.TODAY - timedelta(days=4))

        due = PetitionProject.objects.due_for_tacit_agreement(self.TODAY)

        assert set(due) == {due_today, overdue}

    def test_dossier_due_tomorrow_is_skipped(self):
        """Silence means agreement only once the deadline is reached."""
        self.make_project(self.TODAY + timedelta(days=1))

        assert not PetitionProject.objects.due_for_tacit_agreement(self.TODAY).exists()

    def test_dossier_waiting_for_documents_is_skipped(self):
        """Requesting documents suspends the delay."""
        self.make_project(self.TODAY, suspended=True)

        assert not PetitionProject.objects.due_for_tacit_agreement(self.TODAY).exists()

    def test_closed_dossier_is_skipped(self):
        """A dossier with a decision is no longer waiting for one."""
        self.make_project(self.TODAY, stage=STAGES.closed)

        assert not PetitionProject.objects.due_for_tacit_agreement(self.TODAY).exists()

    def test_dossier_outside_the_regime_unique_is_skipped(self):
        """Silence means agreement under the régime unique only."""
        self.make_project(self.TODAY, category=HedgeCategory.hru)

        assert not PetitionProject.objects.due_for_tacit_agreement(self.TODAY).exists()


@pytest.mark.haie
@patch("envergo.petitions.tasks.send_applicant_message_async")
class TestRequestComplements:
    """A request for compléments suspends the instruction."""

    PREVIOUS_DUE_DATE = date(2026, 12, 1)
    COMPLEMENTS_DUE_DATE = date(2027, 1, 15)
    APPLICANT_MESSAGE = "Pièces manquantes"

    def request_complements(self, project):
        """Request the compléments from the applicant, due on COMPLEMENTS_DUE_DATE."""
        return project.request_complements(
            complements_due_date=self.COMPLEMENTS_DUE_DATE,
            applicant_message=self.APPLICANT_MESSAGE,
            author=None,
        )

    def test_suspension_keeps_the_previous_due_date(self, mock_send):
        """The suspension log keeps the due date in force before it."""
        project = PetitionProjectFactory(due_date=self.PREVIOUS_DUE_DATE)

        log = self.request_complements(project)

        assert log.original_due_date == self.PREVIOUS_DUE_DATE

    def test_request_goes_to_the_applicant_after_commit(
        self, mock_send, django_capture_on_commit_callbacks
    ):
        """The applicant gets the request once the suspension is committed."""
        RUConfigHaieFactory()
        project = PetitionProjectFactory()

        with django_capture_on_commit_callbacks(execute=True):
            log = self.request_complements(project)

        assert log.applicant_message == self.APPLICANT_MESSAGE
        mock_send.delay.assert_called_once_with(log.pk)


@pytest.mark.haie
@patch("envergo.petitions.tasks.send_applicant_message_async")
class TestReceiveComplements:
    """The receipt of the compléments resumes the instruction."""

    RECEIVED_ON = date(2026, 11, 2)
    DUE_DATE = date(2027, 3, 15)

    def suspend(self, project):
        """Suspend the instruction of the dossier, in its current stage."""
        StatusLogFactory(
            petition_project=project,
            type=LOG_TYPES.suspension,
            stage=project.stage,
            due_date=date(2026, 12, 1),
        )
        project.is_additional_information_requested = True
        project.save()

    def receive_complements(self, project):
        """Receive the compléments on RECEIVED_ON, with the instruction due on DUE_DATE."""
        return project.receive_complements(
            received_on=self.RECEIVED_ON, due_date=self.DUE_DATE, author=None
        )

    def test_receipt_restarts_the_agreement_delay_of_a_declaration(self, mock_send):
        """The delay ends two months after the receipt, whatever due date is given."""
        RUConfigHaieFactory()
        project = DeclarationProjectFactory()
        self.suspend(project)

        log = self.receive_complements(project)

        two_months_after_receipt = date(2027, 1, 2)
        assert log.agreement_deadline == two_months_after_receipt
        assert project.silence_deadline == two_months_after_receipt
        assert project.due_date == two_months_after_receipt
        assert "2 janvier 2027" in log.applicant_message

    def test_receipt_restarts_no_agreement_delay_in_authorisation(self, mock_send):
        """Silence means refusal in authorisation, so no récépissé goes out."""
        project = PetitionProjectFactory(stage=STAGES.instruction_a)
        self.suspend(project)

        log = self.receive_complements(project)

        assert log.agreement_deadline is None
        assert log.applicant_message == ""


@pytest.mark.haie
@patch("envergo.petitions.models.update_demarche_numerique_status")
class TestChangeStatusManually:
    """An instructor sets the stage, decision and due date freely."""

    STATUS_DATE = date(2026, 10, 15)

    def change_to_declaration(self, project):
        """Move the dossier into déclaration, effective on STATUS_DATE."""
        return project.change_status_manually(
            status_date=self.STATUS_DATE,
            stage=STAGES.instruction_d,
            decision=DECISIONS.unset,
            due_date=None,
            update_comment="",
            author=None,
        )

    def test_entering_declaration_starts_the_agreement_delay(self, mock_update):
        """A requalified dossier gets two months from the day it enters déclaration."""
        project = PetitionProjectFactory(stage=STAGES.instruction_a)

        log = self.change_to_declaration(project)

        assert log.agreement_deadline == date(2026, 12, 15)
        assert project.silence_deadline == date(2026, 12, 15)

    def test_staying_in_declaration_keeps_the_agreement_deadline(self, mock_update):
        """A change within déclaration keeps the running delay."""
        project = DeclarationProjectFactory(silence_deadline=date(2026, 11, 20))

        log = self.change_to_declaration(project)

        assert log.agreement_deadline is None
        assert project.silence_deadline == date(2026, 11, 20)

    def test_dossier_outside_the_regime_unique_gets_no_deadline(self, mock_update):
        """Silence means agreement under the régime unique only."""
        project = PetitionProjectFactory(
            underscore_category=HedgeCategory.hru, stage=STAGES.instruction_h
        )

        log = self.change_to_declaration(project)

        assert log.agreement_deadline is None
        assert project.silence_deadline is None

    def test_preparing_the_decision_keeps_the_agreement_delay(self, mock_update):
        """A pending dossier outside instruction keeps its déclaration's delay."""
        project = DeclarationProjectFactory(silence_deadline=date(2026, 11, 20))

        project.change_status_manually(
            status_date=self.STATUS_DATE,
            stage=STAGES.preparing_decision,
            decision=DECISIONS.unset,
            due_date=None,
            update_comment="",
            author=None,
        )

        assert project.silence_deadline == date(2026, 11, 20)
        assert project.silence_rule == SilenceRule.AGREEMENT

    def test_entering_authorisation_ends_the_agreement_delay(self, mock_update):
        """Silence means refusal in authorisation, so no agreement is in force."""
        project = DeclarationProjectFactory()

        project.change_status_manually(
            status_date=self.STATUS_DATE,
            stage=STAGES.instruction_a,
            decision=DECISIONS.unset,
            due_date=None,
            update_comment="",
            author=None,
        )

        assert project.silence_rule == SilenceRule.REFUSAL
        assert project.silence_deadline is None


@pytest.mark.haie
@patch("envergo.petitions.models.update_demarche_numerique_status")
class TestSwitchToAuthorization:
    """An instructor moves a déclaration into authorisation."""

    REFUSAL_DEADLINE = date(2027, 3, 1)

    def test_switch_records_the_refusal_deadline_and_the_message(self, mock_update):
        """Silence means refusal at the deadline the applicant is told about."""
        project = DeclarationProjectFactory()

        log = project.switch_to_authorization(
            status_date=date(2026, 11, 2),
            refusal_deadline=self.REFUSAL_DEADLINE,
            applicant_message="Votre dossier passe en autorisation.",
            update_comment="Enjeux Natura 2000",
            author=None,
        )

        assert log.stage == STAGES.instruction_a
        assert log.refusal_deadline == self.REFUSAL_DEADLINE
        assert log.due_date == self.REFUSAL_DEADLINE
        assert log.applicant_message == "Votre dossier passe en autorisation."
        assert log.update_comment == "Enjeux Natura 2000\nMessage envoyé au demandeur."
        assert project.silence_rule == SilenceRule.REFUSAL
        assert project.silence_deadline == self.REFUSAL_DEADLINE


@pytest.mark.haie
@patch("envergo.petitions.models.update_demarche_numerique_status")
class TestCloseByExpressDecision:
    """An instructor closes the dossier with an express decision."""

    def test_closing_without_a_decision_document(self, mock_update):
        """A decision without a document leaves the dossier without one."""
        project = DeclarationProjectFactory()

        log = project.close_by_express_decision(
            status_date=date(2026, 11, 2),
            decision=DECISIONS.dropped,
            prefectural_order=None,
            applicant_message="Votre dossier est classé sans suite.",
            update_comment="",
            author=None,
        )

        assert log.stage == STAGES.closed
        assert log.decision == DECISIONS.dropped
        assert not log.prefectural_order
        assert project.prefectural_order_log is None
        assert project.silence_deadline is None
        assert project.silence_rule is None

    def test_failed_closing_leaves_no_decision_document_in_storage(
        self, mock_update, settings
    ):
        """A closing that « Démarche numérique » rejects keeps no arrêté file."""
        mock_update.side_effect = RuntimeError
        project = DeclarationProjectFactory()
        arrete = SimpleUploadedFile("arrete.pdf", b"%PDF-1.4")

        with pytest.raises(RuntimeError):
            project.close_by_express_decision(
                status_date=date(2026, 11, 2),
                decision=DECISIONS.express_agreement,
                prefectural_order=arrete,
                applicant_message="Votre dossier est accepté.",
                update_comment="",
                author=None,
            )

        assert not stored_pdfs(settings.MEDIA_ROOT)


SEARCH_DISPLAY_FIELDS = {
    "project_url": "ABC123",
    "organization": "Q2hhbXAtNDcyOTE3MQ==",
    "city": "Q2hhbXAtNDcyOTE4Nw==",
}


class TestSearchFields:
    """The pétitionnaire name, structure and commune, copied from the dossier for the list."""

    def test_refresh_copies_applicant_organization_and_city(self):
        DCConfigHaieFactory(
            demarche_numerique_config__display_fields=SEARCH_DISPLAY_FIELDS
        )
        project = PetitionProjectFactory(
            demarche_numerique_raw_dossier=GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"]
        )

        project.refresh_search_fields()

        assert project.applicant_name == "LAMARR Hedy"
        assert project.organization == "GAEC Choupi"
        assert project.city == "Laon (02000)"

    def test_refresh_without_fields_in_config(self):
        DCConfigHaieFactory()
        project = PetitionProjectFactory(
            demarche_numerique_raw_dossier=GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"]
        )

        project.refresh_search_fields()

        assert project.applicant_name == "LAMARR Hedy"
        assert project.organization == ""
        assert project.city == ""

    def test_refresh_without_cached_dossier(self):
        DCConfigHaieFactory(
            demarche_numerique_config__display_fields=SEARCH_DISPLAY_FIELDS
        )
        project = PetitionProjectFactory(demarche_numerique_raw_dossier={})

        project.refresh_search_fields()

        assert project.applicant_name == ""
        assert project.organization == ""
        assert project.city == ""

    @pytest.mark.haie
    def test_synchronization_fills_search_fields(self):
        DCConfigHaieFactory(
            demarche_numerique_config__display_fields=SEARCH_DISPLAY_FIELDS
        )
        fetched_dossier = deepcopy(GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"])
        project = PetitionProjectFactory(
            demarche_numerique_state=fetched_dossier["state"]
        )

        project.synchronize_with_demarche_numerique(fetched_dossier)

        project.refresh_from_db()
        assert project.applicant_name == "LAMARR Hedy"
        assert project.organization == "GAEC Choupi"
        assert project.city == "Laon (02000)"

    @pytest.mark.haie
    @patch("envergo.petitions.tasks.send_declaration_receipt_async")
    @patch("envergo.petitions.tasks.send_new_dossier_email_async")
    @patch("envergo.petitions.tasks.send_team_alert_async")
    def test_submission_reads_search_fields_with_the_depot_date_config(
        self, *mock_tasks
    ):
        """A dossier synced after a config change is read with the config of its dépôt date."""
        # GIVEN a config valid at the dépôt date (2025-03-21) that knows the structure
        # and commune fields, replaced since by a config that does not
        SiteFactory(domain="testserver", name="testserver")
        DCConfigHaieFactory(
            demarche_numerique_config__display_fields=SEARCH_DISPLAY_FIELDS,
            validity_range=DateRange(date(2024, 1, 1), date(2025, 6, 1), "[)"),
        )
        DCConfigHaieFactory(validity_range=DateRange(date(2025, 6, 1), None, "[)"))
        fetched_dossier = deepcopy(GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"])

        # GIVEN a draft project not synced yet
        project = PetitionProjectFactory(demarche_numerique_state=DOSSIER_STATES.draft)

        # GIVEN the config valid today gives no structure nor commune for this dossier
        undated_project = PetitionProjectFactory(
            demarche_numerique_raw_dossier=fetched_dossier
        )
        undated_project.refresh_search_fields()
        assert undated_project.organization == ""
        assert undated_project.city == ""

        # WHEN the submitted dossier is synced
        project.synchronize_with_demarche_numerique(fetched_dossier)

        # THEN the structure and commune are read with the config of the dépôt date
        project.refresh_from_db()
        assert project.organization == "GAEC Choupi"
        assert project.city == "Laon (02000)"

    def test_backfill_command_fills_search_fields(self):
        DCConfigHaieFactory(
            demarche_numerique_config__display_fields=SEARCH_DISPLAY_FIELDS
        )
        project = PetitionProjectFactory(
            demarche_numerique_raw_dossier=GET_DOSSIER_FAKE_RESPONSE["data"]["dossier"]
        )
        assert project.city == ""

        call_command("backfill_dossier_search_fields")

        project.refresh_from_db()
        assert project.applicant_name == "LAMARR Hedy"
        assert project.organization == "GAEC Choupi"
        assert project.city == "Laon (02000)"


DEPARTMENT_RANGE = DateRange(date(2027, 3, 1), date(2027, 8, 1))
AREA_RANGE = DateRange(date(2027, 3, 15), date(2027, 9, 1))


def make_project(*hedges):
    """A project removing the given hedges."""
    return PetitionProjectFactory(hedge_data=HedgeDataFactory(hedges=hedges))


class TestProhibitionPeriod:
    """Tests for PetitionProject.prohibition_period."""

    def test_hedge_inside_an_area_gets_the_area_period(self):
        """An area overrides the department period over its zones."""
        config = DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        project = make_project(HedgeFactory())

        assert project.prohibition_period == ProhibitionPeriod.from_range(AREA_RANGE)

    def test_hedge_outside_every_area_gets_the_department_period(self):
        """Outside every area, the department period applies."""
        config = DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        project = make_project(HedgeFactory(latLngs=OUTSIDE_DEFAULT_AREA))

        department_period = ProhibitionPeriod.from_range(DEPARTMENT_RANGE)
        assert project.prohibition_period == department_period

    def test_hedges_in_and_out_of_an_area_get_one_covering_period(self):
        """Works are forbidden whenever any hedge of the project is in its period."""
        config = DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        project = make_project(
            HedgeFactory(), HedgeFactory(latLngs=OUTSIDE_DEFAULT_AREA)
        )

        covering = ProhibitionPeriod(DEPARTMENT_RANGE.lower, AREA_RANGE.upper)
        assert project.prohibition_period == covering

    def test_no_hedges_to_remove_gets_the_department_period(self):
        """A project without hedges to remove still gets a period."""
        config = DCConfigHaieFactory(prohibition_range=DEPARTMENT_RANGE)
        ConfigHaieAreaFactory(config=config, prohibition_range=AREA_RANGE)
        project = make_project(HedgeFactory(to_plant=True))

        department_period = ProhibitionPeriod.from_range(DEPARTMENT_RANGE)
        assert project.prohibition_period == department_period

    def test_no_period_anywhere_gives_no_period(self):
        """Without any configured period, there is none to apply."""
        DCConfigHaieFactory(prohibition_range=None)
        project = make_project(HedgeFactory())

        assert project.prohibition_period is None
