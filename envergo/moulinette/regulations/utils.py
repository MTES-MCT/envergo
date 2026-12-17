import logging

from envergo.hedges.models import HedgeTypeBase, HedgeTypeFactory
from envergo.moulinette.compensation_coefficients import (
    COEFF_KEY,
    DENSITY_THRESHOLD_KEY,
)
from envergo.moulinette.config_areas import HedgeSettings
from envergo.utils.fields import get_human_readable_value

logger = logging.getLogger(__name__)

# Missing types (degradee, alignement) have no RU coefficient.
HEDGE_TYPE_TO_COEFF_CATEGORY = {
    "buissonnante": "buissonnante",
    "arbustive": "arbustive",
    "mixte": "arboree",
}


def resolve_coeff_category(hedge_type):
    """Return the RU coefficient category of a hedge type.

    Raises ValueError when the type has none.
    """
    try:
        return HEDGE_TYPE_TO_COEFF_CATEGORY[hedge_type]
    except KeyError:
        raise ValueError(
            f"Type de haie « {hedge_type} » invalide pour le régime unique : "
            "le calcul du coefficient de compensation n'est défini que pour "
            "les haies buissonnantes, arbustives et mixtes."
        )


# Per hedge EP bonus added to the raw RU coefficient.
# Destroying mixte hedges in low-density zones have a higher impact
# for protected species, hence the bigger bonus.
EP_RU_HEDGE_BONUS = {
    ("buissonnante", "HD"): 0.2,
    ("buissonnante", "LD"): 0.2,
    ("arbustive", "HD"): 0.2,
    ("arbustive", "LD"): 0.2,
    ("mixte", "HD"): 0.2,
    ("mixte", "LD"): 0.3,
    ("degradee", "HD"): 0.2,
    ("degradee", "LD"): 0.2,
}


def hedge_record_without_coefficient(hedge):
    """Record of a hedge whose type has no RU coefficient."""
    return {
        "hedge_id": hedge.id,
        "hedge_type": hedge.hedge_type,
        "length": round(hedge.length),
        "coefficients": None,
        "zone_name": None,
        "x_densite": None,
        "high_density": None,
        "raw_coefficient": 0.0,
        "ep_bonus": 0.0,
    }


def compute_hedge_data(hedge, coeff_category, coefficients, zone_name, density_400):
    """Return the coefficient record of one hedge to remove under one coefficient set."""
    x_densite = coefficients.get(DENSITY_THRESHOLD_KEY, 0.0)
    high_density = density_400 >= x_densite
    density_key = "HD" if high_density else "LD"

    raw_coefficient = coefficients.get(COEFF_KEY[(coeff_category, density_key)], 0.0)

    ep_bonus = EP_RU_HEDGE_BONUS.get((hedge.hedge_type, density_key), 0.0)

    return {
        "hedge_id": hedge.id,
        "hedge_type": hedge.hedge_type,
        "length": round(hedge.length),
        "coefficients": coefficients,
        "zone_name": zone_name,
        "x_densite": x_densite,
        "high_density": high_density,
        "raw_coefficient": raw_coefficient,
        "ep_bonus": ep_bonus,
    }


def ensure_ru_hedge_data(moulinette, hedges):
    """Compute the compensation coefficient of each hedge to remove, in the catalog.

    Runs once. Every caller passes the same ``HedgeCategory.ru`` hedges, so the
    first result is valid for all of them.
    """
    if "ru_hedge_data" in moulinette.catalog:
        return

    hedges = hedges.to_remove()
    haies = moulinette.catalog["haies"]
    density_400 = haies.density_around_lines(hedges).get("density_400") or 0.0

    hedge_settings = HedgeSettings(moulinette.config, hedges)
    setting = "compensation_coefficients"
    coefficient_sets_by_hedge = hedge_settings.values_by_hedge(setting)
    department_has_zones = bool(hedge_settings.areas_filling(setting))

    hedge_data = {}
    for hedge in hedges:
        named_coefficient_sets = [
            (coefficients, zone_name_for(area, department_has_zones))
            for coefficients, area in coefficient_sets_by_hedge[hedge.id]
        ]
        hedge_data[hedge.id] = record_with_highest_coefficient(
            hedge, named_coefficient_sets, density_400
        )

    all_coefficients_available = all(
        record["coefficients"] is not None for record in hedge_data.values()
    )

    moulinette.catalog["ru_hedge_data"] = hedge_data
    moulinette.catalog["ru_all_coefficients_available"] = all_coefficients_available


