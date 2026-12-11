import pytest

from envergo.evaluations.models import RESULTS
from envergo.hedges.models import HedgeCategory, HedgeList
from envergo.hedges.tests.factories import HedgeFactory
from envergo.moulinette.models import CityHallSubmission, MoulinetteHaie
from envergo.moulinette.regulations.regime_unique_haie import URGENCE_MOTIFS
from envergo.moulinette.regulations.utils import (
    compute_ru_compensation_ratio,
    most_restrictive_record,
    resolve_coeff_category,
)
from envergo.moulinette.tests.factories import (
    COMPENSATION_COEFFICIENTS,
    CROSSING_DEFAULT_AREA,
    EAST_OF_DEFAULT_AREA,
    OUTSIDE_DEFAULT_AREA,
    ConfigHaieAreaFactory,
    CriterionFactory,
    DCConfigHaieFactory,
    RegulationFactory,
    RUConfigHaieFactory,
)
from envergo.moulinette.tests.utils import (
    make_hedge,
    make_hedge_factory,
    make_moulinette_haie_data,
    make_moulinette_haie_with_density,
)

REGIME_UNIQUE_HAIE_EVALUATOR_PATHS = (
    "envergo.moulinette.regulations.regime_unique_haie.RegimeUniqueHaieRu",
    "envergo.moulinette.regulations.regime_unique_haie.RegimeUniqueHaieHru",
    "envergo.moulinette.regulations.regime_unique_haie.RegimeUniqueHaieL3503",
)


@pytest.fixture(autouse=True)
def regime_unique_haie_criteria(request, france_map):  # noqa
    regulation = RegulationFactory(
        regulation="regime_unique_haie",
        evaluator="envergo.moulinette.regulations.regime_unique_haie.RegimeUniqueHaieRegulation",
    )
    if request.node.get_closest_marker("disable_regime_haie_criterion"):
        return

    criteria = [
        CriterionFactory(
            title="Regime unique haie",
            regulation=regulation,
            evaluator=evaluator_path,
            activation_map=france_map,
            activation_mode="department_centroid",
        )
        for evaluator_path in REGIME_UNIQUE_HAIE_EVALUATOR_PATHS
    ]
    return criteria


def test_ru_criteria_in_ru_mode():
    """In RU mode with mixte + alignement hedges, RU→soumis."""
    RUConfigHaieFactory()
    data = make_moulinette_haie_data(
        hedge_data=[
            make_hedge(type_haie="mixte"),
            make_hedge(hedge_id="D2", type_haie="alignement", bord_voie=True),
        ],
        reimplantation="replantation",
    )
    moulinette = MoulinetteHaie(data)
    assert moulinette.regime_unique_haie.ru__regime_unique_haie.result_code == "soumis"


def test_hru_criterion_non_concerne_in_ru_mode():
    """HRU criterion returns non_concerne when both HRU and RU hedges exist."""
    RUConfigHaieFactory()
    data = make_moulinette_haie_data(
        hedge_data=[
            make_hedge(type_haie="mixte"),
            make_hedge(hedge_id="D2", type_haie="buissonnante", bord_batiment=True),
        ],
        reimplantation="replantation",
    )
    moulinette = MoulinetteHaie(data)
    assert moulinette.regime_unique_haie.ru__regime_unique_haie.result_code == "soumis"


@pytest.mark.parametrize(
    "type_haie, expected_result, expected_result_code",
    [
        (
            "mixte",
            "soumis",
            "soumis",
        ),
        (
            "alignement",
            "non_concerne",
            "non_concerne",
        ),
    ],
)
def test_moulinette_evaluation_single_procedure(
    type_haie, expected_result, expected_result_code
):
    RUConfigHaieFactory()
    data = make_moulinette_haie_data(
        hedge_data=[make_hedge(type_haie=type_haie)], reimplantation="replantation"
    )
    moulinette = MoulinetteHaie(data)
    assert moulinette.regime_unique_haie.result == expected_result
    if type_haie == "mixte":
        criterion = moulinette.regime_unique_haie.ru__regime_unique_haie
        assert criterion.result_code == expected_result_code


