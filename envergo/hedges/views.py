import json
import logging
from urllib.parse import urlparse

from django.contrib.gis.db.models.functions import Centroid
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import DetailView
from django.views.generic.edit import FormMixin, FormView
from django_ratelimit.decorators import ratelimit

from envergo.analytics.utils import update_url_with_matomo_params
from envergo.decorators.csp import csp_override, csp_report_only_override
from envergo.geodata.constants import EPSG_WGS84
from envergo.geodata.models import Department
from envergo.hedges.forms import (
    HedgeEntryForm,
    HedgeToPlantPropertiesRegimeUniqueForm,
    HedgeToRemovePropertiesRegimeUniqueForm,
)
from envergo.hedges.models import HedgeCategory, HedgeData, HedgesMapMode
from envergo.hedges.services import PlantationEvaluator
from envergo.moulinette.models import ConfigHaie
from envergo.moulinette.views import MoulinetteMixin, PetitionProjectContextMixin
from envergo.petitions.models import UNSUBMITTED_DOSSIER_STATES, PetitionProject

logger = logging.getLogger(__name__)


def get_department_centroid(department):
    """Return the department centroid as WGS84 lat/lng, or None if unknown."""
    centroid = (
        Department.objects.filter(department=department)
        .annotate(centroid=Centroid("geometry"))
        .values_list("centroid", flat=True)
        .first()
    )
    if centroid is None:
        return None
    if centroid.srid != EPSG_WGS84:
        centroid = centroid.transform(EPSG_WGS84, clone=True)
    return {"lat": centroid.y, "lng": centroid.x}


