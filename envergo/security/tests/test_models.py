from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone

from envergo.security.models import DismissalReason, Vulnerability
from envergo.security.tests.factories import VulnerabilityFactory
from envergo.users.tests.factories import UserFactory


@pytest.mark.parametrize(
    "days_open, expected_age",
    [(2, "recent"), (3, "aging"), (7, "aging"), (8, "overdue")],
)
def test_open_age_escalates_with_time(days_open, expected_age):
    """The age tag turns overdue only past seven full days."""
    detected_at = timezone.now() - timedelta(days=days_open)
    vulnerability = Vulnerability(detected_at=detected_at)

    assert vulnerability.open_age == expected_age


@pytest.mark.django_db
def test_dismissal_records_the_review():
    """A dismissal keeps its reason, justification, author and date."""
    vulnerability = VulnerabilityFactory()
    reviewer = UserFactory()

    vulnerability.dismiss(
        DismissalReason.VULNERABLE_CODE_NOT_PRESENT, " Not built. ", reviewer
    )

    vulnerability.refresh_from_db()
    assert vulnerability.is_dismissed
    assert vulnerability.dismissal_reason == DismissalReason.VULNERABLE_CODE_NOT_PRESENT
    assert vulnerability.dismissal_justification == "Not built."
    assert vulnerability.dismissed_by == reviewer


@pytest.mark.django_db
def test_dismissal_needs_a_justification():
    """A blank justification is refused, and the row stays open."""
    vulnerability = VulnerabilityFactory()

    with pytest.raises(ValueError):
        vulnerability.dismiss(DismissalReason.RISK_ACCEPTED, "  ", UserFactory())

    vulnerability.refresh_from_db()
    assert not vulnerability.is_dismissed


@pytest.mark.django_db
def test_database_refuses_an_incomplete_dismissal():
    """A dismissal date without a reason and justification cannot be stored."""
    with pytest.raises(IntegrityError):
        VulnerabilityFactory(dismissed_at=timezone.now())
