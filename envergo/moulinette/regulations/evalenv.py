from functools import cached_property

from django import forms
from django.conf import settings
from django.utils.html import mark_safe

from envergo.evaluations.models import RESULTS
from envergo.moulinette.forms.fields import (
    DisplayChoiceField,
    DisplayIntegerField,
    UnitInput,
    extract_choices,
    extract_display_function,
)
from envergo.moulinette.regulations import (
    TO_ADD,
    TO_SUBTRACT,
    ActionsToTakeMixin,
    AmenagementRegulationEvaluator,
    CriterionEvaluator,
    SelfDeclarationMixin,
)
from envergo.utils.fields import EnrichedChoices

# Only ask the "emprise" question if final surface is greater or equal than
EMPRISE_THRESHOLD = 10000

# Only ask the "Zone u" question if final surface is greater or equal than
ZONE_U_THRESHOLD = 40000


class EvalEnvRegulation(ActionsToTakeMixin, AmenagementRegulationEvaluator):
    choice_label = "Aménagement > Eval Env"

    @property
    def is_cas_par_cas(self):
        """Whether the eval env result is any variant of cas par cas."""

        return self.result is not None and self.result.startswith("cas_par_cas")

    ACTIONS_TO_TAKE_MATRIX = {
        "systematique": {
            TO_ADD: {"depot_etude_impact", "pc_etude_impact"},
            TO_SUBTRACT: {"pc_ein"},
        },
        "cas_par_cas": {TO_ADD: {"depot_cas_par_cas", "pc_cas_par_cas"}},
    }


