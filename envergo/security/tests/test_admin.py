from unittest.mock import patch

import pytest
from django.urls import reverse

from envergo.security.inventory import Component, Ecosystem
from envergo.security.models import DismissalReason, Severity
from envergo.security.tests.factories import VulnerabilityFactory
from envergo.users.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

OTHER_COMPONENT = Component("other-package", "2.0.0", Ecosystem.NPM)


def test_dashboard_sorts_by_severity_and_lists_other_components(admin_client, site):
    """The most urgent vulnerability comes first, and clean components are listed apart."""
    low = VulnerabilityFactory(vulnerability_id="GHSA-low", severity=Severity.LOW)
    VulnerabilityFactory(vulnerability_id="GHSA-critical", severity=Severity.CRITICAL)
    inventory = [low.component, OTHER_COMPONENT]

    with patch("envergo.security.admin.read_components", return_value=inventory):
        response = admin_client.get(reverse("admin:security_vulnerability_changelist"))

    vulnerabilities = response.context["vulnerabilities"]
    assert [v.vulnerability_id for v in vulnerabilities] == [
        "GHSA-critical",
        "GHSA-low",
    ]
    assert response.context["other_components"] == [OTHER_COMPONENT]


def change_url(vulnerability):
    """Return the address of a vulnerability's admin page."""
    return reverse("admin:security_vulnerability_change", args=[vulnerability.pk])


def test_dashboard_lists_dismissed_vulnerabilities_apart(admin_client, site):
    """A dismissed finding leaves the open table, and its library is no longer vulnerable."""
    open_row = VulnerabilityFactory(vulnerability_id="GHSA-open")
    dismissed_component = Component("dismissed-package", "1.0.0", Ecosystem.PYPI)
    dismissed_row = VulnerabilityFactory(
        component_name=dismissed_component.name, vulnerability_id="GHSA-dismissed"
    )
    dismissed_row.dismiss(DismissalReason.RISK_ACCEPTED, "No fix.", UserFactory())
    inventory = [open_row.component, dismissed_component]

    with patch("envergo.security.admin.read_components", return_value=inventory):
        response = admin_client.get(reverse("admin:security_vulnerability_changelist"))

    assert list(response.context["vulnerabilities"]) == [open_row]
    assert list(response.context["dismissed_vulnerabilities"]) == [dismissed_row]
    assert response.context["vulnerable_components"] == {open_row.component}
    assert response.context["other_components"] == []


def test_admin_page_dismisses_as_the_current_user(admin_client, admin_user):
    """Saving a reason and a justification records the reviewer's dismissal."""
    vulnerability = VulnerabilityFactory()

    admin_client.post(
        change_url(vulnerability),
        {
            "dismissal_reason": DismissalReason.VULNERABLE_CODE_NOT_IN_EXECUTE_PATH,
            "dismissal_justification": "We never call this API.",
        },
    )

    vulnerability.refresh_from_db()
    assert vulnerability.is_dismissed
    assert vulnerability.dismissed_by == admin_user


def test_admin_page_requires_a_justification(admin_client):
    """A reason without a justification is refused, and the row stays open."""
    vulnerability = VulnerabilityFactory()

    response = admin_client.post(
        change_url(vulnerability),
        {
            "dismissal_reason": DismissalReason.RISK_ACCEPTED,
            "dismissal_justification": " ",
        },
    )

    assert response.context["adminform"].form.errors["dismissal_justification"]
    vulnerability.refresh_from_db()
    assert not vulnerability.is_dismissed


def test_admin_page_reopens_when_the_reason_is_emptied(admin_client):
    """Emptying the reason cancels the dismissal."""
    vulnerability = VulnerabilityFactory()
    vulnerability.dismiss(DismissalReason.RISK_ACCEPTED, "No fix.", UserFactory())

    admin_client.post(
        change_url(vulnerability),
        {"dismissal_reason": "", "dismissal_justification": "No fix."},
    )

    vulnerability.refresh_from_db()
    assert not vulnerability.is_dismissed
    assert vulnerability.dismissal_justification == ""