# VueJS, in the full build, uses the `eval` js method to compile it's templates
# This make it incompatible with csp unless we allow "unsafe-eval", which makes csp
# pretty much useless.
# To fix the problem, we should use the runtime vue build that requires that all templates are pre-compiled into
# render functions
# A temporary fix is to disable csp for this page, which is not ideal.
@method_decorator(csp_override(config={}), name="get")
@method_decorator(csp_report_only_override(config={}), name="get")
@method_decorator(csp_override(config={}), name="post")
@method_decorator(csp_report_only_override(config={}), name="post")
@method_decorator(csrf_exempt, name="dispatch")
@method_decorator(xframe_options_sameorigin, name="dispatch")
class HedgeInput(MoulinetteMixin, PetitionProjectContextMixin, FormMixin, DetailView):
    """Create hedges to remove or to plant, or display them for edition."""

    template_name = "hedges/input.html"
    model = HedgeData
    context_object_name = "hedge_data"
    pk_url_kwarg = "id"

    def dispatch(self, request, *args, **kwargs):
        editable_modes = (HedgesMapMode.REMOVAL, HedgesMapMode.PLANTATION)
        if kwargs.get("mode") not in editable_modes:
            raise Http404("Unknown hedge input mode")
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        initial = super().get_initial()
        # The department is in the URL path, not in GET params. Inject it so
        # the moulinette can resolve its config in all request methods.
        initial.setdefault("department", self.kwargs.get("department", ""))
        return initial

    def get_object(self, queryset=None):
        try:
            return super().get_object(queryset)

        # This happens when no uuid is passed in the url
        except AttributeError:
            return None

    def get_conditions_url(self, mode):
        """Return the url computing the plantation conditions."""
        if mode != HedgesMapMode.PLANTATION:
            return ""
        return reverse("hedge_conditions", query=self.request.GET)

    def get_matomo_custom_url(self, mode):
        """Return the matomo custom url of the mode."""
        url_name = (
            "moulinette_saisie_p"
            if mode == HedgesMapMode.PLANTATION
            else "moulinette_saisie_d"
        )
        return self.request.build_absolute_uri(reverse(url_name))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        config = None
        department = self.kwargs.get("department", "")
        context["department"] = department
        if department:
            config = (
                ConfigHaie.objects.filter(department__department=department)
                # Filter by validity date
                # Note: moulinette is only valid for plantation view, where we pass
                # simulation parameters, but the moulinette object exists anyway and
                # the date defaults to today, which is what we want
                .valid_at(self.moulinette.date).first()
            )
            if config:
                context["department_centroid"] = get_department_centroid(department)
                context["config"] = config

        if config:
            plant_form, remove_form = config.get_hedge_properties_forms()
        else:
            # Without context, the form is presumed to be in « régime unique »
            plant_form = HedgeToPlantPropertiesRegimeUniqueForm(
                single_procedure=True, prefix="plantation"
            )
            remove_form = HedgeToRemovePropertiesRegimeUniqueForm(
                single_procedure=True, prefix="removal"
            )
        context["hedge_to_plant_data_form"] = plant_form
        context["hedge_to_remove_data_form"] = remove_form

        if self.object and self.moulinette.is_valid():
            plantation_evaluator = PlantationEvaluator(self.moulinette, self.object)
            context.update(plantation_evaluator.get_context())
        else:
            context["minimum_length_to_plant"] = 0

        if self.object:
            context["hedge_data"] = self.object.data
        else:
            context["hedge_data"] = []

        mode = self.kwargs["mode"]
        context["mode"] = mode
        context["matomo_custom_url"] = update_url_with_matomo_params(
            self.get_matomo_custom_url(mode), self.request
        )
        context["hedge_conditions_url"] = self.get_conditions_url(mode)
        context["is_alternative"] = bool(
            self.request.GET.get("project_reference", False)
        )
        context["HedgeCategory"] = HedgeCategory

        context.update(self.get_petition_project_context())
        return context

    def post(self, request, *args, **kwargs):
        # Snapshots are immutable: the id-based url is display-only. A shared
        # uuid must not let anyone overwrite hedges attached to a dossier.
        if kwargs.get("id"):
            return JsonResponse({"error": "Method not allowed"}, status=405)

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON data"}, status=400)

        if not isinstance(data, list) or not all(isinstance(h, dict) for h in data):
            return JsonResponse({"error": "Expected a list of hedges"}, status=400)

        config = self.moulinette.config
        validated_data = []
        for entry in data:
            form = HedgeEntryForm(data=entry, config=config)
            if not form.is_valid():
                return JsonResponse({"error": form.errors.get_json_data()}, status=400)
            validated_data.append(form.cleaned_data)

        try:
            hedge_data = HedgeData.objects.create(data=validated_data)
            response_data = {
                "input_id": str(hedge_data.id),
                "hedges_to_plant": len(hedge_data.hedges_to_plant()),
                "length_to_plant": hedge_data.length_to_plant(),
                "hedges_to_remove": len(hedge_data.hedges_to_remove()),
                "length_to_remove": hedge_data.length_to_remove(),
                "lineaire_detruit_pac": hedge_data.lineaire_detruit_pac_including_alignement(),
                "l350_3_to_remove": hedge_data.hedges_to_remove().l350_3().length,
                "hru_to_remove": hedge_data.hedges_to_remove().hru().length,
            }
            return JsonResponse(response_data, status=201)
        except Exception as e:
            logger.exception(e)
            return JsonResponse({"error": "An internal error has occurred"}, status=500)

    def log_moulinette_event(self, moulinette, context, **kwargs):
        return


class DossierHedgeMapMixin:
    """Display hedges of a dossier, read only, on a map."""

    template_name = "hedges/input.html"
    model = PetitionProject
    context_object_name = "petition_project"
    mode = HedgesMapMode.READ_ONLY

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .select_related("hedge_data", "department")
            .defer("department__geometry")
        )

    def get_hedge_source(self):
        """Return the object describing the displayed hedges: a dossier or a simulation."""
        return self.object

    def get_matomo_custom_url(self):
        return ""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        source = self.get_hedge_source()
        if source.config is None or source.hedge_data is None:
            raise Http404("Hedges cannot be displayed")

        department = source.department.department
        plant_form, remove_form = source.config.get_hedge_properties_forms()
        context.update(
            {
                "department": department,
                "department_centroid": get_department_centroid(department),
                "config": source.config,
                "hedge_to_plant_data_form": plant_form,
                "hedge_to_remove_data_form": remove_form,
                "hedge_data": source.hedge_data.data,
                "HedgeCategory": HedgeCategory,
                "mode": self.mode,
                "matomo_custom_url": update_url_with_matomo_params(
                    self.get_matomo_custom_url(), self.request
                ),
            }
        )
        return context


