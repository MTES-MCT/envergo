from django.utils.functional import cached_property

from envergo.geodata.models import Zone


class HedgeSettings:
    """The settings of a haie config, resolved for each of the given hedges.

    A config area overrides department settings over its map. A hedge takes the
    value of every area its line crosses. It also takes the department value
    when part of the line lies outside those areas.
    """

    def __init__(self, config, hedges):
        self.config = config
        self.hedges = hedges

    def values_by_hedge(self, setting):
        """Map each hedge id to its (value, area) pairs for `setting`.

        Values come from the areas its line crosses, plus the department when
        they do not cover it. The department's value comes with None as its area.

        `setting` is a field name shared by the config and its areas. An area
        leaving it blank does not count.
        """
        department_value = getattr(self.config, setting)
        setting_areas = self.areas_filling(setting)

        lines = {hedge.id: hedge.geos_geometry for hedge in self.hedges}
        area_map_ids = [area.map_id for area in setting_areas]
        maps_by_hedge = Zone.objects.find_intersecting_maps(lines, area_map_ids)

        values = {}
        for hedge in self.hedges:
            crossed_maps = maps_by_hedge[hedge.id]

            hedge_values = [
                (getattr(area, setting), area)
                for area in setting_areas
                if area.map_id in crossed_maps.map_ids
            ]
            if not crossed_maps.fully_covered:
                hedge_values.append((department_value, None))

            values[hedge.id] = hedge_values

        return values

    def areas_filling(self, setting):
        """The config's areas that set a value for `setting`."""
        return [area for area in self.areas if getattr(area, setting)]

    @cached_property
    def areas(self):
        """The config's areas, loaded once whatever the number of settings read."""
        areas = self.config.areas.select_related("map").defer("map__geometry")
        return list(areas.order_by("id"))
