from django import forms
from django.contrib import admin

from envergo.security.inventory import UNMONITORED_COMPONENTS, read_components
from envergo.security.models import Vulnerability

REASON_HELP = "Choisir un motif écarte la vulnérabilité. Vider le motif la rouvre."
JUSTIFICATION_HELP = (
    "Obligatoire avec un motif : pourquoi aucune correction n'est nécessaire."
)


class DismissalForm(forms.ModelForm):
    """Dismiss a vulnerability with a reason, or reopen it by emptying the reason."""

    class Meta:
        model = Vulnerability
        fields = ["dismissal_reason", "dismissal_justification"]
        help_texts = {
            "dismissal_reason": REASON_HELP,
            "dismissal_justification": JUSTIFICATION_HELP,
        }

    def clean(self):
        """Require a justification with every reason."""
        cleaned_data = super().clean()
        reason = cleaned_data.get("dismissal_reason")
        justification = cleaned_data.get("dismissal_justification", "").strip()
        if reason and not justification:
            message = "Justifiez pourquoi aucune correction n'est nécessaire."
            self.add_error("dismissal_justification", message)
        return cleaned_data


@admin.register(Vulnerability)
class VulnerabilityAdmin(admin.ModelAdmin):
    """Show the vulnerabilities as a dashboard, where a review can dismiss one."""

    change_list_template = "admin/security/vulnerability/dashboard.html"
    form = DismissalForm
    fields = [
        "component_name",
        "component_version",
        "ecosystem",
        "vulnerability_id",
        "summary",
        "severity",
        "fixed_versions",
        "detected_at",
        "dismissal_reason",
        "dismissal_justification",
        "dismissed_by",
        "dismissed_at",
    ]
    # Only the scan writes the findings. A review writes the dismissal.
    readonly_fields = [
        "component_name",
        "component_version",
        "ecosystem",
        "vulnerability_id",
        "summary",
        "severity",
        "fixed_versions",
        "detected_at",
        "dismissed_by",
        "dismissed_at",
    ]

    def has_add_permission(self, request):
        """Forbid adding rows: only the scan creates them."""
        return False

    def has_delete_permission(self, request, obj=None):
        """Forbid deleting rows: only the scan deletes them."""
        return False

    def save_model(self, request, obj, form, change):
        """Record the dismissal as the current user's review, or reopen the row."""
        reason = form.cleaned_data["dismissal_reason"]
        if reason:
            justification = form.cleaned_data["dismissal_justification"]
            obj.dismiss(reason, justification, request.user)
        else:
            obj.reopen()

    def changelist_view(self, request, extra_context=None):
        """Add the dashboard's data to the admin's list page."""
        vulnerabilities = Vulnerability.objects.order_by(
            "severity", "component_name", "vulnerability_id"
        )
        open_vulnerabilities = vulnerabilities.open()
        vulnerable_components = {
            vulnerability.component for vulnerability in open_vulnerabilities
        }
        reported_components = {
            vulnerability.component for vulnerability in vulnerabilities
        }
        components = read_components()
        other_components = [c for c in components if c not in reported_components]

        context = {
            **(extra_context or {}),
            "title": "Sécurité des dépendances",
            "vulnerabilities": open_vulnerabilities,
            "dismissed_vulnerabilities": vulnerabilities.dismissed(),
            "vulnerable_components": vulnerable_components,
            "other_components": other_components,
            "unmonitored_components": UNMONITORED_COMPONENTS,
            "can_dismiss": self.has_change_permission(request),
        }
        return super().changelist_view(request, context)