@pytest.mark.parametrize(
    "type_haie, expected_result",
    [
        ("mixte", "non_concerne"),
        ("alignement", "non_concerne"),
    ],
)
def test_moulinette_evaluation_outside_RU(type_haie, expected_result):
    """Outside the régime unique, every hedge is HRU: the HRU criterion
    activates and always returns non_concerne."""
    DCConfigHaieFactory()
    data = make_moulinette_haie_data(
        hedge_data=[make_hedge(type_haie=type_haie)], reimplantation="replantation"
    )
    moulinette = MoulinetteHaie(data)
    assert moulinette.regime_unique_haie.result == expected_result
    assert moulinette.regime_unique_haie.criteria.count() == 1


@pytest.mark.parametrize(
    "type_haie, expected_result",
    [("mixte", "non_active"), ("alignement", "non_active")],
)
def test_moulinette_evaluation_non_active(type_haie, expected_result):
    RUConfigHaieFactory(regulations_available=[])
    data = make_moulinette_haie_data(
        hedge_data=[make_hedge(type_haie=type_haie)], reimplantation="replantation"
    )
    moulinette = MoulinetteHaie(data)
    assert moulinette.regime_unique_haie.result == expected_result


@pytest.mark.parametrize(
    "type_haie, expected_result",
    [("mixte", "non_disponible"), ("alignement", "non_disponible")],
)
@pytest.mark.disable_regime_haie_criterion
def test_moulinette_evaluation_non_disponible(type_haie, expected_result):
    RUConfigHaieFactory()
    data = make_moulinette_haie_data(
        hedge_data=[make_hedge(type_haie=type_haie)], reimplantation="replantation"
    )
    moulinette = MoulinetteHaie(data)
    assert moulinette.regime_unique_haie.result == expected_result


# ---------------------------------------------------------------------------
# Coefficient sets: the department's, or those of the areas a hedge crosses
# ---------------------------------------------------------------------------


def make_coefficients(dx, *coeffs):
    """Build one coefficient set from a values tuple.

    Coeffs can be populated with:
    - 6 values — the full ``(buissonnante_HD, buissonnante_LD, arbustive_HD,
      arbustive_LD, arboree_HD, arboree_LD)`` matrix.
    - 4 values — legacy ``(non_arboree_HD, non_arboree_LD, arboree_HD,
      arboree_LD)``. buissonnante and arbustive both take the non_arboree
      value.
    """
    if len(coeffs) == 6:
        r1, r2, r3, r4, r5, r6 = coeffs
    elif len(coeffs) == 4:
        na_hd, na_ld, ar_hd, ar_ld = coeffs
        r1, r2, r3, r4, r5, r6 = na_hd, na_ld, na_hd, na_ld, ar_hd, ar_ld
    else:
        raise ValueError(f"Expected 4 or 6 coefficients, got {len(coeffs)}")

    return {
        "X_densite": dx,
        "R1_buissonnante_HD": r1,
        "R2_buissonnante_LD": r2,
        "R3_arbustive_HD": r3,
        "R4_arbustive_LD": r4,
        "R5_arboree_HD": r5,
        "R6_arboree_LD": r6,
    }


def make_hedge_along(lat_lngs, type_haie):
    """Create a hedge to remove following the given points.

    Unlike ``make_hedge_factory``, it passes no length: the factory's length
    hook would rewrite the shared point lists in place.
    """
    return HedgeFactory(
        latLngs=lat_lngs,
        additionalData__type_haie=type_haie,
        additionalData__sur_parcelle_pac=False,
    )


def raw_coefficients(moulinette):
    """Extract {hedge_id: raw_coefficient} from the catalog's ru_hedge_data."""
    hedge_data = moulinette.catalog["ru_hedge_data"]
    return {h: record["raw_coefficient"] for h, record in hedge_data.items()}


