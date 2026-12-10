import pytest
from django.core.exceptions import ValidationError

from envergo.moulinette.compensation_coefficients import (
    validate_compensation_coefficients,
)

COEFFICIENTS = {
    "X_densite": 60,
    "R1_buissonnante_HD": 1.5,
    "R2_buissonnante_LD": 1.5,
    "R3_arbustive_HD": 1.5,
    "R4_arbustive_LD": 1.5,
    "R5_arboree_HD": 2,
    "R6_arboree_LD": 2.5,
}


def test_complete_coefficients_are_valid():
    """A threshold and six numeric coefficients are valid."""
    validate_compensation_coefficients(COEFFICIENTS)


@pytest.mark.parametrize(
    "coefficients,message",
    (
        pytest.param(
            [1.5, 2],
            "Les coefficients doivent former un objet JSON.",
            id="not_an_object",
        ),
        pytest.param(
            {
                key: value
                for key, value in COEFFICIENTS.items()
                if key != "R6_arboree_LD"
            },
            "Clés manquantes : R6_arboree_LD.",
            id="missing_key",
        ),
        pytest.param(
            {**COEFFICIENTS, "R7_arboree_HD": 2},
            "Clés inconnues : R7_arboree_HD.",
            id="unknown_key",
        ),
        pytest.param(
            {**COEFFICIENTS, "X_densite": "60"},
            "Valeurs non numériques : X_densite.",
            id="string_value",
        ),
        pytest.param(
            {**COEFFICIENTS, "R1_buissonnante_HD": True},
            "Valeurs non numériques : R1_buissonnante_HD.",
            id="boolean_value",
        ),
    ),
)
def test_invalid_coefficients_are_rejected(coefficients, message):
    """Every coefficient must be present, known and numeric."""
    with pytest.raises(ValidationError) as exc_info:
        validate_compensation_coefficients(coefficients)

    assert exc_info.value.messages == [message]
