"""Régime unique haie — criterion evaluator.

Determines whether a hedge project falls under the régime unique
(single procedure) and whether it is soumis or non concerné.
"""

from abc import ABC

from django import forms
from django.utils.safestring import mark_safe

from envergo.evaluations.models import RESULTS
from envergo.hedges.models import HedgeCategory
from envergo.hedges.regulations import (
    PlantationConditionMixin,
    RUMinLengthCondition,
    RUQualityCondition,
    SafetyCondition,
)
from envergo.moulinette.regulations import (
    HaieCriterionEvaluator,
    HaieRegulationEvaluator,
    HedgeDensityMixin,
)
from envergo.moulinette.regulations.utils import (
    ensure_ru_hedge_data,
    evaluator_replantation_coefficient,
)

URGENCE_MOTIFS = ("securite", "chemin_acces", "autre")


class RegimeUniqueHaieForm(forms.Form):
    """Complementary question about emergency works.

    Shown only when the motif suggests a possible emergency situation
    and the department is under the régime unique.
    """

    urgence = forms.ChoiceField(
        label=mark_safe(
            "Les travaux répondent-ils à une situation d’urgence ?"
            '<span class="fr-hint-text">Au sens du '
            '<a href="https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000051372219" '
            'target="_blank" rel="noopener">'
            "3° de l'art. L412-26 du code de l'environnement</a> : "
            "assurer la sécurité du public, l'intégrité des réseaux et infrastructures "
            "ou une obligation légale ou réglementaire.</span>"
        ),
        widget=forms.RadioSelect,
        choices=(
            ("non", "Non"),
            (
                "oui",
                mark_safe(
                    "Oui, ce sont des travaux d'urgence au sens de la réglementation"
                    '<span class="fr-hint-text">Des pièces justificatives vous seront demandées.</span>'
                ),
            ),
        ),
        required=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        data = self.data if self.data else self.initial
        motif = data.get("motif")
        if motif not in URGENCE_MOTIFS:
            self.fields = {}


class RegimeUniqueHaieRegulation(HaieRegulationEvaluator):
    """Regulation-level evaluator for the régime unique haie procedure."""

    choice_label = "Haie > Régime unique"

    PROCEDURE_TYPE_MATRIX = {
        "soumis": "declaration",
        "non_concerne": "declaration",
    }


class RegimeUniqueHaieRu(
    PlantationConditionMixin, HedgeDensityMixin, HaieCriterionEvaluator
):
    """Criterion evaluator for the régime unique haie procedure.

    Determines whether a hedge project falls under the régime unique
    (single procedure) or droit constant, and whether it is soumis or
    non concerné based on hedge types.
    """

    choice_label = "Régime unique haie > Régime unique haie"
    base_slug = "regime_unique_haie"
    form_class = RegimeUniqueHaieForm
    plantation_conditions = [RUMinLengthCondition, RUQualityCondition, SafetyCondition]
    category = HedgeCategory.ru

    RESULT_MATRIX = {
        "non_disponible": RESULTS.non_disponible,
        "non_concerne": RESULTS.non_concerne,
        "soumis": RESULTS.soumis,
    }

    CODE_MATRIX = {
        ("regime_unique", "all_coefficients_available"): "soumis",
        ("regime_unique", "coefficient_missing"): "non_disponible",
        ("droit_constant", "all_coefficients_available"): "non_active",
        ("droit_constant", "coefficient_missing"): "non_active",
    }

    def get_result_data(self):
        regime_unique = self.moulinette.config.single_procedure

        procedure_mode = "regime_unique" if regime_unique else "droit_constant"

        coefficients_availability = (
            "all_coefficients_available"
            if self.catalog.get("ru_all_coefficients_available", False)
            else "coefficient_missing"
        )

        return procedure_mode, coefficients_availability

    def get_form_class(self):
        """Only expose the emergency form when single_procedure is active."""
        if not self.moulinette.config.single_procedure:
            return None
        return self.form_class

    def get_catalog_data(self):
        """Inject density and coefficient data when in régime unique."""
        catalog = super().get_catalog_data()
        if self.moulinette.config.single_procedure:
            catalog.update(self.get_density_catalog_data())
            ensure_ru_hedge_data(self.moulinette, self.hedges)
        return catalog

    @property
    def effective_coefficients(self):
        """Raw per-hedge compensation coefficients."""
        hedge_data = self.catalog.get("ru_hedge_data", {})
        return {h: rec["raw_coefficient"] for h, rec in hedge_data.items()}

    def get_replantation_coefficient(self):
        """Return the RU compensation ratio for replantation requirements."""
        return evaluator_replantation_coefficient(self)


class RegimeUniqueHaieNonConcerneBase(HaieCriterionEvaluator, ABC):
    """Base for the categories the régime unique procedure never applies to.

    The result is always "non_concerne".
    """

    choice_label = "Régime unique haie > Régime unique haie"
    base_slug = "regime_unique_haie"

    def evaluate(self):
        self._result_code, self._result = RESULTS.non_concerne, RESULTS.non_concerne


class RegimeUniqueHaieHru(RegimeUniqueHaieNonConcerneBase):
    """Criterion evaluator for hedges outside the régime unique (HRU category)."""

    category = HedgeCategory.hru


class RegimeUniqueHaieL3503(RegimeUniqueHaieNonConcerneBase):
    """Criterion evaluator for L350-3 roadside tree alignments."""

    category = HedgeCategory.l350_3