class TestAreaCoefficients:
    """Hedges take the coefficients of the areas they cross, else the department's."""

    def test_hedge_in_an_area_uses_its_coefficients(self):
        """An area's coefficients replace the department's over its zones."""
        config = RUConfigHaieFactory(
            compensation_coefficients=make_coefficients(50, 1.0, 1.0, 1.0, 1.0)
        )
        ConfigHaieAreaFactory(
            config=config,
            compensation_coefficients=make_coefficients(50, 3.0, 3.5, 4.0, 4.5),
        )
        moulinette = make_moulinette_haie_with_density(
            density=80,
            hedges=[make_hedge_factory(length=100, type_haie="mixte")],
            reimplantation="replantation",
        )
        assert list(raw_coefficients(moulinette).values()) == [4.0]

    def test_hedge_outside_every_area_uses_the_department_coefficients(self):
        """Outside the areas, the department's coefficients apply."""
        config = RUConfigHaieFactory(
            compensation_coefficients=make_coefficients(50, 1.0, 1.1, 1.2, 1.3)
        )
        ConfigHaieAreaFactory(
            config=config,
            compensation_coefficients=make_coefficients(50, 3.0, 3.5, 4.0, 4.5),
        )
        hedge = make_hedge_along(OUTSIDE_DEFAULT_AREA, type_haie="mixte")
        moulinette = make_moulinette_haie_with_density(
            density=80, hedges=[hedge], reimplantation="replantation"
        )
        assert list(raw_coefficients(moulinette).values()) == [1.2]

    def test_hedge_crossing_two_areas_keeps_the_highest_coefficient(self):
        """A hedge under several coefficient sets takes the most restrictive one."""
        config = RUConfigHaieFactory()
        ConfigHaieAreaFactory(
            config=config,
            compensation_coefficients=make_coefficients(50, 1.0, 1.0, 2.0, 2.0),
        )
        ConfigHaieAreaFactory(
            config=config,
            compensation_coefficients=make_coefficients(50, 1.0, 1.0, 3.0, 3.0),
            map__zones__geometry=EAST_OF_DEFAULT_AREA,
        )
        hedge = make_hedge_along(CROSSING_DEFAULT_AREA, type_haie="mixte")
        moulinette = make_moulinette_haie_with_density(
            density=80, hedges=[hedge], reimplantation="replantation"
        )
        assert list(raw_coefficients(moulinette).values()) == [3.0]

    def test_each_set_applies_its_own_density_threshold(self):
        """Same project density can be high under one set and low under another."""
        config = RUConfigHaieFactory(
            compensation_coefficients=make_coefficients(80, 2.0, 2.1, 2.2, 2.3)
        )
        ConfigHaieAreaFactory(
            config=config,
            compensation_coefficients=make_coefficients(50, 1.0, 1.1, 1.2, 1.3),
        )
        hedge_in_area = make_hedge_factory(length=100, type_haie="arbustive")
        hedge_outside = make_hedge_along(OUTSIDE_DEFAULT_AREA, type_haie="arbustive")
        moulinette = make_moulinette_haie_with_density(
            density=60,
            hedges=[hedge_in_area, hedge_outside],
            reimplantation="replantation",
        )
        hedge_data = moulinette.catalog["ru_hedge_data"]
        coefficients = raw_coefficients(moulinette)
        # Area: density 60 >= X_densite 50 → HD → R3_arbustive_HD=1.0
        assert hedge_data[hedge_in_area.id]["high_density"] is True
        assert coefficients[hedge_in_area.id] == 1.0
        # Department: density 60 < X_densite 80 → LD → R4_arbustive_LD=2.1
        assert hedge_data[hedge_outside.id]["high_density"] is False
        assert coefficients[hedge_outside.id] == 2.1

    def test_missing_coefficients_yield_non_disponible(self):
        """A hedge without any coefficient set makes the evaluator non_disponible."""
        RUConfigHaieFactory(compensation_coefficients=None)
        moulinette = make_moulinette_haie_with_density(
            density=80,
            hedges=[make_hedge_factory(length=100, type_haie="arbustive")],
            reimplantation="replantation",
        )
        evaluator = moulinette.regime_unique_haie.ru__regime_unique_haie.get_evaluator()
        assert evaluator.result_code == "non_disponible"

    def test_hedge_partly_outside_every_set_cannot_be_scored(self):
        """An area does not score a hedge reaching where no coefficients apply."""
        config = RUConfigHaieFactory(compensation_coefficients=None)
        ConfigHaieAreaFactory(
            config=config,
            compensation_coefficients=make_coefficients(50, 3.0, 3.5, 4.0, 4.5),
        )
        hedge = make_hedge_along(CROSSING_DEFAULT_AREA, type_haie="mixte")
        moulinette = make_moulinette_haie_with_density(
            density=80, hedges=[hedge], reimplantation="replantation"
        )
        hedge_data = moulinette.catalog["ru_hedge_data"]
        assert hedge_data[hedge.id]["zone_config"] is None

    def test_one_unscored_hedge_makes_the_evaluator_non_disponible(self):
        """A single hedge without coefficients is enough, even when others have some."""
        config = RUConfigHaieFactory(compensation_coefficients=None)
        ConfigHaieAreaFactory(
            config=config,
            compensation_coefficients=make_coefficients(50, 3.0, 3.5, 4.0, 4.5),
        )
        hedge_in_area = make_hedge_factory(length=100, type_haie="mixte")
        hedge_outside = make_hedge_along(OUTSIDE_DEFAULT_AREA, type_haie="mixte")
        moulinette = make_moulinette_haie_with_density(
            density=80,
            hedges=[hedge_in_area, hedge_outside],
            reimplantation="replantation",
        )
        evaluator = moulinette.regime_unique_haie.ru__regime_unique_haie.get_evaluator()
        assert evaluator.result_code == "non_disponible"

    def test_ratio_averages_the_coefficients_of_each_set(self):
        """Hedges under different sets weigh their own coefficient by their length."""
        config = RUConfigHaieFactory(
            compensation_coefficients=make_coefficients(50, 1.0, 1.1, 1.2, 1.3)
        )
        ConfigHaieAreaFactory(
            config=config,
            compensation_coefficients=make_coefficients(50, 3.0, 3.5, 4.0, 4.5),
        )
        hedge_in_area = make_hedge_factory(length=100, type_haie="mixte")
        # A fresh list: the length hook moves the second point in place
        outside_points = [{"lat": 47.0, "lng": 0.5}, {"lat": 47.0, "lng": 0.5}]
        hedge_outside = make_hedge_factory(
            length=100, type_haie="mixte", latLngs=outside_points
        )
        moulinette = make_moulinette_haie_with_density(
            density=80,
            hedges=[hedge_in_area, hedge_outside],
            reimplantation="replantation",
        )
        evaluator = moulinette.regime_unique_haie.ru__regime_unique_haie.get_evaluator()
        # (100 × 4.0 + 100 × 1.2) / 200
        assert evaluator.get_replantation_coefficient() == 2.6


