import logging
from collections import defaultdict
from datetime import timedelta
from typing import NamedTuple

from django.conf import settings
from django.contrib.gis.db import models as gis_models
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.measure import D
from django.contrib.postgres.fields import ArrayField
from django.core.files.storage import storages
from django.db import connection, models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from localflavor.fr.fr_department import DEPARTMENT_CHOICES_PER_REGION
from model_utils import Choices

logger = logging.getLogger(__name__)


#: A list of departments
DEPARTMENT_CHOICES = tuple(
    [(dep[0], f"{dep[1]} ({dep[0]})") for dep in DEPARTMENT_CHOICES_PER_REGION]
)

# Only the codes (01, 02…)
DEPARTMENT_CODES = [d[0] for d in DEPARTMENT_CHOICES]


MAP_TYPES = Choices(
    ("zone_humide", _("Zone humide")),
    ("zone_inondable", _("Zone inondable")),
    ("species", _("Espèces protégées")),
    ("species_legacy", _("Espèces protégées (historique)")),
    ("haies", "Haies"),
    ("density_reference", "Surface de référence du calcul de densité bocagère"),
    ("zonage", "Identifiant zonage"),
    ("zone_sensible_ep", "Zone sensible EP"),
    ("config_area", "Zone de paramétrage"),
)

# Sometimes, there are map with different certainty values.
# E.g "this map represents zones that are wetlands for certain.
# This other map represents zones that are *maybe* wetlands.
DATA_TYPES = Choices(
    ("certain", _("Certain")), ("uncertain", _("Uncertain")), ("forbidden", "Interdit")
)


STATUSES = Choices(
    ("success", _("Success")),
    ("partial_success", _("Partial success")),
    ("failure", _("Failure")),
)

LINE_STATUSES = Choices(
    ("pending", _("Pending")),
    ("success", _("Success")),
    ("failure", _("Failure")),
)

# An import task (and its retry) never runs longer than this: a lease older than
# that belongs to a worker killed without its error callback (container restart).
IMPORT_LEASE = timedelta(seconds=2 * settings.CELERY_TASK_TIME_LIMIT)


class MapQuerySet(models.QuerySet):
    """Custom query set with common filters for maps."""

    def of_type(self, map_type):
        if map_type not in MAP_TYPES:
            raise ValueError(f"{map_type} is not an existing map type")

        return self.filter(map_type=map_type)

    def for_department(self, department_code):
        if department_code not in DEPARTMENT_CODES:
            raise ValueError(
                f"{department_code} doesn't seem to be a valid department code"
            )

        return self.filter(departments__contains=[department_code])


