from django.db import migrations


def copy_compensation_coefficients(apps, schema_editor):
    """Copy régime unique coefficients to the new fields.

    A zoned department gets the highest value of each coefficient across its
    zones. Each of its config areas gets the coefficients of the zone its map
    was cut from.
    """
    ConfigHaie = apps.get_model("moulinette", "ConfigHaie")
    # Other configs may hold stale settings in an older format, never read.
    configs = ConfigHaie.objects.filter(
        single_procedure=True,
        single_procedure_settings__has_key="coeff_compensation",
    )

    for config in configs:
        coefficients_by_zone_id = config.single_procedure_settings["coeff_compensation"]
        if config.has_ru_zonage:
            all_coefficients = coefficients_by_zone_id.values()
            config.compensation_coefficients = highest_coefficients(all_coefficients)
            copy_area_coefficients(apps, config, coefficients_by_zone_id)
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


def copy_area_coefficients(apps, config, coefficients_by_zone_id):
    """Give each area of the config the coefficients of its map's zone.

    The map's zones name their zonage zone in ``identifiant_zone``. Areas whose
    map names none, such as prohibition period areas, are left untouched.
    """
    ConfigHaieArea = apps.get_model("moulinette", "ConfigHaieArea")
    areas = ConfigHaieArea.objects.filter(config=config)

    for area in areas:
        zone_id = map_zone_id(apps, area.map_id)
        if zone_id is None:
            continue

        if zone_id not in coefficients_by_zone_id:
            message = f"Aucun coefficient pour la zone « {zone_id} » de la carte {area.map_id}."
            raise ValueError(message)

        area.compensation_coefficients = coefficients_by_zone_id[zone_id]
        area.save(update_fields=["compensation_coefficients"])


def map_zone_id(apps, map_id):
    """The zonage zone a map was cut from, or None when its zones name none."""
    Zone = apps.get_model("geodata", "Zone")
    zone_ids = set(
        Zone.objects.filter(map_id=map_id, attributes__has_key="identifiant_zone")
        .order_by()
        .values_list("attributes__identifiant_zone", flat=True)
        .distinct()
    )

    if len(zone_ids) > 1:
        message = f"La carte {map_id} mélange plusieurs zones : {sorted(zone_ids)}."
        raise ValueError(message)

    zone_id = None
    if zone_ids:
        zone_id = zone_ids.pop()
    return zone_id


class Migration(migrations.Migration):

    dependencies = [
        ("geodata", "0037_merge_20261204_1010"),
        ("moulinette", "0150_compensation_coefficients"),
    ]

    operations = [
        migrations.RunPython(copy_compensation_coefficients, migrations.RunPython.noop),
    ]
