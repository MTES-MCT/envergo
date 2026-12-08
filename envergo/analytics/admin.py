from django import forms
from django.contrib import admin
from django.utils.html import format_html

from envergo.analytics.models import CSPReport, Event
from envergo.utils.widgets import JSONWidget


class EventAdminForm(forms.ModelForm):
    class Meta:
        widgets = {
            "metadata": JSONWidget(attrs={"rows": 20, "cols": 80}),
        }


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ["category", "event", "session_key", "date_created", "site", "url"]
    search_fields = ["category", "event", "session_key"]
    form = EventAdminForm

    @admin.display(description="URL (extrait des métadonnées)")
    def url(self, obj):
        """The metadata url, clickable only when it is http(s)."""
        metadata = obj.metadata if isinstance(obj.metadata, dict) else {}
        url = metadata.get("url")
        if not isinstance(url, str) or not url:
            return ""
        if url.startswith(("http://", "https://")):
            return format_html(
                '<a href="{}" target="_blank" rel="noopener">{}</a>', url, url
            )
        return url


@admin.register(CSPReport)
class CSPReportAdmin(admin.ModelAdmin):
    list_display = ["date_created", "site", "directive_col", "blocked_uri"]

    @admin.display(description="Directive")
    def directive_col(self, obj):
        return obj.content["csp-report"]["violated-directive"]

    @admin.display(description="Uri")
    def blocked_uri(self, obj):
        return obj.content["csp-report"]["blocked-uri"]