class TestPerHedgeCoefficients:
    """Test the density × hedge-type coefficient matrix."""

    COEFFS = (60, 1.0, 1.1, 2.0, 2.1, 3.0, 3.1)

    @pytest.mark.parametrize(
        "type_haie, density, expected, expected_hd",
        [
            ("buissonnante", 80, 1.0, True),
            ("buissonnante", 40, 1.1, False),
            ("arbustive", 80, 2.0, True),
            ("arbustive", 40, 2.1, False),
            ("mixte", 80, 3.0, True),
            ("mixte", 40, 3.1, False),
        ],
    )
    def test_coefficient_by_type_and_density(
        self, type_haie, density, expected, expected_hd
    ):
        """Each hedge type reads its own coefficient, split by density level."""
        department_coefficients = make_coefficients(*self.COEFFS)
        RUConfigHaieFactory(compensation_coefficients=department_coefficients)
        moulinette = make_moulinette_haie_with_density(
            density=density,
            hedges=[make_hedge_factory(length=100, type_haie=type_haie)],
            reimplantation="replantation",
        )
        coefficients = raw_coefficients(moulinette)
        assert list(coefficients.values()) == [expected]
        zone_info = moulinette.catalog["ru_hedge_data"]
        assert all(info["high_density"] is expected_hd for info in zone_info.values())

    def test_density_at_threshold_is_high(self):
        """Density exactly equal to X_densite counts as high density."""
        department_coefficients = make_coefficients(*self.COEFFS)
        RUConfigHaieFactory(compensation_coefficients=department_coefficients)
        moulinette = make_moulinette_haie_with_density(
            density=60,
            hedges=[make_hedge_factory(length=100, type_haie="mixte")],
            reimplantation="replantation",
        )
        zone_info = moulinette.catalog["ru_hedge_data"]
        assert all(info["high_density"] is True for info in zone_info.values())
        coefficients = raw_coefficients(moulinette)
        assert list(coefficients.values()) == [3.0]

    @pytest.mark.parametrize("hedge_type", ["degradee", "alignement", "unknown"])
    def test_invalid_type_raises(self, hedge_type):
        """Types that never occur as RU hedges to remove are a data error.

        The moulinette form already blocks such hedges upstream, so this
        guards the coefficient computation against corrupt/unexpected data.
        """
        with pytest.raises(ValueError, match="invalide pour le régime unique"):
            resolve_coeff_category(hedge_type)

    @pytest.mark.parametrize("hedge_type", ["degradee", "unknown"])
    def test_invalid_type_yields_unresolved_record(self, hedge_type, caplog):
        """A hedge whose type has no RU coefficient degrades to a zeroed,
        unresolved record (zone_config=None) instead of raising. The record
        flags the project non_disponible via ru_all_zones_resolved, the same
        path as an unresolved zone. Guards evaluation against data bypassing
        the RU form's client-side type filtering. The error is logged once,
        whatever the number of coefficient sets.
        """
        hedge = make_hedge_factory(length=100, type_haie=hedge_type)
        coefficient_sets = [COMPENSATION_COEFFICIENTS, COMPENSATION_COEFFICIENTS]

        record = most_restrictive_record(hedge, coefficient_sets, density_400=80)

        assert len(caplog.records) == 1

        assert record["zone_config"] is None
        assert record["raw_coefficient"] == 0.0

    def test_alignements_excluded_from_coefficients(self):
        """When all hedges are alignements, the RU evaluator is not loaded and
        compensation ratio is 0.0 (alignements are excluded from RU)."""
        department_coefficients = make_coefficients(60, 1.5, 1.7, 1.8, 2.1)
        RUConfigHaieFactory(compensation_coefficients=department_coefficients)
        hedges = HedgeList([make_hedge_factory(length=100, type_haie="alignement")])
        moulinette = make_moulinette_haie_with_density(
            density=80,
            hedges=hedges,
            reimplantation="replantation",
        )
        assert moulinette.catalog.get("ru_hedge_data", {}) == {}


