import logging

from django.utils.functional import cached_property

from envergo.geodata.models import Zone
from envergo.moulinette.prohibition_period import ProhibitionPeriod

logger = logging.getLogger(__name__)


class HedgeSettings:
    """The settings of a haie config, resolved for each of the given hedges.

    A config area overrides department settings over a geographical area. This
    class matches hedges (their centroids) with actual local settings.
    """

    def __init__(self, config, hedges):
        self.config = config
        self.hedges = hedges

    @property
    def prohibition_period(self):
        """The date range where destroying hedges is forbidden.

        The period covering every hedge's period, or the department's without hedges.
        """
        if not self.hedges:
            return ProhibitionPeriod.from_range(self.config.prohibition_range)

        ranges = self.value_by_hedge("prohibition_range").values()
        periods = [
            ProhibitionPeriod.from_range(prohibition_range)
            for prohibition_range in ranges
        ]
        return ProhibitionPeriod.covering(periods)

    def value_by_hedge(self, setting):
        """Map each hedge id to its value of `setting`, from its area or the department.

        `setting` is a field name shared by the config and its areas.
        """
        department_value = getattr(self.config, setting)

        values = {}
        for hedge in self.hedges:
            area = self.overriding_area(hedge.id, setting)
            if area:
                values[hedge.id] = getattr(area, setting)
            else:
                values[hedge.id] = department_value

        return values

    def overriding_area(self, hedge_id, setting):
        """The covering area that fills `setting` in for this hedge, or None.

        Overlapping areas are a data error. It is reported and the lowest id wins.
        """
        covering_areas = self.covering_areas_by_hedge.get(hedge_id, [])
        setting_areas = [
            area for area in covering_areas if getattr(area, setting) is not None
        ]

        if len(setting_areas) > 1:
            self.report_overlap(hedge_id, setting, setting_areas)

        return setting_areas[0] if setting_areas else None

    def report_overlap(self, hedge_id, setting, areas):
        """Log areas that set the same setting over one hedge, which Sentry receives."""
        logger.error(
            "Config areas %s overlap on hedge %s for setting %s in config %s",
            [area.id for area in areas],
            hedge_id,
            setting,
            self.config.id,
        )

    @cached_property
    def covering_areas_by_hedge(self):
        """Each hedge id's covering areas, lowest id first.

        Hedges outside every area are absent. One query loads the areas and one
        finds those covering every hedge, whatever the number of settings read.
        """
        if not self.hedges:
            return {}

        areas = list(self.config.areas.order_by("id"))
        if not areas:
            return {}

        centroids = {hedge.id: hedge.geos_centroid for hedge in self.hedges}
        area_map_ids = [area.map_id for area in areas]
        map_ids_by_hedge = Zone.objects.find_covering_maps(centroids, area_map_ids)

        covering_areas_by_hedge = {}
        for hedge_id, map_ids in map_ids_by_hedge.items():
            covering_areas_by_hedge[hedge_id] = [
                area for area in areas if area.map_id in map_ids
            ]

        return covering_areas_by_hedge
