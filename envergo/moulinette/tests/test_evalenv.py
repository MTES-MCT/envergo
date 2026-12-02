import pytest
from django.urls import reverse
from pytest_django.asserts import assertTemplateUsed

from envergo.moulinette.models import MoulinetteAmenagement
from envergo.moulinette.tests.factories import (
    ActionToTakeFactory,
    ConfigAmenagementFactory,
    CriterionFactory,
    RegulationFactory,
)
from envergo.moulinette.tests.utils import (
    COORDS_BIZOU,
    flatten_actions_to_take,
    make_amenagement_data,
)


def _bizou_data(created_surface, **extra):
    """Shortcut for Bizou-located amenagement data with common evalenv fields."""
    defaults = {
        "emprise": 20000,
        "zone_u": "oui",
        "surface_plancher_sup_thld": "oui",
        "is_lotissement": "non",
        "terrain_assiette": 150000,
        "operation_amenagement": "non",
    }
    defaults.update(extra)
    return make_amenagement_data(
        lat=COORDS_BIZOU[0],
        lng=COORDS_BIZOU[1],
        created_surface=created_surface,
        final_surface=created_surface,
        **defaults,
    )


@pytest.fixture(autouse=True)
def evalenv_criteria(france_map):  # noqa
    regulation = RegulationFactory(
        regulation="eval_env",
        evaluator="envergo.moulinette.regulations.evalenv.EvalEnvRegulation",
    )
    criteria = [
        CriterionFactory(
            title="Emprise",
            regulation=regulation,
            evaluator="envergo.moulinette.regulations.evalenv.Emprise",
            activation_map=france_map,
        ),
        CriterionFactory(
            title="Surface Plancher",
            regulation=regulation,
            evaluator="envergo.moulinette.regulations.evalenv.SurfacePlancher",
            activation_map=france_map,
        ),
        CriterionFactory(
            title="Terrain d'assiette",
            regulation=regulation,
            evaluator="envergo.moulinette.regulations.evalenv.TerrainAssiette",
            activation_map=france_map,
        ),
        CriterionFactory(
            title="Aire de stationnement",
            regulation=regulation,
            evaluator="envergo.moulinette.regulations.evalenv.AireDeStationnement",
            activation_map=france_map,
            is_optional=True,
        ),
        CriterionFactory(
            title="Equipement sportif",
            regulation=regulation,
            evaluator="envergo.moulinette.regulations.evalenv.EquipementSportif",
            activation_map=france_map,
            is_optional=True,
        ),
    ]
    return criteria


# ---------------------------------------------------------------------------
# Missing data detection
# ---------------------------------------------------------------------------


def test_evalenv_small_footprint():
    data = _bizou_data(9500)
    del data["data"]["zone_u"]
    del data["data"]["emprise"]

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.is_valid(), moulinette.form_errors
    assert not moulinette.has_missing_data()


def test_evalenv_medium():
    data = _bizou_data(10500)
    del data["data"]["zone_u"]
    del data["data"]["emprise"]

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.has_missing_data()

    data["data"]["emprise"] = 42
    moulinette = MoulinetteAmenagement(data)
    assert not moulinette.has_missing_data()


def test_evalenv_wide_footprint():
    data = _bizou_data(40500, emprise=42)
    del data["data"]["zone_u"]

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.has_missing_data()

    data["data"]["zone_u"] = "oui"
    moulinette = MoulinetteAmenagement(data)
    assert not moulinette.has_missing_data()


# ---------------------------------------------------------------------------
# Emprise
# ---------------------------------------------------------------------------


def test_evalenv_emprise_non_soumis():
    data = _bizou_data(9500)
    del data["data"]["zone_u"]
    del data["data"]["emprise"]

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.emprise.result == "non_soumis"


def test_evalenv_emprise_non_soumis_2():
    data = _bizou_data(10000, emprise=5000)
    del data["data"]["emprise"]
    data["data"]["emprise"] = 5000

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.emprise.result == "non_soumis"


def test_evalenv_emprise_cas_par_cas():
    data = _bizou_data(10000, emprise=10000)
    del data["data"]["zone_u"]

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.emprise.result == "cas_par_cas"


def test_evalenv_zone_u_cas_par_cas():
    data = _bizou_data(40000, emprise=40000, zone_u="oui")

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.emprise.result == "cas_par_cas"


def test_evalenv_zone_u_systematique():
    data = _bizou_data(40000, emprise=40000, zone_u="non")

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.emprise.result == "systematique"


# ---------------------------------------------------------------------------
# Surface plancher
# ---------------------------------------------------------------------------