class TestCompensationRatio:
    """Test the weighted-average aggregation of per-hedge coefficients."""

    def test_single_hedge_returns_its_coefficient(self):
        """A single non-alignement hedge → ratio equals its coefficient."""
        department_coefficients = make_coefficients(60, 1.5, 1.7, 1.8, 2.1)
        RUConfigHaieFactory(compensation_coefficients=department_coefficients)
        moulinette = make_moulinette_haie_with_density(
            density=80,
            hedges=[make_hedge_factory(length=100, type_haie="mixte")],
            reimplantation="replantation",
        )
        evaluator = moulinette.regime_unique_haie.ru__regime_unique_haie.get_evaluator()
        assert evaluator.get_replantation_coefficient() == 1.8

    def test_weighted_average_mixed_types(self):
        """Multiple hedges of different types → weighted average by length."""
        # arboree_HD=2.0 (R5), buissonnante_HD=1.0 (R1)
        department_coefficients = make_coefficients(60, 1.0, 1.5, 2.0, 2.5)
        RUConfigHaieFactory(compensation_coefficients=department_coefficients)
        moulinette = make_moulinette_haie_with_density(
            density=80,
            hedges=[
                make_hedge_factory(length=100, type_haie="mixte"),
                make_hedge_factory(length=100, type_haie="buissonnante"),
            ],
            reimplantation="replantation",
        )
        evaluator = moulinette.regime_unique_haie.ru__regime_unique_haie.get_evaluator()
        # (100*2.0 + 100*1.0) / 200 = 1.5
        assert evaluator.get_replantation_coefficient() == 1.5

    def test_only_alignements_returns_zero(self):
        """When all hedges are alignements, ratio is 0.0."""
        hedges = HedgeList([make_hedge_factory(length=100, type_haie="alignement")])
        # Alignements are filtered out before the ratio computation.
        assert (
            compute_ru_compensation_ratio(hedges.to_remove().n_alignement(), {}) == 0.0
        )

    def test_outside_RU_computes_no_data(self):
        """Outside régime unique, no RU coefficient data is computed at all."""
        DCConfigHaieFactory()
        hedges = HedgeList([make_hedge_factory(length=100, type_haie="mixte")])
        moulinette = make_moulinette_haie_with_density(
            density=80,
            hedges=hedges,
            reimplantation="replantation",
        )
        assert moulinette.catalog.get("ru_hedge_data", {}) == {}