@method_decorator(csp_override(config={}), name="get")
@method_decorator(csp_report_only_override(config={}), name="get")
@method_decorator(xframe_options_sameorigin, name="dispatch")
class DossierHedgesView(DossierHedgeMapMixin, DetailView):
    """Display a read-only map of a dossier's hedges, with its plantation conditions.

    Meant to be embedded in a same-origin iframe, inside a modal."""

    slug_field = "reference"
    slug_url_kwarg = "reference"

    def get_matomo_custom_url(self):
        url_names = {
            "consultation": "petition_project_hedges",
            "instruction": "instructor_view_hedges",
        }
        url_name = url_names.get(self.request.GET.get("source"))
        if url_name is None:
            return ""
        return self.request.build_absolute_uri(reverse(url_name))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query = QueryDict(urlparse(self.get_hedge_source().moulinette_url).query)
        context["hedge_conditions_url"] = reverse("hedge_conditions", query=query)
        return context


class SimulationHedges(DossierHedgesView):
    """Display the hedges of an alternative simulation of a dossier.

    Restricted to the users allowed to see the dossier's alternatives.
    Meant to be embedded in a same-origin iframe, inside a modal.
    """

    def get_object(self, queryset=None):
        project = super().get_object(queryset)
        if not project.has_view_permission(self.request.user):
            raise PermissionDenied
        self.simulation = get_object_or_404(
            project.simulations, pk=self.kwargs["simulation_id"]
        )
        return project

    def get_hedge_source(self):
        return self.simulation


@method_decorator(csp_override(config={}), name="get")
@method_decorator(csp_report_only_override(config={}), name="get")
@method_decorator(xframe_options_sameorigin, name="dispatch")
@method_decorator(
    ratelimit(
        key="ip",
        rate="60/m",
        method=ratelimit.ALL,
        block=True,
    ),
    name="dispatch",
)
class PublicDossierHedgesView(DossierHedgeMapMixin, DetailView):
    """Display a public read-only map of a dossier's hedges.

    Meant to be a stand-alone page, iframe integration is not needed."""

    slug_field = "demarche_numerique_dossier_number"
    slug_url_kwarg = "demarche_numerique_dossier_number"

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .exclude(demarche_numerique_state__in=UNSUBMITTED_DOSSIER_STATES)
        )

    def get_matomo_custom_url(self):
        return self.request.build_absolute_uri(reverse("dossier_hedges_public_matomo"))


class HedgeConditionsView(MoulinetteMixin, FormView):
    def get_form_kwargs(self):
        """Return the moulinette form args.

        Even though the request is a POST, the moulinette arguments are passed
        in the GET parameters. That's why we had to override this method.
        """
        data = self.request.GET.dict()
        self.invalid_json = False
        if self.request.body:
            try:
                body = json.loads(self.request.body)
                data["haies"] = HedgeData(data=body)
            except json.JSONDecodeError:
                self.invalid_json = True
        kwargs = {
            "initial": self.get_initial(),
            "prefix": self.get_prefix(),
            "data": data,
        }
        return kwargs

    def get(self, request, *args, **kwargs):
        return JsonResponse({"error": "Method not allowed"}, status=405)

    def post(self, request, *args, **kwargs):
        if self.invalid_json:
            return JsonResponse({"error": "Invalid JSON data"}, status=400)

        if not self.moulinette.is_valid():
            return JsonResponse({"error": "Moulinette is not valid"}, status=400)

        try:
            evaluator = PlantationEvaluator(
                self.moulinette, self.moulinette.catalog["haies"]
            )
            evaluator.evaluate()
            return JsonResponse(evaluator.to_json(), status=200, safe=False)
        except Exception as e:
            logger.exception(e)
            return JsonResponse({"error": "An internal error has occurred"}, status=500)

    def log_moulinette_event(self, moulinette, context, **kwargs):
        return
