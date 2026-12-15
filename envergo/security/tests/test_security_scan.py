from dataclasses import replace
from unittest.mock import patch

import pytest
from django.core.management import call_command

from envergo.security.inventory import Component, Ecosystem
from envergo.security.models import DismissalReason, Severity, Vulnerability
from envergo.security.osv import Finding
from envergo.users.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

COMPONENT = Component("some-package", "1.0.0", Ecosystem.PYPI)
KNOWN_FLAW = Finding("GHSA-known", "Known flaw", Severity.HIGH, [])
NEW_FLAW = Finding("GHSA-new", "New flaw", Severity.LOW, ["1.0.1"])
CLOSED_FLAW = Finding("GHSA-closed", "Closed flaw", Severity.LOW, [])
HIGH_FLAW = Finding("GHSA-high", "High flaw", Severity.HIGH, [])
LOW_FLAW = Finding("GHSA-low", "Low flaw", Severity.LOW, [])


@pytest.fixture(autouse=True)
def scan_enabled(settings):
    """Turn on the scan, which is off by default."""
    settings.SECURITY_SCAN_ENABLED = True


def run_scan(findings, component=COMPONENT):
    """Run the command with OSV reporting these findings on `component`."""
    findings_by_component = {component: findings}
    with (
        patch(
            "envergo.security.management.commands.security_scan.read_components",
            return_value=[component],
        ),
        patch(
            "envergo.security.management.commands.security_scan.find_vulnerabilities",
            return_value=findings_by_component,
        ),
    ):
        call_command("security_scan")


def test_scan_syncs_open_vulnerabilities():
    """A new flaw adds a row, a known one keeps its date, a closed one is deleted."""
    run_scan([KNOWN_FLAW, CLOSED_FLAW])
    known_row = Vulnerability.objects.get(vulnerability_id=KNOWN_FLAW.id)

    known_flaw_with_fix = replace(KNOWN_FLAW, fixed_versions=["1.0.2"])
    run_scan([known_flaw_with_fix, NEW_FLAW])

    open_ids = Vulnerability.objects.values_list("vulnerability_id", flat=True)
    assert set(open_ids) == {KNOWN_FLAW.id, NEW_FLAW.id}

    updated_known_row = Vulnerability.objects.get(vulnerability_id=KNOWN_FLAW.id)
    assert updated_known_row.detected_at == known_row.detected_at
    assert updated_known_row.fixed_versions == ["1.0.2"]


def test_scan_alerts_only_on_new_important_vulnerabilities(settings):
    """Only a newly found high flaw posts, listing it alone with the open total."""
    settings.TCHAP_ROOM_ID_SECURITY = "!security:example.org"

    with patch("envergo.utils.tchap.send") as send:
        run_scan([LOW_FLAW])
        assert not send.called

        run_scan([LOW_FLAW, HIGH_FLAW])

    room_id, message = send.call_args.args
    assert send.call_count == 1
    assert room_id == "!security:example.org"
    assert HIGH_FLAW.id in message
    assert LOW_FLAW.id not in message
    assert "Vulnérabilités ouvertes au total : 2" in message


def test_alert_links_to_dashboard(settings):
    """The alert links to the dashboard on the haie domain."""
    settings.ENVERGO_HAIE_DOMAIN = "haie.example.org"

    with patch("envergo.utils.tchap.send") as send:
        run_scan([HIGH_FLAW])

    _room_id, message = send.call_args.args
    assert "https://haie.example.org/" in message
    assert "/security/vulnerability/" in message


def test_dismissal_lasts_until_the_version_changes():
    """The scan keeps a dismissal on its row. A new version of the library needs a new review."""
    run_scan([KNOWN_FLAW])
    row = Vulnerability.objects.get()
    row.dismiss(DismissalReason.RISK_ACCEPTED, "No fix exists.", UserFactory())

    run_scan([KNOWN_FLAW])
    assert Vulnerability.objects.get().is_dismissed

    upgraded_component = replace(COMPONENT, version="1.1.0")
    run_scan([KNOWN_FLAW], component=upgraded_component)
    assert not Vulnerability.objects.get().is_dismissed


def test_alert_counts_only_open_vulnerabilities():
    """Dismissed vulnerabilities are left out of the alert's open total."""
    run_scan([LOW_FLAW])
    Vulnerability.objects.get().dismiss(
        DismissalReason.RISK_ACCEPTED, "No fix.", UserFactory()
    )

    with patch("envergo.utils.tchap.send") as send:
        run_scan([LOW_FLAW, HIGH_FLAW])

    _room_id, message = send.call_args.args
    assert "Vulnérabilités ouvertes au total : 1" in message