def test_evalenv_surface_plancher_non_soumis():
    data = _bizou_data(2000)
    del data["data"]["surface_plancher_sup_thld"]

    moulinette = MoulinetteAmenagement(data)
    assert not moulinette.has_missing_data()
    assert moulinette.eval_env.surface_plancher.result == "non_soumis"


def test_evalenv_surface_plancher_non_soumis_2():
    data = _bizou_data(3000)
    del data["data"]["surface_plancher_sup_thld"]

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.has_missing_data()

    data["data"]["surface_plancher_sup_thld"] = "non"
    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.surface_plancher.result == "non_soumis"


def test_evalenv_surface_plancher_cas_par_cas():
    data = _bizou_data(3000, surface_plancher_sup_thld="oui")
    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.surface_plancher.result == "cas_par_cas"


# ---------------------------------------------------------------------------
# Terrain d'assiette
# ---------------------------------------------------------------------------


def test_evalenv_terrain_assiette_non_soumis():
    data = _bizou_data(5000)
    del data["data"]["terrain_assiette"]
    del data["data"]["operation_amenagement"]

    moulinette = MoulinetteAmenagement(data)
    assert not moulinette.has_missing_data()
    assert moulinette.eval_env.terrain_assiette.result == "non_concerne"


def test_evalenv_terrain_assiette_non_concerne():
    data = _bizou_data(10000)
    del data["data"]["terrain_assiette"]
    del data["data"]["operation_amenagement"]

    moulinette = MoulinetteAmenagement(data)
    assert moulinette.has_missing_data()

    data["data"]["terrain_assiette"] = 150000
    data["data"]["operation_amenagement"] = "non"
    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.terrain_assiette.result == "non_concerne"


def test_evalenv_terrain_assiette_non_soumis_2():
    data = _bizou_data(10000, terrain_assiette=45000, operation_amenagement="oui")
    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.terrain_assiette.result == "non_soumis"


def test_evalenv_terrain_assiette_cas_par_cas():
    data = _bizou_data(10000, terrain_assiette=95000, operation_amenagement="oui")
    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.terrain_assiette.result == "cas_par_cas"


def test_evalenv_terrain_assiette_systematique():
    data = _bizou_data(10000, terrain_assiette=150000, operation_amenagement="oui")
    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.terrain_assiette.result == "systematique"


# ---------------------------------------------------------------------------
# Aire de stationnement (rubrique 41)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "stationnement, nb_depot, expected_result",
    [
        ("lt_50", "lt_50", "non_soumis"),
        ("public", "lt_50", "cas_par_cas"),
        ("private", "lt_50", "non_soumis"),
        ("lt_50", "gte_50", "cas_par_cas"),
        ("public", "gte_50", "cas_par_cas"),
        ("private", "gte_50", "cas_par_cas"),
    ],
)
def test_evalenv_aire_de_stationnement(stationnement, nb_depot, expected_result):
    data = _bizou_data(
        500,
        **{
            "evalenv_rubrique_41-activate": "on",
            "evalenv_rubrique_41-stationnement": stationnement,
            "evalenv_rubrique_41-nb_depot": nb_depot,
        },
    )
    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.aire_de_stationnement.result == expected_result


def test_evalenv_aire_de_stationnement_depot_cas_par_cas(admin_client):
    ConfigAmenagementFactory()

    url = reverse("moulinette_result")
    params = (
        "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
        "&evalenv_rubrique_41-activate=on&evalenv_rubrique_41-stationnement=lt_50"
        "&evalenv_rubrique_41-nb_depot=gte_50"
    )
    res = admin_client.get(f"{url}?{params}")

    assert res.status_code == 200
    assertTemplateUsed(
        res, "moulinette/eval_env/aire_de_stationnement_cas_par_cas.html"
    )
    content = res.content.decode()
    assert "ou d’un dépôt de véhicules, comportant 50 emplacements ou plus" in content
    assert "≥ 50 unités" in content


def test_evalenv_aire_de_stationnement_private_non_soumis(admin_client):
    ConfigAmenagementFactory()

    url = reverse("moulinette_result")
    params = (
        "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
        "&evalenv_rubrique_41-activate=on&evalenv_rubrique_41-stationnement=private"
        "&evalenv_rubrique_41-nb_depot=lt_50"
    )
    res = admin_client.get(f"{url}?{params}")

    assert res.status_code == 200
    assertTemplateUsed(res, "moulinette/eval_env/aire_de_stationnement_non_soumis.html")
    content = res.content.decode()
    assert "ou d’un dépôt de véhicules de plus de 50 emplacements" in content
    assert "≥ 50 unités privées" in content