def zone_name_for(area, department_has_zones):
    """Name of the zone a coefficient set applies to, None without zones."""
    name = None
    if area is not None:
        name = area.map.name
    elif department_has_zones:
        name = "Hors zones"
    return name


def record_with_highest_coefficient(hedge, named_coefficient_sets, density_400):
    """The hedge's record under the set giving it the highest raw coefficient.

    `named_coefficient_sets` holds (coefficients, zone name) pairs.

    The EP bonus plays no part in the choice. A hedge of a type without RU
    coefficient has no coefficient available.
    """
    try:
        coeff_category = resolve_coeff_category(hedge.hedge_type)
    except ValueError:
        # This should never happen in an RU department. Log it so Sentry sees it.
        logger.exception(
            "Haie %s de type « %s » classée en régime unique sans coefficient "
            "RU défini : résultat non disponible.",
            hedge.id,
            hedge.hedge_type,
        )
        return hedge_record_without_coefficient(hedge)

    records = [
        compute_hedge_data(hedge, coeff_category, coefficients, zone_name, density_400)
        for coefficients, zone_name in named_coefficient_sets
    ]
    return max(records, key=lambda record: record["raw_coefficient"])


def collect_coefficient_sets(hedge_data):
    """Map the name of each zone the hedges fall in to its coefficient set.

    A department without zones has a single set, under the name None.
    """
    coefficient_sets = {}
    for record in hedge_data.values():
        coefficients = record["coefficients"]
        if coefficients is not None:
            coefficient_sets[record["zone_name"]] = coefficients
    return coefficient_sets


def build_ru_hedge_detail_rows(hedge_data):
    """Return one row of the per-hedge detail table for each coefficient record."""
    # RU labels have no degradee entry. That type can still appear in the RU category.
    ru_types = HedgeTypeFactory.build_from_context(single_procedure=True)

    rows = []
    for hedge_id, record in hedge_data.items():
        ru_label = get_human_readable_value(ru_types.choices, record["hedge_type"])
        base_label = get_human_readable_value(
            HedgeTypeBase.choices, record["hedge_type"]
        )

        rows.append(
            {
                "hedge_id": hedge_id,
                "hedge_type": ru_label or base_label,
                "length": record["length"],
                "zone_name": record["zone_name"],
                "x_densite": record["x_densite"],
                "high_density": record["high_density"],
                "coeff_ru_brut": round(record["raw_coefficient"], 2),
            }
        )
    return rows


def compute_ru_compensation_ratio(hedges, coefficients):
    """Length-weighted average of per-hedge coefficients.

    ``hedges`` must contain only hedges to remove, without alignements.
    """
    total_length = hedges.length
    if not total_length:
        return 0.0

    compensated_length = 0.0
    for hedge in hedges:
        compensated_length += hedge.length * coefficients.get(hedge.id, 0.0)

    return round(compensated_length / total_length, 2)


def evaluator_replantation_coefficient(evaluator):
    """Return the evaluator's R.

    R is the length-weighted average of its effective coefficients.
    It is 0.0 outside the régime unique.
    """
    if not evaluator.moulinette.config.single_procedure:
        return 0.0
    hedges = evaluator.hedges.to_remove()
    return compute_ru_compensation_ratio(hedges, evaluator.effective_coefficients)