class Map(models.Model):
    """Holds a map file (shapefile / gpkg)."""

    name = models.CharField(_("Name"), max_length=256)
    display_name = models.CharField(_("Display name"), max_length=256, blank=True)
    source = models.URLField(_("Source"), max_length=2000, blank=True)
    display_for_user = models.BooleanField(_("Display for user?"), default=True)
    file = models.FileField(_("File"), upload_to="maps/")
    map_type = models.CharField(
        _("Map type"), max_length=50, choices=MAP_TYPES, blank=True
    )
    data_type = models.CharField(
        _("Data type"),
        max_length=20,
        choices=DATA_TYPES,
        default=DATA_TYPES.certain,
    )
    description = models.TextField(_("Description"))
    departments = ArrayField(
        verbose_name=_("Departments"),
        help_text=_("Select departments ids separated by commas"),
        null=True,
        blank=True,
        base_field=models.CharField(
            max_length=3,
            choices=DEPARTMENT_CHOICES,
        ),
    )
    # `geography=True`: query with __covers/__coveredby/__intersects, NOT
    # __contains/__within/__overlaps (silent cast to geometry bypasses the
    # GIST index → seq scans).
    geometry = gis_models.GeometryField(
        _("Simplified geometry"),
        help_text=_(
            """DO NOT EDIT! We cannot easily deactivate this edition widget,
            but if you use it, you will break Envergo.
            """
        ),
        geography=True,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(_("Date created"), default=timezone.now)
    expected_geometries = models.IntegerField(
        "Nb de formes (zones ou lignes) attendues", default=0
    )
    imported_geometries = models.IntegerField(
        "Nb de formes (zones ou lignes) importées", null=True, blank=True
    )
    import_status = models.CharField(
        _("Import status"), max_length=32, choices=STATUSES, null=True
    )
    import_date = models.DateTimeField(_("Latest status date"), null=True, blank=True)
    task_id = models.CharField(
        _("Celery task id"), max_length=256, null=True, blank=True
    )
    import_error_msg = models.TextField(_("Import error message"), blank=True)
    copy_to_staging = models.BooleanField(
        _("Copy to staging?"), help_text=_("Don't touch this please"), default=False
    )
    reference = models.CharField(
        "Référence",
        max_length=128,
        unique=True,
        null=True,
        blank=True,
        help_text="Identifiant unique utilisé pour les imports par lot",
    )
    import_batch = models.ForeignKey(
        "MapImportBatch",
        verbose_name="Importé par lot",
        related_name="maps",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    batch_created_at = models.DateTimeField("Créée par lot le", null=True, blank=True)
    batch_updated_at = models.DateTimeField(
        "Mise à jour par lot le", null=True, blank=True
    )
    objects = MapQuerySet.as_manager()

    class Meta:
        verbose_name = _("Map")
        verbose_name_plural = _("Maps")
        ordering = ["name"]
        indexes = [
            models.Index(fields=["map_type"]),
        ]

    def __str__(self):
        return self.name


def get_upload_storage():
    """Return the upload files storage.

    We cannot use a simple lambda because django migrations cannot serialize them.
    """
    return storages["upload"]


def batch_file_path(instance, filename):
    """Group a batch's map files under its own prefix.

    Batches routinely share filenames (one `haies_44.gpkg` per réglementation),
    and `AWS_S3_FILE_OVERWRITE=False` would otherwise scatter randomly
    suffixed duplicates across a single flat prefix.
    """
    return f"map_batches/{instance.batch_id}/{filename}"


class MapImportBatch(models.Model):
    """Holds a CSV file describing a batch of maps to create or update."""

    name = models.CharField("Nom", max_length=255, help_text="Nom pense-bête")
    csv_file = models.FileField(
        "Fichier CSV", upload_to="map_batches/csv/", storage=get_upload_storage
    )
    created_at = models.DateTimeField("Créé le", default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Créé par",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    import_status = models.CharField(
        "Statut de traitement du CSV",
        max_length=32,
        choices=STATUSES,
        null=True,
    )
    import_date = models.DateTimeField(
        "Date du dernier traitement", null=True, blank=True
    )
    # Lease of the running import: only the tasks of this run may update the batch.
    run_id = models.UUIDField("Traitement en cours", null=True, editable=False)
    run_updated_at = models.DateTimeField(
        "Dernière activité du traitement", null=True, editable=False
    )

    class Meta:
        verbose_name = "Lot d'import de cartes"
        verbose_name_plural = "Lots d'import de cartes"
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @property
    def is_running(self):
        """A run holds the batch, and its tasks are still alive."""
        return (
            self.run_id is not None
            and self.run_updated_at > timezone.now() - IMPORT_LEASE
        )

    @property
    def is_interrupted(self):
        """The run worker died without its error callback (e.g. container restart)."""
        return self.run_id is not None and not self.is_running

    @property
    def can_retry_failed_lines(self):
        """A batch processed but not fully imported can resume on its failed lines."""
        if self.is_running or not self.lines.exists():
            return False
        return self.is_interrupted or self.import_status in (
            STATUSES.partial_success,
            STATUSES.failure,
        )

    @property
    def import_summary(self):
        """Summary of the last run, followed by the outcome of each CSV line."""
        lines = list(self.lines.all())
        if not lines:
            return ""
        if lines[0].line_number == 0:
            header = "Aucune ligne importée, csv non valide."
            return "\n".join([header, lines[0].message])

        total = len(lines)
        pending = [line for line in lines if line.status == LINE_STATUSES.pending]
        if self.is_running:
            header = (
                f"Import en cours, {total - len(pending)}/{total} ligne(s) traitée(s)."
            )
        elif self.is_interrupted:
            header = (
                "Import interrompu de façon inattendue : le traitement s'est arrêté "
                "sans pouvoir enregistrer son résultat (ex. redémarrage du serveur), "
                f"{len(pending)} ligne(s) non traitée(s). Le lot peut être relancé."
            )
        elif self.import_status == STATUSES.failure and pending:
            # Lines run one at a time: the last settled one is the one that broke.
            settled = [
                position
                for position, line in enumerate(lines, start=1)
                if line.status != LINE_STATUSES.pending
            ]
            header = (
                f"Import interrompu à la ligne {max(settled, default=0)}/{total} "
                f"par une erreur inattendue, {len(pending)} ligne(s) non traitée(s)."
            )
        else:
            nb_success = sum(
                1 for line in lines if line.status == LINE_STATUSES.success
            )
            header = f"{nb_success}/{total} ligne(s) importée(s)."

        texts = []
        for position, line in enumerate(lines, start=1):
            if line.status == LINE_STATUSES.success:
                texts.append(
                    f"L'import {position}/{total} (ligne {line.line_number}) "
                    f"a réussi : '{line.reference}'."
                )
            elif line.status == LINE_STATUSES.failure:
                texts.append(
                    f"L'import {position}/{total} (ligne {line.line_number}) "
                    f"a échoué : {line.message}."
                )
        return "\n".join([header, *texts])


class MapImportBatchFile(models.Model):
    """A single map file (gpkg / zipped shapefile) uploaded for a batch."""

    batch = models.ForeignKey(
        MapImportBatch, related_name="files", on_delete=models.CASCADE
    )
    file = models.FileField(
        "Fichier", upload_to=batch_file_path, storage=get_upload_storage
    )
    name = models.CharField("Nom du fichier", max_length=1024)
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Fichier de lot d'import"
        verbose_name_plural = "Fichiers de lot d'import"
        unique_together = ("batch", "name")

    def __str__(self):
        return self.name


class MapImportBatchLine(models.Model):
    """Outcome of one CSV line of a batch import. Line 0 holds CSV-level errors."""

    batch = models.ForeignKey(
        MapImportBatch, related_name="lines", on_delete=models.CASCADE
    )
    line_number = models.PositiveIntegerField("Ligne du CSV")
    reference = models.CharField("Référence", max_length=255, blank=True)
    status = models.CharField(
        "Statut", max_length=32, choices=LINE_STATUSES, default=LINE_STATUSES.pending
    )
    message = models.TextField("Message", blank=True)
    updated_at = models.DateTimeField("Mis à jour le", auto_now=True)

    class Meta:
        verbose_name = "Ligne de lot d'import"
        verbose_name_plural = "Lignes de lot d'import"
        ordering = ["line_number"]
        unique_together = ("batch", "line_number")

    def __str__(self):
        return f"Ligne {self.line_number}"


class IntersectingMaps(NamedTuple):
    """The maps a line crosses, and whether together they cover all of it."""

    map_ids: set[int]
    fully_covered: bool


class ZoneManager(models.Manager):
    """Custom manager with helpers for optimizing Zone querying."""

    POINT_VALUE_TEMPLATE = "(%s, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography)"

    def lateral_zone_join(
        self, centroids, map_type, dept_code, lateral_filter, extra_params=()
    ):
        """Match each centroid to a zone in a single query, regardless of centroid count.

        This allows joining centroids (e.g from hedges) each with a zone, running
        a parameterized subquery for each centroid.

        For example, it builds the query that says:
        "Join each of those centroids with the zone that is the closest to it."

        ``lateral_filter`` is the spatial predicate injected into the LATERAL
        subquery (e.g. ST_Covers for containment, ST_DWithin + ORDER BY for
        proximity). Unmatched centroids are absent from the returned dict.
        """
        if not centroids:
            return {}

        values_sql, params = self._build_centroid_values(centroids)
        params.extend([str(map_type), dept_code, *extra_params])

        sql = f"""
            WITH centroids(point_id, geom) AS (VALUES {values_sql})
            SELECT c.point_id, z.id
            FROM centroids c
            LEFT JOIN LATERAL (
                SELECT zz.id
                FROM geodata_zone zz
                JOIN geodata_map m ON zz.map_id = m.id
                WHERE m.map_type = %s
                AND m.departments @> ARRAY[%s]::varchar[]
                {lateral_filter}
            ) z ON TRUE
        """

        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()

        return self._hydrate_zones(rows)

    def _build_centroid_values(self, centroids):
        """Return a (values_sql, params) tuple for use in the CTE's VALUES clause."""

        clauses = []
        params = []
        for key, centroid in centroids.items():
            clauses.append(self.POINT_VALUE_TEMPLATE)
            params.extend([str(key), centroid.x, centroid.y])
        values_sql = ", ".join(clauses)
        return values_sql, params

    def _hydrate_zones(self, rows):
        """Fetch Zone objects for the matched IDs returned by the raw query."""

        matched = {
            point_id: zone_id for point_id, zone_id in rows if zone_id is not None
        }
        if not matched:
            return {}
        zones_by_id = self.in_bulk(set(matched.values()))
        return {point_id: zones_by_id[zone_id] for point_id, zone_id in matched.items()}

    def find_covering(self, centroids, map_type, dept_code):
        """Return {key: Zone} for centroids that fall inside a zone polygon."""

        return self.lateral_zone_join(
            centroids,
            map_type,
            dept_code,
            lateral_filter="AND ST_Covers(zz.geometry, c.geom) LIMIT 1",
        )

    def find_covering_maps(self, centroids, map_ids):
        """Map each covered centroid key to the ids of the given maps covering it.

        Keys come back as strings. Centroids outside every map are left out.
        """
        if not centroids or not map_ids:
            return {}

        values_sql, params = self._build_centroid_values(centroids)
        params.append(list(map_ids))

        sql = f"""
            WITH centroids(point_id, geom) AS (VALUES {values_sql})
            SELECT c.point_id, z.map_id
            FROM centroids c
            JOIN geodata_zone z
                ON z.map_id = ANY(%s) AND ST_Covers(z.geometry, c.geom)
        """

        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()

        covering_maps = defaultdict(set)
        for point_id, map_id in rows:
            covering_maps[point_id].add(map_id)
        return dict(covering_maps)

    def find_intersecting_maps(self, lines, map_ids):
        """Map the lines with the maps they are croossing. Also return whether the line is fully covered.

        `lines` maps ids to GEOS lines in WGS84.
        """
        if not lines or not map_ids:
            return {}

        rows_sql = []
        params = []
        for line_id, line in lines.items():
            rows_sql.append("(%s, ST_GeomFromEWKT(%s))")
            params.extend([line_id, line.ewkt])
        params.append(map_ids)
        values_sql = ", ".join(rows_sql)

        # ST_Union only exists for planar geometries, hence the cast
        sql = f"""
            WITH lines(line_id, line) AS (VALUES {values_sql})
            SELECT
                lines.line_id,
                array_agg(DISTINCT zone.map_id),
                ST_Covers(ST_Union(zone.geometry::geometry), lines.line)
            FROM lines
            JOIN geodata_zone zone
                ON zone.map_id = ANY(%s)
                AND ST_Intersects(zone.geometry, lines.line::geography)
            GROUP BY lines.line_id, lines.line
        """

        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()

        matches = {}
        for line_id, crossed_map_ids, fully_covered in rows:
            matches[line_id] = IntersectingMaps(set(crossed_map_ids), fully_covered)
        return matches

    def find_nearest(self, centroid, map_type, dept_code, max_distance_m):
        """Return the closest zone within ``max_distance_m``, or None.

        ST_DWithin gates index access (cheap bounding-box filter), then
        ST_Distance on the geography column gives exact metre ordering.
        """
        return (
            self.filter(
                map__map_type=map_type,
                map__departments__contains=[dept_code],
            )
            .filter(geometry__dwithin=(centroid, D(m=max_distance_m)))
            .annotate(dist=Distance("geometry", centroid))
            .order_by("dist")
            .first()
        )

    def find_nearest_batch(self, centroids, map_type, dept_code, max_distance_m):
        """Like find_nearest, but batched: one query for all centroids."""

        return self.lateral_zone_join(
            centroids,
            map_type,
            dept_code,
            lateral_filter=(
                "AND ST_DWithin(zz.geometry, c.geom, %s) "
                "ORDER BY ST_Distance(zz.geometry, c.geom) LIMIT 1"
            ),
            extra_params=(max_distance_m,),
        )


class Zone(gis_models.Model):
    """Stores an annotated geographic polygon(s)."""

    map = models.ForeignKey(Map, on_delete=models.CASCADE, related_name="zones")
    # `geography=True`: query with __covers/__coveredby/__intersects, NOT
    # __contains/__within/__overlaps (silent cast to geometry bypasses the
    # GIST index → seq scans).
    geometry = gis_models.MultiPolygonField(
        geography=True,
        help_text=_(
            """DO NOT EDIT! We cannot easily deactivate this edition widget,
            but if you use it, you will break Envergo.
            """
        ),
    )
    area = models.BigIntegerField(_("Area"), null=True, blank=True)
    npoints = models.BigIntegerField(_("Number of points"), null=True, blank=True)
    created_at = models.DateTimeField(_("Date created"), default=timezone.now)
    attributes = models.JSONField(_("Entity attributes"), null=True, blank=True)

    # Note: this values was initialy stored in an array in the `attributes` json field
    # As it turns out, it's almost impossible to get the equivalent of an `overlap`
    # lookup in a json field. So after much trial and error, I had to resolve myself
    # to store this specific field in an array instead.
    species_taxrefs = ArrayField(
        verbose_name=_("Species taxrefs"),
        null=True,
        blank=True,
        base_field=models.IntegerField(),
    )

    objects = ZoneManager()

    class Meta:
        verbose_name = _("Zone")
        verbose_name_plural = _("Zones")
        indexes = [
            models.Index(fields=["-area"]),
            models.Index(fields=["-npoints"]),
        ]


class Line(gis_models.Model):
    """Stores an annotated geographic Line(s)."""

    map = models.ForeignKey(Map, on_delete=models.CASCADE, related_name="lines")
    # `geography=True`: query with __covers/__coveredby/__intersects, NOT
    # __contains/__within/__overlaps (silent cast to geometry bypasses the
    # GIST index → seq scans).
    geometry = gis_models.MultiLineStringField(
        geography=True,
        help_text=_(
            """DO NOT EDIT! We cannot easily deactivate this edition widget,
            but if you use it, you will break Envergo.
            """
        ),
    )
    created_at = models.DateTimeField(_("Date created"), default=timezone.now)
    attributes = models.JSONField(_("Entity attributes"), null=True, blank=True)


class Department(models.Model):
    """Water law contact data for a departement."""

    department = models.CharField(
        _("Department"),
        max_length=3,
        choices=DEPARTMENT_CHOICES,
        unique=True,
    )
    # Plain geometry, NOT geography like Zone/Map/Line: only queried by
    # __contains and Centroid (both unsupported on geography), never for metric
    # distance/area. Geography would break these queries for no gain.
    geometry = gis_models.MultiPolygonField(null=True)

    class Meta:
        verbose_name = _("Department")
        verbose_name_plural = _("Departments")
        ordering = ["department"]

    def __str__(self):
        return self.get_department_display()

    def is_amenagement_activated(self):
        """Check if there's an active amenagement config for this department."""
        # Import here to avoid circular imports
        from envergo.moulinette.models import ConfigAmenagement

        return (
            ConfigAmenagement.objects.filter(department=self, is_activated=True)
            .valid_at(timezone.now().date())
            .exists()
        )


class CatchmentAreaTile(models.Model):
    """A raster tile with catchment area data."""

    filename = models.CharField(_("Filename"), max_length=256)
    rast = gis_models.RasterField(_("Data"), srid=2154)
    copy_to_staging = models.BooleanField(
        _("Copy to staging?"), help_text=_("Don't touch this please"), default=False
    )

    class Meta:
        verbose_name = _("Catchment area tile")
        verbose_name_plural = _("Catchment area tiles")