# ---------------------------------------------------------------------------
# View-level tests — optional criteria rendering
# ---------------------------------------------------------------------------


def test_evalenv_non_soumis_no_optional_criteria(admin_client):
    """When no optional form is activated, we can show the result."""
    ConfigAmenagementFactory()

    url = reverse("moulinette_result")
    params = "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
    res = admin_client.get(f"{url}?{params}")

    assert res.status_code == 200
    assertTemplateUsed(res, "amenagement/moulinette/result.html")
    content = res.content.decode()
    assert (
        "Le projet n’est pas soumis à évaluation environnementale au titre des seuils "
        "de surface plancher, d'emprise au sol et de terrain d'assiette." in content
    )
    assert (
        "Le projet n’est pas soumis à évaluation environnementale, ni à examen au cas par cas."
        not in content
    )


def test_evalenv_non_soumis_missing_optional_criteria(admin_client):
    """When optional data is missing, we don't show the result page."""
    ConfigAmenagementFactory()

    url = reverse("moulinette_result")
    params = (
        "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
        "&evalenv_rubrique_41-activate=on&evalenv_rubrique_41-stationnement=lt_50"
    )
    res = admin_client.get(f"{url}?{params}")

    assert res.status_code == 302
    assert res["Location"].startswith("/simulateur/formulaire/")


def test_evalenv_non_soumis_optional_criteria(admin_client):
    ConfigAmenagementFactory()

    url = reverse("moulinette_result")
    params = (
        "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
        "&evalenv_rubrique_41-activate=on&evalenv_rubrique_41-stationnement=lt_50"
        "&evalenv_rubrique_41-nb_depot=lt_50"
    )
    res = admin_client.get(f"{url}?{params}")

    assert res.status_code == 200
    assertTemplateUsed(res, "amenagement/moulinette/result.html")
    content = res.content.decode()
    assert (
        "Le projet n’est pas soumis à évaluation environnementale au titre des seuils "
        "de surface plancher, d'emprise au sol et de terrain d'assiette." not in content
    )
    assert (
        "Le projet n’est pas soumis à évaluation environnementale, ni à examen au cas par cas."
        in content
    )


def test_evalenv_rubrique44(admin_client):
    ConfigAmenagementFactory()

    url = reverse("moulinette_result")

    # Type d'equipement concerné et capacité d'accueil >= 1000 => Cas par cas
    params = (
        "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
        "&evalenv_rubrique_44-activate=on&evalenv_rubrique_44-type=sport"
        "&evalenv_rubrique_44-capacite_accueil=gte_1000"
    )
    res = admin_client.get(f"{url}?{params}")
    assert res.status_code == 200
    assertTemplateUsed(res, "amenagement/moulinette/result.html")
    assert (
        "Le projet mène à l’existence d’un équipement sportif, de loisirs, ou lié à une activité culturelle, d’une "
        "capacité d’accueil de plus de 1000 personnes" in res.content.decode()
    )

    # Type d'equipement concerné et capacité d'accueil < 1000 => non soumis
    params = (
        "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
        "&evalenv_rubrique_44-activate=on&evalenv_rubrique_44-type=sport"
        "&evalenv_rubrique_44-capacite_accueil=lt_1000"
    )
    res = admin_client.get(f"{url}?{params}")
    assert res.status_code == 200
    assertTemplateUsed(res, "amenagement/moulinette/result.html")
    assert (
        "Le projet porte sur un équipement sportif, de loisirs, ou lié à une activité culturelle, mais dont la capacité"
        " d’accueil est inférieure à 1000 personnes" in res.content.decode()
    )

    # Type d'equipement non concerné => non soumis
    params = (
        "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
        "&evalenv_rubrique_44-activate=on&evalenv_rubrique_44-type=autre"
        "&evalenv_rubrique_44-capacite_accueil=lt_1000"
    )
    res = admin_client.get(f"{url}?{params}")
    assert res.status_code == 200
    assertTemplateUsed(res, "amenagement/moulinette/result.html")
    assert (
        "Le projet ne concerne pas un équipement sportif, de loisirs, ou d’activités culturelles."
        in res.content.decode()
    )