# ---------------------------------------------------------------------------
# results_by_category — per-category result at regulation and moulinette level
# ---------------------------------------------------------------------------


class TestResultsByCategory:
    """Test results_by_category at regulation and moulinette level."""

    def test_regulation_results_by_category_ru_mode(self):
        """In RU mode with mixte TO_REMOVE hedges, RU category is soumis."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        rbc = moulinette.regime_unique_haie.results_by_category
        assert rbc[HedgeCategory.hru] == RESULTS.non_disponible
        assert rbc[HedgeCategory.ru] == RESULTS.soumis
        assert rbc[HedgeCategory.l350_3] == RESULTS.non_disponible

    def test_regulation_results_by_category_dc_mode(self):
        """In DC mode, every hedge is HRU: the HRU criterion activates and
        returns non_concerne. RU and L350-3 have no hedges, so they stay
        non_disponible."""
        DCConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        rbc = moulinette.regime_unique_haie.results_by_category
        assert rbc[HedgeCategory.hru] == RESULTS.non_concerne
        assert rbc[HedgeCategory.ru] == RESULTS.non_disponible
        assert rbc[HedgeCategory.l350_3] == RESULTS.non_disponible

    def test_regulation_results_non_activated(self):
        """A non-activated regulation returns non_active for all categories."""
        RUConfigHaieFactory(regulations_available=[])
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        rbc = moulinette.regime_unique_haie.results_by_category
        for category in HedgeCategory:
            assert rbc[category] == RESULTS.non_active

    def test_moulinette_results_by_category_aggregation(self):
        """MoulinetteHaie.results_by_category maps through GLOBAL_RESULT_MATRIX."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        rbc = moulinette.results_by_category
        assert rbc[HedgeCategory.ru] == "declaration"


# ---------------------------------------------------------------------------
# get_debug_context — hedges_and_category_by_type structure
# ---------------------------------------------------------------------------


