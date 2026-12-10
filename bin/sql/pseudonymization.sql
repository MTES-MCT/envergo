-- Pseudonymization, run by bin/anonymize_db.sh in both modes: rewrites
-- contact data, removes secrets and personal event metadata, keeps business
-- data.


UPDATE users_user
   SET email = 'user-' || id || '@example.org',
       name = 'Utilisateur ' || id
 WHERE NOT is_staff;

-- '!' is a hash no password matches: every account is locked.
UPDATE users_user SET password = '!';

TRUNCATE django_session, otp_totp_totpdevice, django_admin_log;

UPDATE petitions_invitationtoken SET token = gen_random_uuid()::text;

UPDATE evaluations_request SET obfuscation_key = gen_random_uuid();

UPDATE evaluations_evaluation
   SET urbanism_department_phone = '+33100000000',
       urbanism_department_emails = ARRAY['urbanisme-' || uid || '@example.org'],
       project_owner_emails = ARRAY['porteur-' || uid || '@example.org'],
       project_owner_phone = '+33100000000',
       project_owner_company = 'Entreprise ' || uid;

UPDATE evaluations_request
   SET urbanism_department_phone = '+33100000000',
       urbanism_department_emails = ARRAY['urbanisme-' || id || '@example.org'],
       project_owner_emails = ARRAY['porteur-' || id || '@example.org'],
       project_owner_phone = '+33100000000';

UPDATE evaluations_regulatorynoticelog
   SET frm = 'expediteur-' || id || '@example.org',
       "to" = ARRAY['destinataire-' || id || '@example.org'],
       cc = ARRAY['copie-' || id || '@example.org'],
       bcc = ARRAY['copie-cachee-' || id || '@example.org'];

-- The raw dossier holds the applicant's identity and contact data.
UPDATE petitions_petitionproject SET demarche_numerique_raw_dossier = '{}';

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

-- Salted id of the ~500 m grid cell of each located event, computed while the
-- coordinates still exist. anonymization.sql writes it into the metadata; in
-- pseudonymization mode the table is dropped with the session, unused.
-- The salt is random per run and never stored.
CREATE TEMP TABLE event_grid_cell AS
  WITH s AS MATERIALIZED (SELECT gen_random_uuid()::text AS salt)
SELECT e.id,
       md5(floor((e.metadata ->> 'lng')::float / 0.0071)::text || '-' ||
           floor((e.metadata ->> 'lat')::float / 0.0045)::text || s.salt) AS grid_cell
  FROM analytics_event e, s
 WHERE jsonb_typeof(e.metadata) = 'object'
   AND e.metadata ->> 'lng' ~ '^-?[0-9]+(\.[0-9]+)?$'
   AND e.metadata ->> 'lat' ~ '^-?[0-9]+(\.[0-9]+)?$';

-- Event metadata is free-form: it loses its personal keys, and its urls their
-- personal parameters.
UPDATE analytics_event
   SET metadata = pg_temp.strip_personal_keys(metadata)
 WHERE jsonb_typeof(metadata) = 'object';

UPDATE analytics_event
   SET metadata = jsonb_set(
           metadata, '{url}',
           to_jsonb(pg_temp.strip_personal_params(metadata ->> 'url')))
 WHERE jsonb_typeof(metadata -> 'url') = 'string';

UPDATE analytics_event
   SET metadata = jsonb_set(
           metadata, '{moulinette_url}',
           to_jsonb(pg_temp.strip_personal_params(metadata ->> 'moulinette_url')))
 WHERE jsonb_typeof(metadata -> 'moulinette_url') = 'string';