def test_evalenv_subtractive_actions_to_take():
    ConfigAmenagementFactory()
    ActionToTakeFactory(slug="depot_etude_impact", target="petitioner")
    ActionToTakeFactory(slug="pc_ein", target="instructor")
    data = make_amenagement_data(
        created_surface=40000,
        final_surface=40000,
        emprise=20000,
        zone_u="oui",
        surface_plancher_sup_thld="oui",
        is_lotissement="non",
        terrain_assiette=150000,
        operation_amenagement="oui",
    )
    moulinette = MoulinetteAmenagement(data)
    assert moulinette.eval_env.terrain_assiette.result == "systematique"
    assert moulinette.eval_env.actions_to_take == {
        "to_add": {"depot_etude_impact", "pc_etude_impact"},
        "to_subtract": {"pc_ein"},
    }
    actions_to_take_flatten = flatten_actions_to_take(moulinette)
    assert actions_to_take_flatten == {
        "petitioner": ["depot_etude_impact"]
    }  # there is no pc_etude_impact in DB


# ---------------------------------------------------------------------------
# ICPE criterion
# ---------------------------------------------------------------------------

ICPE_BASE_PARAMS = "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"


def _get_icpe_result(staff_client, icpe_projet, icpe_regime):
    params = (
        f"{ICPE_BASE_PARAMS}"
        f"&evalenv_icpe-activate=on"
        f"&evalenv_icpe-icpe_projet={icpe_projet}"
        f"&evalenv_icpe-icpe_regime={icpe_regime}"
    )
    url = f"{reverse('moulinette_result')}?{params}"
    return staff_client.get(url)


@pytest.fixture
def icpe_criterion(france_map):
    ConfigAmenagementFactory(is_activated=True)
    regulation = RegulationFactory(regulation="eval_env")
    return CriterionFactory(
        title="Cas par cas pour une installation classée (ICPE)",
        regulation=regulation,
        evaluator="envergo.moulinette.regulations.evalenv.ICPE",
        activation_map=france_map,
        is_optional=True,
        is_staff_only=True,
    )


@pytest.mark.usefixtures("icpe_criterion")
class TestICPEResults:
    def test_creation_enregistrement_is_cas_par_cas(self, staff_client):
        res = _get_icpe_result(staff_client, "creation", "enregistrement")
        content = res.content.decode()

        assert res.status_code == 200
        assert "cas par cas" in content.lower()
        assertTemplateUsed(res, "moulinette/eval_env/icpe_cas_par_cas.html")
        assert "crée" in content

    def test_modif_avec_pac_enregistrement_is_cas_par_cas(self, staff_client):
        res = _get_icpe_result(staff_client, "modif_avec_pac", "enregistrement")
        content = res.content.decode()

        assert res.status_code == 200
        assert "cas par cas" in content.lower()
        assertTemplateUsed(res, "moulinette/eval_env/result_cas_par_cas_icpe.html")
        assertTemplateUsed(res, "moulinette/eval_env/icpe_cas_par_cas_modif.html")
        assert "modifie" in content

    def test_creation_declaration_is_non_soumis(self, staff_client):
        res = _get_icpe_result(staff_client, "creation", "declaration")
        content = res.content.decode()

        assert res.status_code == 200
        assert "non soumis" in content.lower()
        assertTemplateUsed(
            res, "moulinette/eval_env/icpe_non_soumis_declaration_creation.html"
        )

    def test_modif_sans_pac_enregistrement_is_non_soumis(self, staff_client):
        res = _get_icpe_result(staff_client, "modif_sans_pac", "enregistrement")
        content = res.content.decode()

        assert res.status_code == 200
        assert "non soumis" in content.lower()
        assertTemplateUsed(res, "moulinette/eval_env/icpe_non_soumis.html")

    def test_aucun_aucun_is_non_soumis(self, staff_client):
        res = _get_icpe_result(staff_client, "aucun", "aucun")
        content = res.content.decode()

        assert res.status_code == 200
        assert "non soumis" in content.lower()
        assertTemplateUsed(res, "moulinette/eval_env/icpe_non_soumis.html")

    def test_creation_inconnu_is_a_verifier(self, staff_client):
        res = _get_icpe_result(staff_client, "creation", "inconnu")
        content = res.content.decode()

        assert res.status_code == 200
        assert "à vérifier" in content.lower()
        assertTemplateUsed(res, "moulinette/eval_env/icpe_a_verifier.html")

    def test_modif_avec_pac_inconnu_is_a_verifier(self, staff_client):
        res = _get_icpe_result(staff_client, "modif_avec_pac", "inconnu")
        content = res.content.decode()

        assert res.status_code == 200
        assert "à vérifier" in content.lower()
        assertTemplateUsed(res, "moulinette/eval_env/icpe_a_verifier_modif.html")

    def test_modif_avec_pac_declaration_is_non_soumis(self, staff_client):
        res = _get_icpe_result(staff_client, "modif_avec_pac", "declaration")
        content = res.content.decode()

        assert res.status_code == 200
        assert "non soumis" in content.lower()
        assertTemplateUsed(
            res, "moulinette/eval_env/icpe_non_soumis_declaration_modif.html"
        )

    def test_modif_sans_pac_declaration_is_non_soumis(self, staff_client):
        res = _get_icpe_result(staff_client, "modif_sans_pac", "declaration")
        content = res.content.decode()

        assert res.status_code == 200
        assert "non soumis" in content.lower()
        assertTemplateUsed(res, "moulinette/eval_env/icpe_non_soumis.html")

    def test_modif_sans_pac_inconnu_is_a_verifier(self, staff_client):
        res = _get_icpe_result(staff_client, "modif_sans_pac", "inconnu")
        content = res.content.decode()

        assert res.status_code == 200
        assert "à vérifier" in content.lower()
        assertTemplateUsed(res, "moulinette/eval_env/icpe_a_verifier.html")


