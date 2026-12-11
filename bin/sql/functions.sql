-- CREATE FUNCTION statements only: running this file changes no data.

-- Removes the personal query parameters of a moulinette url (location,
-- address, dossier reference, PACAGE number, hedge identifier).
CREATE FUNCTION pg_temp.strip_personal_params(url text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT regexp_replace(
        regexp_replace(
            url,
            '(?<=[?&;])(lat|lng|address|project_reference|numero_pacage|haies)(?=[=&#]|$)(=[^&#]*)?&?',
            '', 'g'),
        '[?&](?=#|$)', '')
$$;

-- This is the hardest part to keep up to date.
-- Removes the personal keys of a free-form JSON object (event metadata,
-- result snapshot payloads): raw form dumps (form error events), feedback
-- contacts and messages, email addresses, locations (including the hedge
-- centroid), addresses, dossier references, PACAGE numbers and hedge
-- identifiers.
CREATE FUNCTION pg_temp.strip_personal_keys(obj jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE AS $$
    SELECT COALESCE(
        (SELECT jsonb_object_agg(key, value)
           FROM jsonb_each(obj)
          WHERE key NOT IN ('lat', 'lng', 'address', 'project_reference',
                            'data', 'contact', 'message', 'email', 'haies',
                            'lnglat_centroide_haie_detruite')
            AND key !~* 'pacage'),
        '{}')
$$;

-- Python truthiness of a JSON value: null, false, 0, "", [] and {} are false,
-- as is a missing value.
CREATE FUNCTION pg_temp.is_truthy(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE jsonb_typeof(value)
               WHEN 'boolean' THEN value::boolean
               WHEN 'string' THEN value #>> '{}' <> ''
               WHEN 'number' THEN value::numeric <> 0
               WHEN 'array' THEN jsonb_array_length(value) > 0
               WHEN 'object' THEN value <> '{}'::jsonb
               ELSE false
           END
$$;

-- Intrinsic category of a hedge of HedgeData.data: 'ru', 'l350_3' or 'hru'.
-- Copy of Hedge.category (envergo/hedges/models.py), make sure they stay in sync!
CREATE FUNCTION pg_temp.hedge_intrinsic_category(hedge jsonb) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
               WHEN d ->> 'type_haie' IS DISTINCT FROM 'alignement'
                    AND NOT pg_temp.is_truthy(d -> 'bord_batiment')
                    AND NOT pg_temp.is_truthy(d -> 'parc_jardin')
                    AND NOT pg_temp.is_truthy(d -> 'place_publique')
                   THEN 'ru'
               WHEN d ->> 'type_haie' = 'alignement'
                    AND (pg_temp.is_truthy(d -> 'bord_voie')
                         OR NOT COALESCE(d ? 'bord_voie', false))
                   THEN 'l350_3'
               ELSE 'hru'
           END
      FROM (SELECT CASE WHEN jsonb_typeof(hedge -> 'additionalData') = 'object'
                        THEN hedge -> 'additionalData'
                        ELSE '{}'::jsonb
                   END AS d) a
$$;

-- Geodesic length in meters, on the WGS84 ellipsoid, of a hedge of
-- HedgeData.data, like Hedge.length; null below two points.
CREATE FUNCTION pg_temp.hedge_length(hedge jsonb) RETURNS double precision
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
               WHEN jsonb_typeof(hedge -> 'latLngs') = 'array'
                    AND jsonb_array_length(hedge -> 'latLngs') >= 2
                   THEN ST_Length(
                       ST_SetSRID(
                           ST_MakeLine(ARRAY(
                               SELECT ST_MakePoint((p ->> 'lng')::float,
                                                   (p ->> 'lat')::float)
                                 FROM jsonb_array_elements(hedge -> 'latLngs')
                                      WITH ORDINALITY AS t(p, i)
                                ORDER BY i)),
                           4326)::geography)
           END
$$;