class EmpriseForm(forms.Form):
    emprise = DisplayIntegerField(
        label="Emprise au sol totale",
        help_text="Projection verticale du volume de la construction. "
        "Inclure l'existant autorisé depuis le 16 mai 2017.",
        widget=UnitInput(
            unit="m²", attrs={"placeholder": "8000", "inputmode": "numeric"}
        ),
        required=True,
        display_unit="m²",
        display_label="Emprise totale au sol, y compris l'existant :",
        display_help_text="Projection verticale du volume de la construction. Cumul autorisé depuis le 16 mai 2017.",
    )
    zone_u = DisplayChoiceField(
        label=mark_safe(
            "Le projet se situe-t-il en zone U dans le <abbr title='Plan local d’urbanisme'>PLU</abbr> ?"
        ),
        widget=forms.RadioSelect,
        choices=(("oui", "Oui"), ("non", "Non")),
        required=True,
        display_label="Zonage du projet :",
        get_display_value=lambda value: (
            "Zone urbaine du PLU" if value == "oui" else "Hors zone urbaine du PLU"
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        data = self.data if self.data else self.initial

        final_surface = int(data.get("final_surface"))
        if final_surface < ZONE_U_THRESHOLD:
            del self.fields["zone_u"]

        if final_surface < EMPRISE_THRESHOLD:
            del self.fields["emprise"]


class Emprise(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 39 (emprise)"
    slug = "emprise"
    form_class = EmpriseForm

    CODES = ["systematique", "cas_par_cas", "non_soumis"]

    CODE_MATRIX = {
        ("40000", "oui"): "cas_par_cas",
        ("40000", "non"): "systematique",
        ("10000", "oui"): "cas_par_cas",
        ("10000", "non"): "cas_par_cas",
        ("0", "oui"): "non_soumis",
        ("0", "non"): "non_soumis",
    }

    def get_result_data(self):
        emprise = self.catalog.get("emprise", 0)
        final_surface = self.catalog.get("final_surface", 0)
        if emprise >= ZONE_U_THRESHOLD and final_surface >= ZONE_U_THRESHOLD:
            surface = "40000"
        elif emprise >= EMPRISE_THRESHOLD and final_surface >= EMPRISE_THRESHOLD:
            surface = "10000"
        else:
            surface = "0"

        zone_u = self.catalog.get("zone_u", "non")
        return surface, zone_u


SURFACE_PLANCHER_THRESHOLD = 3000


class SurfacePlancherForm(forms.Form):
    surface_plancher_sup_thld = DisplayChoiceField(
        label="Surface de plancher totale",
        help_text="Inclure l'existant autorisé depuis le 16 mai 2017.",
        widget=forms.RadioSelect,
        choices=(
            ("oui", "Supérieure ou égale à 10 000 m²"),
            ("non", "Inférieure à 10 000 m²"),
        ),
        required=True,
        display_label="Surface de plancher totale, y compris l'existant :",
        display_help_text="Cumul autorisé depuis le 16 mai 2017.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        data = self.data if self.data else self.initial

        final_surface = int(data.get("final_surface"))
        if final_surface < SURFACE_PLANCHER_THRESHOLD:
            del self.fields["surface_plancher_sup_thld"]


class SurfacePlancher(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 39 (surface plancher)"
    slug = "surface_plancher"
    form_class = SurfacePlancherForm

    CODES = ["cas_par_cas", "non_soumis", "non_disponible"]

    CODE_MATRIX = {
        "non": "non_soumis",
        "oui": "cas_par_cas",
    }

    def get_result_data(self):
        surface_plancher_sup_thld = self.catalog.get("surface_plancher_sup_thld", "non")
        return surface_plancher_sup_thld


TERRAIN_ASSIETTE_QUESTION_THRESHOLD = 10000
TERRAIN_ASSIETTE_CASPARCAS_THRESHOLD = 50000
TERRAIN_ASSIETTE_SYSTEMATIQUE_THRESHOLD = 100000


class TerrainAssietteForm(forms.Form):

    operation_amenagement = DisplayChoiceField(
        label="Le projet constitue-t-il une opération d'aménagement ?",
        help_text="Tout ensemble de constructions et travaux soumis à plusieurs permis \
            de construire ou d’aménager, par exemple création d’une ZAC ou d’un lotissement",
        widget=forms.RadioSelect,
        choices=(("oui", "Oui"), ("non", "Non")),
        required=True,
        display_label="Le projet constitue-t-il une opération d'aménagement ?",
    )

    terrain_assiette = DisplayIntegerField(
        label="Terrain d'assiette du projet",
        help_text=f"""Surface couverte par les aménagements du projet dans leur étendue la plus large (enveloppe convexe),
        <a href="{settings.URL_GUIDE_NOMENCLATURE}"
        rel="noopener" target="_blank">voir p.&nbsp;50 du guide</a>.""",  # noqa 501
        widget=UnitInput(
            unit="m²",
            attrs={"placeholder": "8000", "inputmode": "numeric"},
        ),
        required=True,
        display_unit="m²",
        display_label="Surface du terrain d'assiette du projet :",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        data = self.data if self.data else self.initial

        final_surface = int(data.get("final_surface"))
        if final_surface < TERRAIN_ASSIETTE_QUESTION_THRESHOLD:
            del self.fields["terrain_assiette"]
            del self.fields["operation_amenagement"]


class TerrainAssiette(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 39 (terrain d'assiette)"
    slug = "terrain_assiette"
    form_class = TerrainAssietteForm

    CODES = ["systematique", "cas_par_cas", "non_soumis", "non_concerne"]

    CODE_MATRIX = {
        ("N/A", "non"): "non_concerne",
        ("10000", "oui"): "non_soumis",
        ("50000", "oui"): "cas_par_cas",
        ("100000", "oui"): "systematique",
    }

    def get_result_data(self):
        operation_amenagement = self.catalog.get("operation_amenagement", "non")

        if not operation_amenagement == "oui":
            return ("N/A", operation_amenagement)

        terrain_assiette = self.catalog.get("terrain_assiette", 0)

        if terrain_assiette >= TERRAIN_ASSIETTE_SYSTEMATIQUE_THRESHOLD:
            assiette_thld = "100000"
        elif terrain_assiette >= TERRAIN_ASSIETTE_CASPARCAS_THRESHOLD:
            assiette_thld = "50000"
        else:
            assiette_thld = "10000"
        return assiette_thld, operation_amenagement


class OptionalFormMixin:
    is_staff_only = False

    @property
    def prefixed_cleaned_data(self):
        """Return cleaned data but use prefixed keys.

        During the evaluation, the moulinette injects all criteria's cleaned data in
        the moulinette catalog.

        When we use prefixed form, it can cause conflicts since cleaned_data uses
        non-prefixed field names, but we need each field name to be unique in the
        global catalog.
        """
        data = self.cleaned_data
        prefixed = {}
        for key, val in data.items():
            prefixed[self.add_prefix(key)] = val

        return prefixed

    def get_initial_for_field(self, field, field_name):
        """By default, Django doesn't take prefix into account for initial fields."""

        field_name = f"{self.prefix}-{field_name}"
        return super().get_initial_for_field(field, field_name)

    def is_activated(self):
        """Did the user checked the "activate" checkbox?"""

        return self.is_bound and self.cleaned_data.get("activate", False)


ROUTE_PUBLIQUE_CHOICES = (
    ("aucune", "Aucune", "Aucune"),
    ("lt_10km", "De 0 (dès le premier mètre) à 10 km", "Moins de 10 km"),
    ("gte_10km", "10 km ou plus", "10 km ou plus"),
)

VOIE_PRIVEE_CHOICES = (
    ("lt_3km", "Aucune ou moins de 3 km"),
    ("gte_3km", "3 km ou plus"),
)

PISTE_CYCLABLE_CHOICES = (
    ("lt_10km", "Aucune ou moins de 10 km"),
    ("gte_10km", "10 km ou plus"),
)


class RoutesForm(OptionalFormMixin, forms.Form):
    prefix = "evalenv_rubrique_06"

    activate = forms.BooleanField(
        label="Aménagement de voirie",
        help_text="""Rubrique 6 de l'évaluation environnementale<br>
        Cumul autorisé depuis le 16 mai 2017
        """,
        required=True,
        widget=forms.CheckboxInput,
    )
    route_publique = DisplayChoiceField(
        label="Route publique",
        help_text="""
            Construction ou élargissement d'une route publique, ou rétrocession d’une voie privée au domaine public
        """,
        choices=extract_choices(ROUTE_PUBLIQUE_CHOICES),
        widget=forms.RadioSelect,
        required=True,
        get_display_value=extract_display_function(ROUTE_PUBLIQUE_CHOICES),
    )
    voie_privee = DisplayChoiceField(
        label="Voie privée",
        help_text="""
        """,
        choices=VOIE_PRIVEE_CHOICES,
        widget=forms.RadioSelect,
        required=True,
    )
    piste_cyclable = DisplayChoiceField(
        label="Piste cyclable ou voie verte",
        help_text="""
        """,
        choices=PISTE_CYCLABLE_CHOICES,
        widget=forms.RadioSelect,
        required=True,
    )


class RoutePublique(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 6 (route publique)"
    slug = "route_publique"
    form_class = RoutesForm
    CODE_MATRIX = {
        "aucune": "non_soumis",
        "lt_10km": "cas_par_cas",
        "gte_10km": "systematique",
    }

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        result = form.cleaned_data.get("route_publique")
        return result


class VoiePrivee(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 6 (voie privée)"
    slug = "voie_privee"
    form_class = RoutesForm
    CODE_MATRIX = {
        "lt_3km": "non_soumis",
        "gte_3km": "cas_par_cas",
    }

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        result = form.cleaned_data.get("voie_privee")
        return result


class PisteCyclable(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 6 (piste cyclable)"
    slug = "piste_cyclable"
    form_class = RoutesForm
    CODE_MATRIX = {
        "lt_10km": "non_soumis",
        "gte_10km": "cas_par_cas",
    }

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        result = form.cleaned_data.get("piste_cyclable")
        return result


PUISSANCE_CHOICES = (
    ("lt_300kWc", "Moins de 300 kWc"),
    ("300_3000kWc", "Entre 300 et 3 000 kWc"),
    ("gte_3000kWc", "3 000 kWc ou plus"),
)


class LocalisationChoices(EnrichedChoices):
    sol = "Au sol"
    aire_arti = "Ombrière sur une aire de stationnement artificialisée"
    aire_non_arti = {
        "label": "Ombrière autre",
        "help_text": "Sur sol agricole, aire de stationnement non artificialisée…",
    }
    batiment_clos = {
        "label": "Toiture d’un hangar, ou bâtiment clos sur tous ses côtés",
        "help_text": "Y compris serre agricole entièrement close, bâtiment sportif ou d’activité",
    }
    batiment_ouvert = "Toiture d’un bâtiment partiellement ouvert"
    aucun = "Aucun panneau"


class PhotovoltaiqueForm(OptionalFormMixin, forms.Form):
    prefix = "evalenv_rubrique_30"

    activate = forms.BooleanField(
        label="Installation photovoltaïque",
        help_text="Rubrique 30 de l'évaluation environnementale",
        required=True,
        widget=forms.CheckboxInput,
    )
    puissance = DisplayChoiceField(
        label="Puissance totale des panneaux installés",
        help_text="Cumul autorisé depuis le 16 mai 2017",
        choices=PUISSANCE_CHOICES,
        widget=forms.RadioSelect,
        required=True,
    )
    localisation = DisplayChoiceField(
        label="Localisation des panneaux",
        choices=LocalisationChoices,
        widget=forms.RadioSelect,
        required=True,
    )


class Photovoltaique(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 30 (PV)"
    slug = "photovoltaique"
    form_class = PhotovoltaiqueForm
    CODE_MATRIX = {
        ("lt_300kWc", "sol"): "non_soumis",
        ("lt_300kWc", "aire_arti"): "non_soumis",
        ("lt_300kWc", "aire_non_arti"): "non_soumis",
        ("lt_300kWc", "batiment_clos"): "non_soumis",
        ("lt_300kWc", "batiment_ouvert"): "non_soumis",
        ("lt_300kWc", "aucun"): "non_soumis",
        ("300_3000kWc", "sol"): "cas_par_cas_sol",
        ("300_3000kWc", "aire_arti"): "non_soumis_ombriere",
        ("300_3000kWc", "aire_non_arti"): "cas_par_cas_ombriere",
        ("300_3000kWc", "batiment_clos"): "non_soumis_toiture",
        ("300_3000kWc", "batiment_ouvert"): "cas_par_cas_toiture",
        ("300_3000kWc", "aucun"): "non_soumis",
        ("gte_3000kWc", "sol"): "systematique_sol",
        ("gte_3000kWc", "aire_arti"): "non_soumis_ombriere",
        ("gte_3000kWc", "aire_non_arti"): "cas_par_cas_ombriere",
        ("gte_3000kWc", "batiment_clos"): "non_soumis_toiture",
        ("gte_3000kWc", "batiment_ouvert"): "systematique_toiture",
        ("gte_3000kWc", "aucun"): "non_soumis",
    }
    RESULT_MATRIX = {
        "non_soumis_ombriere": "non_soumis",
        "non_soumis_toiture": "non_soumis",
        "cas_par_cas_sol": "cas_par_cas",
        "cas_par_cas_toiture": "cas_par_cas",
        "cas_par_cas_ombriere": "cas_par_cas",
        "systematique_sol": "systematique",
        "systematique_toiture": "systematique",
    }

    def get_catalog_data(self):
        catalog = super().get_catalog_data()
        # Django templates cannot read keys containing a dash
        puissance = self.catalog.get("evalenv_rubrique_30-puissance")
        catalog["photovoltaic_power_over_3000kw"] = puissance == "gte_3000kWc"
        return catalog

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        puissance = form.cleaned_data.get("puissance")
        localisation = form.cleaned_data.get("localisation")
        return puissance, localisation


class StationnementChoices(EnrichedChoices):
    lt_50 = {
        "label": "Aucun stationnement ou moins de 50 unités",
        "display_label": "0 à 49 unités",
    }
    public = {
        "label": "50 unités ou plus, dont au moins une ouverte au public",
        "help_text": "Dès lors que les emplacements sont ouverts à tous, y compris s'ils sont payants ou fermés la "
        "nuit, ou réservés aux clients d'un commerce ou d'un établissement recevant du public",
        "display_label": "≥ 50 unités dont au moins une est ouverte au public",
    }
    private = {
        "label": "50 unités ou plus, entièrement privées",
        "help_text": """Emplacements attachés à des logements ou réservés aux employés d'une entreprise""",
        "display_label": "≥ 50 unités privées",
    }


class EmplacementsDepotChoices(EnrichedChoices):
    lt_50 = {
        "label": "Aucune ou moins de 50",
        "display_label": "0 à 49 unités",
    }
    gte_50 = {
        "label": "50 ou plus",
        "display_label": "≥ 50 unités",
    }


class AireDeStationnementForm(OptionalFormMixin, forms.Form):
    prefix = "evalenv_rubrique_41"

    activate = forms.BooleanField(
        label="Aire de stationnement et dépôt de véhicules",
        help_text="Rubrique 41 de l'évaluation environnementale",
        required=True,
        widget=forms.CheckboxInput,
    )
    stationnement = DisplayChoiceField(
        label="Stationnement, hors dépôt de véhicules",
        help_text="""Cumul du nombre d'unités autorisés depuis le 16 mai 2017""",
        display_label="Aire de stationnement :",
        required=True,
        widget=forms.RadioSelect,
        choices=StationnementChoices,
        get_display_value=extract_display_function(StationnementChoices),
    )
    nb_depot = DisplayChoiceField(
        label="Nombre d'emplacements destinés au dépôt de véhicules",
        help_text="""
            Garage collectif de résidence mobile de loisir, concession, flotte de véhicules.<br/>
            Cumul autorisé depuis le 16 mai 2017
        """,
        display_label="Nombre total d'unités du dépôt de véhicules :",
        required=True,
        widget=forms.RadioSelect,
        choices=EmplacementsDepotChoices,
        get_display_value=extract_display_function(EmplacementsDepotChoices),
    )


class AireDeStationnement(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 41 (stationnement)"
    slug = "aire_de_stationnement"
    form_class = AireDeStationnementForm
    CODE_MATRIX = {
        ("lt_50", "lt_50"): "non_soumis",
        ("public", "lt_50"): "cas_par_cas",
        ("private", "lt_50"): "non_soumis",
        ("lt_50", "gte_50"): "cas_par_cas",
        ("public", "gte_50"): "cas_par_cas",
        ("private", "gte_50"): "cas_par_cas",
    }

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        stationnement = form.cleaned_data.get("stationnement")
        nb_depot = form.cleaned_data.get("nb_depot")
        return stationnement, nb_depot


NB_EMPLACEMENTS_CAMPING_CHOICES = (
    ("0_6", "0 à 6"),
    ("7_199", "7 à 199"),
    ("gte_200", "200 ou plus"),
)


class CampingForm(OptionalFormMixin, forms.Form):
    prefix = "evalenv_rubrique_42"

    activate = forms.BooleanField(
        label="Camping",
        help_text="Rubrique 42 de l'évaluation environnementale",
        required=True,
        widget=forms.CheckboxInput,
    )
    nb_emplacements = DisplayChoiceField(
        label="Nombre total d'emplacements",
        help_text="""
            De tentes, caravanes, résidences mobiles ou habitations légères de loisirs.
            Cumul autorisé après le 16 mai 2017.
        """,
        required=True,
        widget=forms.RadioSelect,
        choices=NB_EMPLACEMENTS_CAMPING_CHOICES,
        display_label="Nombre total d'emplacements camping :",
    )


class Camping(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 42 (camping)"
    slug = "camping"
    form_class = CampingForm
    CODE_MATRIX = {
        "0_6": "non_soumis",
        "7_199": "cas_par_cas",
        "gte_200": "systematique",
    }

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        nb_emplacements = form.cleaned_data.get("nb_emplacements")
        return nb_emplacements


class TypeEquipementChoices(EnrichedChoices):
    sport = {
        "label": "Équipement sportif",
        "help_text": "Y compris terrain de golf de moins de 4 ha",
    }
    loisir = "Parc de loisirs"
    culture = "Équipement culturel"
    golf_grand = "Terrain de golf et aménagements associés de 4 ha ou plus"
    parc_attraction = "Parc d’attractions à thème ou attraction fixe"
    piste = "Piste permanente pour véhicules motorisés (courses, essais, loisirs)"
    autre = {
        "label": "Aucun de ces types",
        "display_value": "Ni parc de loisirs, ni équipement sportif ou culturel",
    }


CAPACITE_ACCUEIL_CHOICES = (
    ("lt_1000", "0 à 999 personnes"),
    ("gte_1000", "1 000 personnes ou plus"),
)


class EquipementSportifForm(OptionalFormMixin, forms.Form):
    prefix = "evalenv_rubrique_44"

    activate = forms.BooleanField(
        label="Équipement de sport, de loisirs ou culturel",
        help_text="Rubrique 44 de l'évaluation environnementale",
        required=True,
        widget=forms.CheckboxInput,
    )
    type = DisplayChoiceField(
        label="Type d'équipement",
        required=True,
        widget=forms.RadioSelect,
        choices=TypeEquipementChoices,
    )
    capacite_accueil = forms.ChoiceField(
        label="Capacité d'accueil",
        required=True,
        widget=forms.RadioSelect,
        choices=CAPACITE_ACCUEIL_CHOICES,
    )


class EquipementSportif(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 44 (équipement sportif)"
    slug = "sport_loisir_culture"
    form_class = EquipementSportifForm
    CODE_MATRIX = {
        # "autre" is always non_soumis
        ("lt_1000", "autre"): "non_soumis",
        ("gte_1000", "autre"): "non_soumis",
        # for these equipments, result is cas_par_cas if capacity >= 1000:
        ("lt_1000", "sport"): "non_soumis_lt1000",
        ("lt_1000", "loisir"): "non_soumis_lt1000",
        ("lt_1000", "culture"): "non_soumis_lt1000",
        ("gte_1000", "sport"): "cas_par_cas",
        ("gte_1000", "loisir"): "cas_par_cas",
        ("gte_1000", "culture"): "cas_par_cas",
        # for these equipment types, result is cas_par_cas regardless of capacity:
        ("lt_1000", "golf_grand"): "cas_par_cas_cas_par_cas_attraction_piste_golf",
        ("lt_1000", "parc_attraction"): "cas_par_cas_cas_par_cas_attraction_piste_golf",
        ("lt_1000", "piste"): "cas_par_cas_cas_par_cas_attraction_piste_golf",
        ("gte_1000", "golf_grand"): "cas_par_cas_cas_par_cas_attraction_piste_golf",
        (
            "gte_1000",
            "parc_attraction",
        ): "cas_par_cas_cas_par_cas_attraction_piste_golf",
        ("gte_1000", "piste"): "cas_par_cas_cas_par_cas_attraction_piste_golf",
    }
    RESULT_MATRIX = {
        "non_soumis_lt1000": "non_soumis",
        "cas_par_cas_attraction_piste_golf": "cas_par_cas",
    }

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        capacite_accueil = form.cleaned_data.get("capacite_accueil")
        type = form.cleaned_data.get("type")
        return capacite_accueil, type


DEFRICHEMENT_DEBOISEMENT_CHOICE = (
    ("lt_05ha", "Moins de 0,5 ha"),
    ("gte_05ha", "0,5 ha ou plus"),
)

PREMIER_BOISEMENT_CHOICE = DEFRICHEMENT_DEBOISEMENT_CHOICE


class DefrichementBoisementForm(OptionalFormMixin, forms.Form):
    prefix = "evalenv_rubrique_47"

    activate = forms.BooleanField(
        label="Défrichement, déboisement ou boisement",
        help_text="""Rubrique 47 de l'évaluation environnementale<br>
            Cumul autorisé depuis le 16 mai 2017. Compter la superficie totale, même fragmentée.""",
        required=True,
        widget=forms.CheckboxInput,
    )
    defrichement_deboisement = DisplayChoiceField(
        label="Défrichement ou déboisement",
        help_text="""
            Toute opération volontaire (coupe rase, dessouchage…) ayant pour effet de détruire l’état boisé d’un terrain
            (qu’il soit à usage forestier ou non), et qui en change la destination : mise en culture, habitation, activité tertiaire…
            Voir <a href="https://www.ecologie.gouv.fr/sites/default/files/publications/%C3%89valuation%20environnementale%20des%20projets%20%E2%80%93%20Guide%20de%20lecture%20de%20la%20nomenclature.pdf" target="_blank" rel="noopener">
            guide de la nomenclature p. 58</a>.
        """,  # noqa
        required=True,
        widget=forms.RadioSelect,
        choices=DEFRICHEMENT_DEBOISEMENT_CHOICE,
    )
    premier_boisement = DisplayChoiceField(
        label="Premier boisement",
        help_text="""
            Ne concerne pas le reboisement de terrains qui étaient antérieurement à l'état boisé.
        """,
        required=True,
        widget=forms.RadioSelect,
        choices=PREMIER_BOISEMENT_CHOICE,
    )


class DefrichementDeboisement(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 47 (déboisement)"
    slug = "defrichement_deboisement"
    form_class = DefrichementBoisementForm
    CODE_MATRIX = {
        "lt_05ha": "non_soumis",
        "gte_05ha": "cas_par_cas",
    }

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        defrichement_deboisement = form.cleaned_data.get("defrichement_deboisement")
        return defrichement_deboisement


class PremierBoisement(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Rubrique 47 (premier boisement)"
    slug = "premier_boisement"
    form_class = DefrichementBoisementForm
    CODE_MATRIX = {
        "lt_05ha": "non_soumis",
        "gte_05ha": "cas_par_cas",
    }

    def get_result_data(self):
        form = self.get_form()
        form.is_valid()
        premier_boisement = form.cleaned_data.get("premier_boisement")
        return premier_boisement


ICPE_PROJET_CREATION = "creation"
ICPE_PROJET_MODIF_AVEC_PAC = "modif_avec_pac"
ICPE_PROJET_MODIF_SANS_PAC = "modif_sans_pac"
ICPE_PROJET_AUCUN = "aucun"

ICPE_PROJET_CHOICES = (
    (ICPE_PROJET_CREATION, "Oui, il crée une nouvelle ICPE"),
    (
        ICPE_PROJET_MODIF_AVEC_PAC,
        "Oui, il modifie une ICPE existante, avec dépôt d'un dossier de porter à connaissance",
    ),
    (
        ICPE_PROJET_MODIF_SANS_PAC,
        "Oui, il modifie une ICPE existante, sans nécessité d'un dossier",
    ),
    (ICPE_PROJET_AUCUN, "Non, aucune ICPE"),
)

ICPE_REGIME_ENREGISTREMENT = "enregistrement"
ICPE_REGIME_DECLARATION = "declaration"
ICPE_REGIME_INCONNU = "inconnu"
ICPE_REGIME_AUCUN = "aucun"

ICPE_REGIME_CHOICES = (
    (ICPE_REGIME_ENREGISTREMENT, "ICPE-E : soumise à enregistrement"),
    (ICPE_REGIME_DECLARATION, "ICPE-D : soumise à déclaration"),
    (
        ICPE_REGIME_INCONNU,
        "Il s'agit d'une ICPE mais je ne connais pas son régime de classement",
    ),
    (ICPE_REGIME_AUCUN, "Aucune ICPE"),
)

ICPE_REGIME_HELP_TEXT = (
    "Les ICPE soumises à autorisation (A) ne sont pas traitées par le simulateur, "
    "car elles correspondent à des projets complexes et de grande envergure, au traitement "
    "administratif souvent spécifique.<br><br>"
    "Si le projet modifie le régime de classement ICPE de l'installation, "
    "choisir celui qu'aurait l'installation une fois le projet réalisé"
)


class ICPEForm(OptionalFormMixin, forms.Form):
    is_staff_only = True
    prefix = "evalenv_icpe"

    activate = forms.BooleanField(
        label="Installation classée (ICPE)",
        help_text="À noter : ce simulateur détermine les procédures à suivre <b>en fonction</b> "
        "du statut ICPE du projet. Il ne permet pas encore de déterminer <b>si</b> le projet "
        "est soumis à ICPE.",
        required=True,
        widget=forms.CheckboxInput,
    )
    icpe_projet = DisplayChoiceField(
        label="Le projet porte-t-il sur une installation classée pour la protection "
        "de l'environnement (ICPE) ?",
        required=True,
        widget=forms.RadioSelect,
        choices=ICPE_PROJET_CHOICES,
    )
    icpe_regime = DisplayChoiceField(
        label="Quel est le régime de classement de l'ICPE ?",
        help_text=ICPE_REGIME_HELP_TEXT,
        required=True,
        widget=forms.RadioSelect,
        choices=ICPE_REGIME_CHOICES,
        get_display_value=lambda value: (
            "Inconnu"
            if value == ICPE_REGIME_INCONNU
            else dict(ICPE_REGIME_CHOICES).get(value)
        ),
        display_help_text="À l'issue du projet",
    )

    def clean(self):
        cleaned_data = super().clean()
        icpe_projet = cleaned_data.get("icpe_projet")
        icpe_regime = cleaned_data.get("icpe_regime")

        if (
            icpe_projet == ICPE_PROJET_AUCUN
            and icpe_regime
            and icpe_regime != ICPE_REGIME_AUCUN
        ):
            self.add_error(
                "icpe_projet",
                "Le choix « Non, aucune ICPE » est incompatible avec la réponse "
                "plus bas qui indique qu'il s'agit d'une ICPE. "
                "Modifier l'une ou l'autre des réponses.",
            )

        if (
            icpe_projet
            and icpe_projet != ICPE_PROJET_AUCUN
            and icpe_regime == ICPE_REGIME_AUCUN
        ):
            self.add_error(
                "icpe_regime",
                "Le choix « Aucune ICPE » est incompatible avec la réponse "
                "plus haut qui indique qu'il s'agit d'une ICPE. "
                "Modifier l'une ou l'autre des réponses.",
            )

        return cleaned_data


ICPE_CAS_PAR_CAS_ACTIONS = {
    TO_ADD: {
        "mention_arrete_icpe_e",
        "suspension_delai_icpe",
        "depot_dossier_icpe",
        "pc_icpe_e",
        "non_depot_lse",
    },
    TO_SUBTRACT: {"depot_dossier_lse", "mention_arrete_lse", "depot_pac_lse"},
}

ICPE_NON_SOUMIS_ACTIONS = {
    TO_ADD: {"pc_icpe_d", "depot_dossier_icpe"},
}
ICPE_NON_SOUMIS_DECLARATION_ACTIONS = {
    TO_ADD: {"pc_icpe_d", "depot_dossier_icpe", "non_depot_lse"},
    TO_SUBTRACT: {"depot_pac_lse", "depot_dossier_lse", "mention_arrete_lse"},
}

ICPE_A_VERIFIER_ACTIONS = {
    TO_ADD: {
        "mention_arrete_icpe_e",
        "suspension_delai_icpe",
        "depot_dossier_icpe",
        "pc_icpe_inconnu",
        "non_depot_lse",
    },
    TO_SUBTRACT: {"depot_dossier_lse", "mention_arrete_lse", "depot_pac_lse"},
}


class ICPE(ActionsToTakeMixin, SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > ICPE"
    slug = "icpe"
    form_class = ICPEForm

    CODES = ["cas_par_cas_icpe", "non_soumis", "a_verifier"]

    CODE_MATRIX = {
        (ICPE_PROJET_CREATION, ICPE_REGIME_ENREGISTREMENT): "cas_par_cas",
        (
            ICPE_PROJET_CREATION,
            ICPE_REGIME_DECLARATION,
        ): "non_soumis_declaration_creation",
        (ICPE_PROJET_CREATION, ICPE_REGIME_INCONNU): "a_verifier",
        (ICPE_PROJET_MODIF_AVEC_PAC, ICPE_REGIME_ENREGISTREMENT): "cas_par_cas_modif",
        (
            ICPE_PROJET_MODIF_AVEC_PAC,
            ICPE_REGIME_DECLARATION,
        ): "non_soumis_declaration_modif",
        (ICPE_PROJET_MODIF_AVEC_PAC, ICPE_REGIME_INCONNU): "a_verifier_modif",
        (ICPE_PROJET_MODIF_SANS_PAC, ICPE_REGIME_ENREGISTREMENT): "non_soumis",
        (
            ICPE_PROJET_MODIF_SANS_PAC,
            ICPE_REGIME_DECLARATION,
        ): "non_soumis",
        (ICPE_PROJET_MODIF_SANS_PAC, ICPE_REGIME_INCONNU): "a_verifier",
        (ICPE_PROJET_AUCUN, ICPE_REGIME_AUCUN): "non_soumis",
    }
    RESULT_MATRIX = {
        "cas_par_cas": "cas_par_cas_icpe",
        "cas_par_cas_modif": "cas_par_cas_icpe",
        "non_soumis_declaration_creation": "non_soumis",
        "non_soumis_declaration_modif": "non_soumis",
        "a_verifier_modif": "a_verifier",
    }

    CODE_TO_ACTIONS_TO_TAKE_MATRIX = {
        "cas_par_cas": ICPE_CAS_PAR_CAS_ACTIONS,
        "cas_par_cas_modif": {
            **ICPE_CAS_PAR_CAS_ACTIONS,
            TO_SUBTRACT: ICPE_CAS_PAR_CAS_ACTIONS[TO_SUBTRACT] | {"pc_ein"},
        },
        "non_soumis_declaration_creation": ICPE_NON_SOUMIS_DECLARATION_ACTIONS,
        "non_soumis_declaration_modif": {
            **ICPE_NON_SOUMIS_DECLARATION_ACTIONS,
            TO_SUBTRACT: ICPE_NON_SOUMIS_DECLARATION_ACTIONS[TO_SUBTRACT] | {"pc_ein"},
        },
        "a_verifier": ICPE_A_VERIFIER_ACTIONS,
        "a_verifier_modif": {
            **ICPE_A_VERIFIER_ACTIONS,
            TO_SUBTRACT: ICPE_A_VERIFIER_ACTIONS[TO_SUBTRACT] | {"pc_ein"},
        },
    }

    def get_actions_to_take(self) -> dict[str, set[str]]:
        return self.CODE_TO_ACTIONS_TO_TAKE_MATRIX.get(self._result_code, {})

    @cached_property
    def _form_data(self):
        form = self.get_form()
        if form and form.is_valid():
            return form.cleaned_data
        return {}

    @property
    def icpe_projet(self):
        return self._form_data.get("icpe_projet")

    @property
    def icpe_regime(self):
        return self._form_data.get("icpe_regime")

    @property
    def is_a_verifier_creation(self):
        return (
            self.result_code == "a_verifier"
            and self.icpe_projet == ICPE_PROJET_CREATION
        )

    @property
    def is_a_verifier_modif(self):
        return self.result_code == "a_verifier_modif" or (
            self.icpe_projet == ICPE_PROJET_MODIF_SANS_PAC
            and self.icpe_regime == ICPE_REGIME_INCONNU
        )

    def get_catalog_data(self):
        data = super().get_catalog_data()
        if self.icpe_regime is not None:
            data["icpe_regime"] = self.icpe_regime
        if self.icpe_projet is not None:
            data["icpe_projet"] = self.icpe_projet
        return data

    def get_result_data(self):
        return self.icpe_projet, self.icpe_regime


class OtherCriteria(SelfDeclarationMixin, CriterionEvaluator):
    choice_label = "Éval Env > Autres rubriques"
    slug = "autres_rubriques"

    CODES = ["non_disponible"]

    def evaluate(self):
        self._result_code, self._result = RESULTS.non_disponible, RESULTS.non_disponible

    def should_be_displayed(self):
        optional_criteria = self.moulinette.eval_env.get_optional_criteria()
        return not bool(optional_criteria)
