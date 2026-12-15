from django.core.exceptions import ValidationError

# Key of the hedge length per hectare (ml/ha) from which an area counts as high density.
DENSITY_THRESHOLD_KEY = "X_densite"

# Maps (hedge_category, density_level) to the official coefficient key name.
# Coefficient key names follow the numbering of the instruction technique sent to prefects.
COEFF_KEY = {
    ("buissonnante", "HD"): "R1_buissonnante_HD",
    ("buissonnante", "LD"): "R2_buissonnante_LD",
    ("arbustive", "HD"): "R3_arbustive_HD",
    ("arbustive", "LD"): "R4_arbustive_LD",
    ("arboree", "HD"): "R5_arboree_HD",
    ("arboree", "LD"): "R6_arboree_LD",
}

COMPENSATION_COEFFICIENT_KEYS = [DENSITY_THRESHOLD_KEY, *COEFF_KEY.values()]


def validate_compensation_coefficients(coefficients):
    """Reject coefficients other than the density threshold and the six coefficients, as numbers."""
    if not isinstance(coefficients, dict):
        raise ValidationError("Les coefficients doivent former un objet JSON.")

    missing_keys = [
        key for key in COMPENSATION_COEFFICIENT_KEYS if key not in coefficients
    ]
    unknown_keys = [
        key for key in coefficients if key not in COMPENSATION_COEFFICIENT_KEYS
    ]
    non_numeric_keys = [
        key
        for key in COMPENSATION_COEFFICIENT_KEYS
        if key in coefficients and not is_number(coefficients[key])
    ]

    errors = []
    if missing_keys:
        errors.append(f"Clés manquantes : {', '.join(missing_keys)}.")
    if unknown_keys:
        errors.append(f"Clés inconnues : {', '.join(unknown_keys)}.")
    if non_numeric_keys:
        errors.append(f"Valeurs non numériques : {', '.join(non_numeric_keys)}.")
    if errors:
        raise ValidationError(errors)


def is_number(value):
    """Whether a JSON value is a number. JSON booleans load as Python bools, which are ints."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)
