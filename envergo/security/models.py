from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from envergo.security.inventory import Component, Ecosystem


class Severity(models.IntegerChoices):
    """How urgent a vulnerability is. Lower values are more urgent.

    An unrated flaw ranks above moderate ones: having no rating does not make it minor.
    The labels also name the dashboard's CSS classes.
    """

    MALICIOUS = 0, "malicious"
    CRITICAL = 1, "critical"
    HIGH = 2, "high"
    UNKNOWN = 3, "unknown"
    MODERATE = 4, "moderate"
    LOW = 5, "low"


class DismissalReason(models.TextChoices):
    """Why a review found that a vulnerability needs no fix.

    All but the accepted risk are VEX's "not affected" justifications.
    """

    COMPONENT_NOT_PRESENT = "component_not_present", "Composant absent"
    VULNERABLE_CODE_NOT_PRESENT = (
        "vulnerable_code_not_present",
        "Code vulnérable absent",
    )
    VULNERABLE_CODE_NOT_IN_EXECUTE_PATH = (
        "vulnerable_code_not_in_execute_path",
        "Code vulnérable jamais exécuté",
    )
    VULNERABLE_CODE_CANNOT_BE_CONTROLLED_BY_ADVERSARY = (
        "vulnerable_code_cannot_be_controlled_by_adversary",
        "Code vulnérable hors de portée d'un attaquant",
    )
    INLINE_MITIGATIONS_ALREADY_EXIST = (
        "inline_mitigations_already_exist",
        "Protection déjà en place",
    )
    RISK_ACCEPTED = "risk_accepted", "Risque accepté"


# A new vulnerability this severe or worse alerts the security Tchap room.
ALERT_SEVERITY = Severity.HIGH


# Days a vulnerability can stay open before its age tag escalates.
OPEN_DAYS_AGING = 3
OPEN_DAYS_OVERDUE = 7


DISMISSAL_FIELDS = [
    "dismissal_reason",
    "dismissal_justification",
    "dismissed_by",
    "dismissed_at",
]


class VulnerabilityQuerySet(models.QuerySet):
    """Vulnerabilities, split by whether a review dismissed them."""

    def open(self):
        """Keep the vulnerabilities still waiting for a fix or a review."""
        return self.filter(dismissed_at__isnull=True)

    def dismissed(self):
        """Keep the vulnerabilities a review found need no fix."""
        return self.filter(dismissed_at__isnull=False)


class Vulnerability(models.Model):
    """A known flaw currently affecting a library at the version we run."""

    component_name = models.CharField(_("Component"), max_length=255)
    component_version = models.CharField(_("Version"), max_length=64)
    ecosystem = models.CharField(_("Ecosystem"), max_length=32)
    vulnerability_id = models.CharField(_("Identifier"), max_length=64)
    summary = models.TextField(_("Summary"), blank=True)
    severity = models.PositiveSmallIntegerField(_("Severity"), choices=Severity.choices)
    fixed_versions = models.JSONField(_("Fixed in"), default=list, blank=True)
    detected_at = models.DateTimeField(_("Detected at"), default=timezone.now)

    # A dismissal lasts while the scan keeps finding this row. A new version of the
    # component gives a new row, which needs a new review.
    dismissal_reason = models.CharField(
        _("Dismissal reason"),
        max_length=64,
        choices=DismissalReason.choices,
        blank=True,
    )
    dismissal_justification = models.TextField(_("Dismissal justification"), blank=True)
    dismissed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Dismissed by"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    dismissed_at = models.DateTimeField(_("Dismissed at"), null=True, blank=True)

    objects = VulnerabilityQuerySet.as_manager()

    class Meta:
        verbose_name = _("Vulnerability")
        verbose_name_plural = _("Vulnerabilities")
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "component_name",
                    "component_version",
                    "ecosystem",
                    "vulnerability_id",
                ],
                name="unique_vulnerability",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        dismissed_at__isnull=True,
                        dismissal_reason="",
                        dismissal_justification="",
                    )
                    | (
                        Q(dismissed_at__isnull=False)
                        & ~Q(dismissal_reason="")
                        & ~Q(dismissal_justification="")
                    )
                ),
                name="dismissal_is_complete",
            ),
        ]

    @property
    def is_dismissed(self):
        """Tell whether a review found that this vulnerability needs no fix."""
        return self.dismissed_at is not None

    def dismiss(self, reason, justification, user):
        """Record a review that found no fix needed. Raises on a blank justification."""
        justification = justification.strip()
        if not justification:
            raise ValueError("A dismissal needs a justification.")

        self.dismissal_reason = reason
        self.dismissal_justification = justification
        self.dismissed_by = user
        self.dismissed_at = timezone.now()
        self.save(update_fields=DISMISSAL_FIELDS)

    def reopen(self):
        """Cancel a dismissal, so the vulnerability waits for a fix again."""
        self.dismissal_reason = ""
        self.dismissal_justification = ""
        self.dismissed_by = None
        self.dismissed_at = None
        self.save(update_fields=DISMISSAL_FIELDS)

    @property
    def needs_alert(self):
        """Tell whether this vulnerability, once found, calls for immediate action."""
        return self.severity <= ALERT_SEVERITY

    @property
    def open_days(self):
        """Return how many full days have passed since the first detection."""
        return (timezone.now() - self.detected_at).days

    @property
    def open_age(self):
        """Return how late the fix is: "recent", "aging" or "overdue"."""
        if self.open_days > OPEN_DAYS_OVERDUE:
            age = "overdue"
        elif self.open_days >= OPEN_DAYS_AGING:
            age = "aging"
        else:
            age = "recent"
        return age

    @property
    def osv_url(self):
        """Return the address of this vulnerability's page on OSV.dev."""
        return f"https://osv.dev/vulnerability/{self.vulnerability_id}"

    @property
    def component(self):
        """Return the library this vulnerability affects."""
        ecosystem = Ecosystem(self.ecosystem)
        return Component(self.component_name, self.component_version, ecosystem)

    def __str__(self):
        return (
            f"{self.vulnerability_id} on {self.component_name} {self.component_version}"
        )