@pytest.mark.usefixtures("icpe_criterion")
class TestICPEFormValidation:
    def test_aucun_projet_with_regime_is_invalid(self, staff_client):
        """aucun projet + enregistrement regime = contradictory, redirects to form."""
        res = _get_icpe_result(staff_client, "aucun", "enregistrement")

        assert res.status_code == 302
        assert "/formulaire/" in res["Location"]

    def test_projet_with_aucun_regime_is_invalid(self, staff_client):
        """creation projet + aucun regime = contradictory, redirects to form."""
        res = _get_icpe_result(staff_client, "creation", "aucun")

        assert res.status_code == 302
        assert "/formulaire/" in res["Location"]

    def test_coherent_answers_are_valid(self, staff_client):
        """creation + enregistrement = valid, shows result page."""
        res = _get_icpe_result(staff_client, "creation", "enregistrement")

        assert res.status_code == 200
        assertTemplateUsed(res, "amenagement/moulinette/result.html")


def get_photovoltaique_result(client, puissance, localisation):
    """Request the simulation result page for a photovoltaic project."""
    params = (
        "created_surface=500&final_surface=500&lng=-1.54394&lat=47.21381"
        "&evalenv_rubrique_30-activate=on"
        f"&evalenv_rubrique_30-puissance={puissance}"
        f"&evalenv_rubrique_30-localisation={localisation}"
    )
    url = f"{reverse('moulinette_result')}?{params}"
    return client.get(url)


@pytest.fixture
def photovoltaique_criterion(france_map):
    """Activate the optional photovoltaic criterion everywhere in France."""
    ConfigAmenagementFactory(is_activated=True)
    regulation = RegulationFactory(regulation="eval_env")
    return CriterionFactory(
        title="Installation photovoltaïque",
        regulation=regulation,
        evaluator="envergo.moulinette.regulations.evalenv.Photovoltaique",
        activation_map=france_map,
        is_optional=True,
    )


@pytest.mark.usefixtures("photovoltaique_criterion")
class TestPhotovoltaiqueResults:
    @pytest.mark.parametrize(
        "puissance, localisation, result_template",
        [
            ("lt_300kWc", "sol", "photovoltaique_non_soumis.html"),
            ("300_3000kWc", "sol", "photovoltaique_cas_par_cas_sol.html"),
            ("gte_3000kWc", "sol", "photovoltaique_systematique_sol.html"),
            (
                "300_3000kWc",
                "batiment_ouvert",
                "photovoltaique_cas_par_cas_toiture.html",
            ),
            (
                "gte_3000kWc",
                "batiment_ouvert",
                "photovoltaique_systematique_toiture.html",
            ),
            (
                "gte_3000kWc",
                "aire_non_arti",
                "photovoltaique_cas_par_cas_ombriere.html",
            ),
        ],
    )
    def test_result_follows_power_threshold(
        self, client, puissance, localisation, result_template
    ):
        """Each power bracket and location leads to its own result."""
        res = get_photovoltaique_result(client, puissance, localisation)

        assert res.status_code == 200
        assertTemplateUsed(res, f"moulinette/eval_env/{result_template}")

    def test_ombriere_above_threshold_mentions_systematique_threshold(self, client):
        """Above 3 000 kWc, an ombrière explains why it still only needs cas par cas."""
        res = get_photovoltaique_result(client, "gte_3000kWc", "aire_non_arti")

        assert "La puissance est supérieure à 3 000 kWc" in res.content.decode()

    def test_former_1000_kwc_answer_is_invalid(self, client):
        """Answers from before the 3 000 kWc threshold send the user back to the form."""
        res = get_photovoltaique_result(client, "gte_1000kWc", "sol")

        assert res.status_code == 302
        assert "/formulaire/" in res["Location"]