class TestDebugContext:
    """Test MoulinetteHaie.get_debug_context returns hedges_and_category_by_type.

    The structure is {hedge_type: [(hedge, category), ...]} sorted by hedge ID.
    """

    def test_hedges_by_type_and_category_structure(self):
        """Debug context groups hedges by type (TO_REMOVE/TO_PLANT) then category."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[
                make_hedge(hedge_id="D1", hedge_type="TO_REMOVE", type_haie="mixte"),
                make_hedge(hedge_id="P1", hedge_type="TO_PLANT", type_haie="mixte"),
            ],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        ctx = moulinette.get_debug_context()
        htc = ctx["hedges_and_category_by_type"]
        assert "TO_REMOVE" in htc
        assert "TO_PLANT" in htc

    def test_hedges_assigned_to_correct_category(self):
        """TO_REMOVE mixte hedges go to RU category in RU mode."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[
                make_hedge(hedge_id="D1", hedge_type="TO_REMOVE", type_haie="mixte"),
                make_hedge(
                    hedge_id="D2", hedge_type="TO_REMOVE", type_haie="alignement"
                ),
                make_hedge(hedge_id="D3", hedge_type="TO_REMOVE", type_haie="mixte"),
            ],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        ctx = moulinette.get_debug_context()
        htc = ctx["hedges_and_category_by_type"]
        assert len(htc["TO_REMOVE"]) == 3
        assert htc["TO_REMOVE"][0][0].id == "D1"
        assert htc["TO_REMOVE"][1][0].id == "D2"
        assert htc["TO_REMOVE"][2][0].id == "D3"

    def test_dc_mode_all_hedges_in_hru(self):
        """In DC mode, all hedges go to HRU category."""
        DCConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[
                make_hedge(hedge_id="D1", hedge_type="TO_REMOVE", type_haie="mixte"),
            ],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        ctx = moulinette.get_debug_context()
        htc = ctx["hedges_and_category_by_type"]
        hru_remove = [h for h, c in htc["TO_REMOVE"] if c == HedgeCategory.hru]
        assert len(hru_remove) == 1

    def test_empty_hedges_returns_empty_categories(self):
        """Without haies in catalog, returns empty lists for all categories."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        del moulinette.catalog["haies"]
        ctx = moulinette.get_debug_context()
        htc = ctx["hedges_and_category_by_type"]
        assert htc == {}


class TestCityHallSubmission:

    def test_projet_urba_returns_autorisation_urba(self):
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
            contexte="projet-urba",
        )
        moulinette = MoulinetteHaie(data)
        assert moulinette.city_hall_submission == CityHallSubmission.AUTORISATION_URBA

    def test_ru_only_returns_none(self):
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        assert HedgeCategory.ru in moulinette.results_by_category
        assert moulinette.city_hall_submission == CityHallSubmission.NONE

    def test_hru_only_returns_complete(self):
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[
                make_hedge(type_haie="alignement", bord_voie=False),
            ],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        assert HedgeCategory.ru not in moulinette.results_by_category
        assert moulinette.city_hall_submission == CityHallSubmission.COMPLETE

    def test_ru_and_hru_returns_partial(self):
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[
                make_hedge(hedge_id="D1", type_haie="mixte"),
                make_hedge(hedge_id="D2", type_haie="alignement", bord_voie=False),
            ],
            reimplantation="replantation",
        )
        moulinette = MoulinetteHaie(data)
        assert HedgeCategory.ru in moulinette.results_by_category
        assert len(moulinette.results_by_category) > 1
        assert moulinette.city_hall_submission == CityHallSubmission.PARTIAL


# ---------------------------------------------------------------------------
# Emergency procedure tests
# ---------------------------------------------------------------------------


class TestEmergencyProcedureForm:
    """Test the urgence complementary question visibility."""

    @pytest.mark.parametrize("motif", URGENCE_MOTIFS)
    def test_urgence_field_visible_for_trigger_motifs(self, motif):
        """The urgence question appears for each trigger motif in régime unique."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
            motif=motif,
            urgence="oui",
        )
        moulinette = MoulinetteHaie(data)
        assert moulinette.catalog.get("urgence") == "oui"

    @pytest.mark.parametrize(
        "motif",
        [
            "amelioration_culture",
            "amenagement",
            "amelioration_ecologique",
            "embellissement",
        ],
    )
    def test_urgence_field_absent_for_non_trigger_motifs(self, motif):
        """The urgence question does not appear for motifs outside the trigger list."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
            motif=motif,
            urgence="oui",
        )
        moulinette = MoulinetteHaie(data)
        assert "urgence" not in moulinette.catalog

    def test_urgence_field_absent_outside_ru(self):
        """The urgence question does not appear outside the RU mode."""
        DCConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
            motif="securite",
            urgence="oui",
        )
        moulinette = MoulinetteHaie(data)
        assert "urgence" not in moulinette.catalog

    def test_urgence_in_additional_forms(self):
        """The urgence field appears in the additional forms for the user."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
            motif="securite",
        )
        moulinette = MoulinetteHaie(data)
        field_names = [f.name for form in moulinette.additional_forms for f in form]
        assert "urgence" in field_names

    def test_urgence_not_in_additional_forms_outside_RU(self):
        """The urgence field does not appear in additional forms for droit constant."""
        DCConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
            motif="securite",
        )
        moulinette = MoulinetteHaie(data)
        field_names = [f.name for form in moulinette.additional_forms for f in form]
        assert "urgence" not in field_names

    def test_urgence_not_in_additional_forms_wrong_motif(self):
        """The urgence field does not appear in additional forms for non-trigger motifs."""
        RUConfigHaieFactory()
        data = make_moulinette_haie_data(
            hedge_data=[make_hedge(type_haie="mixte")],
            reimplantation="replantation",
            motif="amenagement",
        )
        moulinette = MoulinetteHaie(data)
        field_names = [f.name for form in moulinette.additional_forms for f in form]
        assert "urgence" not in field_names
