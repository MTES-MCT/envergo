from django.db import migrations


def copy_compensation_coefficients(apps, schema_editor):
    """Copy régime unique coefficients to the new field.

    A zoned department gets the highest value of each coefficient across its
    zones. Its zones become config areas, created in the admin.
    """
    ConfigHaie = apps.get_model("moulinette", "ConfigHaie")
    configs = ConfigHaie.objects.filter(
        single_procedure_settings__has_key="coeff_compensation"
    )

    for config in configs:
        coefficients_by_zone_id = config.single_procedure_settings["coeff_compensation"]
        if config.has_ru_zonage:
            all_coefficients = coefficients_by_zone_id.values()
            config.compensation_coefficients = highest_coefficients(all_coefficients)
        else:
            config.compensation_coefficients = coefficients_by_zone_id["default"]
        config.save(update_fields=["compensation_coefficients"])


def highest_coefficients(coefficient_sets):
    """The highest value of each coefficient across the sets."""
    coefficient_sets = list(coefficient_sets)
    keys = coefficient_sets[0].keys()

    highest = {}
    for key in keys:
        highest[key] = max(coefficients[key] for coefficients in coefficient_sets)
    return highest


class Migration(migrations.Migration):

    dependencies = [
        ("geodata", "0037_merge_20261204_1010"),
        ("moulinette", "0150_compensation_coefficients"),
    ]

    operations = [
        migrations.RunPython(copy_compensation_coefficients, migrations.RunPython.noop),
    ]
