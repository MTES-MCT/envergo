import factory
from django.contrib.gis.geos import MultiPolygon, Polygon
from factory.django import DjangoModelFactory

from envergo.demarchenumerique.tests.factories import DemarcheConfigFactory
from envergo.geodata.constants import EPSG_WGS84
from envergo.geodata.models import MAP_TYPES
from envergo.geodata.tests.factories import DepartmentFactory, MapFactory
from envergo.moulinette.models import (
    ActionToTake,
    ConfigAmenagement,
    ConfigHaie,
    ConfigHaieArea,
    Criterion,
    MoulinetteTemplate,
    Perimeter,
    Regulation,
)

# Covers the default HedgeFactory hedge, near Montpellier.
AROUND_DEFAULT_HEDGE = MultiPolygon(
    Polygon(((3.5, 43.6), (3.7, 43.6), (3.7, 43.8), (3.5, 43.8), (3.5, 43.6))),
    srid=EPSG_WGS84,
)

# Shares the eastern edge of AROUND_DEFAULT_HEDGE.
EAST_OF_DEFAULT_AREA = MultiPolygon(
    Polygon(((3.7, 43.6), (3.9, 43.6), (3.9, 43.8), (3.7, 43.8), (3.7, 43.6))),
    srid=EPSG_WGS84,
)

# A hedge in Vienne, outside AROUND_DEFAULT_HEDGE.
OUTSIDE_DEFAULT_AREA = [{"lat": 47.0, "lng": 0.5}, {"lat": 47.001, "lng": 0.501}]

# A hedge running east out of AROUND_DEFAULT_HEDGE into EAST_OF_DEFAULT_AREA.
CROSSING_DEFAULT_AREA = [{"lat": 43.7, "lng": 3.65}, {"lat": 43.7, "lng": 3.75}]


class ConfigAmenagementFactory(DjangoModelFactory):
    class Meta:
        model = ConfigAmenagement

    department = factory.SubFactory(DepartmentFactory)
    is_activated = True
    regulations_available = ["loi_sur_leau", "sage", "natura2000", "eval_env"]
    validity_range = None
    lse_contact_ddtm = "Contact DDTM"
    n2000_contact_ddtm_info = "Contact N2000 info"
    n2000_contact_ddtm_instruction = "Contact N2000 instruction"
    n2000_procedure_ein = "Procédure EIN"
    evalenv_procedure_casparcas = "Procédure cas par cas"


class MoulinetteTemplateFactory(DjangoModelFactory):
    class Meta:
        model = MoulinetteTemplate

    config = factory.SubFactory(ConfigAmenagementFactory)
    content = factory.Faker("text")


class RegulationFactory(DjangoModelFactory):
    class Meta:
        model = Regulation

    regulation = "loi_sur_leau"
    evaluator = "envergo.moulinette.regulations.AmenagementRegulationEvaluator"
    has_perimeters = False


class HaieRegulationFactory(DjangoModelFactory):
    class Meta:
        model = Regulation

    regulation = "ep"
    evaluator = "envergo.moulinette.regulations.HaieRegulationEvaluator"
    has_perimeters = False


class ActionToTakeFactory(DjangoModelFactory):
    class Meta:
        model = ActionToTake
        django_get_or_create = ("slug",)

    slug = "mention_arrete_lse"
    type = "action"
    target = "instructor"
    order = factory.Sequence(lambda n: n + 1)
    label = factory.LazyAttribute(lambda o: o.slug.replace("_", " ").capitalize())
    details = factory.LazyAttribute(
        lambda o: f"moulinette/actions_to_take/{o.slug}.html"
    )


class CriterionFactory(DjangoModelFactory):
    class Meta:
        model = Criterion

    title = "Zone humide"
    backend_title = "Zone humide"
    regulation = factory.SubFactory(RegulationFactory)
    activation_map = factory.SubFactory(MapFactory)
    evaluator = "envergo.moulinette.regulations.loisurleau.ZoneHumide"


class PerimeterFactory(DjangoModelFactory):
    class Meta:
        model = Perimeter
        skip_postgeneration_save = True

    name = "Loi sur l'eau Zone humide"
    activation_map = factory.SubFactory(MapFactory)
    is_activated = True

    @factory.post_generation
    def regulations(self, create, extracted, **kwargs):
        if not create or not extracted:
            # Simple build, or nothing to add, do nothing.
            return

        # Add the iterable of groups using bulk addition
        self.regulations.add(*extracted)


class DCConfigHaieFactory(DjangoModelFactory):
    class Meta:
        model = ConfigHaie

    department = factory.SubFactory(DepartmentFactory)
    is_activated = True
    single_procedure = False
    validity_range = None
    regulations_available = [
        "conditionnalite_pac",
        "ep",
        "natura2000_haie",
        "alignement_arbres",
        "urbanisme_haie",
        "reserves_naturelles",
        "code_rural_haie",
        "regime_unique_haie",
        "sites_proteges_haie",
        "sites_inscrits_haie",
        "sites_classes_haie",
        "protection_captages",
        "loi_sur_leau_haie",
    ]
    aa_l3503_handling = "not_handled"
    aa_l3503_contact_info = "<p>À compléter</p>"
    demarche_numerique_config = factory.SubFactory(DemarcheConfigFactory)


class RUConfigHaieFactory(DCConfigHaieFactory):
    single_procedure = True
    guh_email = "guh@example.com"
    guh_phone = "+33323246400"
    guh_address = "50, Bd de Lyon\n02011 LAON"
    single_procedure_settings = {
        "coeff_compensation": {
            "default": {
                "X_densite": 60,
                "R1_buissonnante_HD": 1.5,
                "R2_buissonnante_LD": 1.5,
                "R3_arbustive_HD": 1.5,
                "R4_arbustive_LD": 1.5,
                "R5_arboree_HD": 1.5,
                "R6_arboree_LD": 1.5,
            }
        }
    }


class ConfigHaieAreaFactory(DjangoModelFactory):
    """An area whose single zone covers the default HedgeFactory hedge."""

    class Meta:
        model = ConfigHaieArea

    config = factory.SubFactory(DCConfigHaieFactory)
    map = factory.SubFactory(
        MapFactory,
        map_type=MAP_TYPES.config_area,
        zones__geometry=AROUND_DEFAULT_HEDGE,
    )
    prohibition_range = None
