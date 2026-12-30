from datetime import timedelta

from django.db import migrations
from django.db.models import F

# Tokens were created with a 30 days validity, the validity period is 60 days.
VALIDITY = timedelta(days=60)
VALIDITY_EXTENSION = timedelta(days=30)


def extend_pending_tokens_validity(apps, schema_editor):
    """Align the expiration date of unaccepted invitation tokens on the 60 days validity.

    Accepted tokens are left untouched: their expiration date is not used anymore.
    """
    InvitationToken = apps.get_model("petitions", "InvitationToken")
    InvitationToken.objects.filter(user__isnull=True, valid_until__isnull=False).update(
        valid_until=F("valid_until") + VALIDITY_EXTENSION
    )


def set_missing_expiration_dates(apps, schema_editor):
    """Give an expiration date to every token without one, counted from its creation."""
    InvitationToken = apps.get_model("petitions", "InvitationToken")
    InvitationToken.objects.filter(valid_until__isnull=True).update(
        valid_until=F("created_at") + VALIDITY
    )


class Migration(migrations.Migration):

    dependencies = [
        ("petitions", "0070_petitionproject_search_fields"),
    ]

    operations = [
        migrations.RunPython(extend_pending_tokens_validity, migrations.RunPython.noop),
        migrations.RunPython(set_missing_expiration_dates, migrations.RunPython.noop),
    ]
