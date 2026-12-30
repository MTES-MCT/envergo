from django.db import migrations, models

import envergo.petitions.models


class Migration(migrations.Migration):

    dependencies = [
        ("petitions", "0071_extend_invitation_tokens_validity"),
    ]

    operations = [
        migrations.AlterField(
            model_name="invitationtoken",
            name="valid_until",
            field=models.DateTimeField(
                default=envergo.petitions.models.two_months_from_now,
                help_text="Date d'expiration du jeton",
                verbose_name="Valide jusqu'au",
            ),
        ),
    ]
