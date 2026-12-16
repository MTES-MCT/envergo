-- Anonymization, run by bin/anonymize_db.sh on top of pseudonymization.sql.
-- Columns are emptied (NULL where allowed, else an empty value) rather than
-- rewritten, except where a constraint or a statistic needs a value.

-- Keep a matching between event and the petition project pseudonymized references
UPDATE analytics_event e
   SET metadata = CASE
           WHEN m.pseudonym IS NULL THEN e.metadata - 'reference'
           ELSE jsonb_set(e.metadata, '{reference}', to_jsonb(m.pseudonym))
       END
  FROM (SELECT ev.id, 'REF-' || p.id AS pseudonym
          FROM analytics_event ev
          LEFT JOIN petitions_petitionproject p
            ON p.reference = ev.metadata ->> 'reference'
         WHERE jsonb_typeof(ev.metadata) = 'object'
           AND ev.metadata ? 'reference') m
 WHERE e.id = m.id;

-- Keep a matching between event and the evaluation/evaluation request pseudonymized references
UPDATE analytics_event e
   SET metadata = jsonb_set(
           e.metadata, '{url}',
           to_jsonb(replace(
               e.metadata ->> 'url',
               '/' || (e.metadata ->> 'request_reference') || '/',
               '/' || COALESCE('REF-' || evaluation.uid, 'REF-inconnue') || '/')))
  FROM analytics_event ev
  LEFT JOIN evaluations_evaluation evaluation
    ON evaluation.reference = ev.metadata ->> 'request_reference'
 WHERE e.id = ev.id
   AND jsonb_typeof(ev.metadata -> 'url') = 'string'
   AND jsonb_typeof(ev.metadata -> 'request_reference') = 'string';

-- request_reference names the submitted request in the "evaluation /
-- request" event, and the evaluation everywhere else.
UPDATE analytics_event e
   SET metadata = CASE
           WHEN m.pseudonym IS NULL THEN e.metadata - 'request_reference'
           ELSE jsonb_set(e.metadata, '{request_reference}', to_jsonb(m.pseudonym))
       END
  FROM (SELECT ev.id,
               CASE
                   WHEN ev.category = 'evaluation' AND ev.event = 'request'
                       THEN 'REF-' || r.id
                   ELSE 'REF-' || evaluation.uid
               END AS pseudonym
          FROM analytics_event ev
          LEFT JOIN evaluations_request r
            ON r.reference = ev.metadata ->> 'request_reference'
          LEFT JOIN evaluations_evaluation evaluation
            ON evaluation.reference = ev.metadata ->> 'request_reference'
         WHERE jsonb_typeof(ev.metadata) = 'object'
           AND ev.metadata ? 'request_reference') m
 WHERE e.id = m.id;

-- Reference can be used as Matomo keyword (mtm_kwd), keep the link with a pseudo:
-- the evaluation's, else the request's (evaluation deleted). Other keywords are kept.
UPDATE analytics_event e
   SET metadata = jsonb_set(e.metadata, '{mtm_kwd}', to_jsonb(m.pseudonym))
  FROM (SELECT ev.id,
               COALESCE('REF-' || evaluation.uid, 'REF-' || r.id) AS pseudonym
          FROM analytics_event ev
          LEFT JOIN evaluations_evaluation evaluation
            ON evaluation.reference = ev.metadata ->> 'mtm_kwd'
          LEFT JOIN evaluations_request r
            ON r.reference = ev.metadata ->> 'mtm_kwd'
         WHERE jsonb_typeof(ev.metadata) = 'object'
           AND ev.metadata ? 'mtm_kwd') m
 WHERE e.id = m.id
   AND m.pseudonym IS NOT NULL;

UPDATE analytics_event e
   SET metadata = jsonb_set(
           e.metadata, '{url}',
           to_jsonb(replace(
               e.metadata ->> 'url',
               'mtm_kwd=' || m.kwd,
               'mtm_kwd=' || m.pseudonym)))
  FROM (SELECT ev.id, u.kwd,
               COALESCE('REF-' || evaluation.uid, 'REF-' || r.id) AS pseudonym
          FROM analytics_event ev
          CROSS JOIN LATERAL (
              SELECT substring(ev.metadata ->> 'url' from '[?&]mtm_kwd=([^&#]*)') AS kwd) u
          LEFT JOIN evaluations_evaluation evaluation
            ON evaluation.reference = u.kwd
          LEFT JOIN evaluations_request r
            ON r.reference = u.kwd
         WHERE jsonb_typeof(ev.metadata -> 'url') = 'string'
           AND ev.metadata ->> 'url' ~ '[?&]mtm_kwd=') m
 WHERE e.id = m.id
   AND m.pseudonym IS NOT NULL;

-- Tables without statistical value
TRUNCATE analytics_cspreport,
         confs_hostedfile,
         evaluations_regulatorynoticelog,
         evaluations_requestfile,
         django_migrations,
         django_content_type,
         auth_permission,
         auth_group_permissions,
         users_user_user_permissions,
         django_admin_log,
         geodata_catchmentareatile,
         geodata_line,
         geodata_zone;

UPDATE users_user
   SET email = 'user-' || id || '@example.org',
       name = 'Utilisateur ' || id;

-- References open the public notice pages.
UPDATE evaluations_evaluation
   SET reference = 'REF-' || uid,
       application_number = '',
       project_description = '',
       address = '',
       details_md = '',
       details_html = '',
       rr_mention_md = '',
       rr_mention_html = '',
       moulinette_url = pg_temp.strip_personal_params(moulinette_url),
       moulinette_data = NULL,
       other_contacts = '';

UPDATE evaluations_evaluationversion SET content = '', message = '';

-- Payloads keep the simulation data, without its personal keys.
UPDATE evaluations_evaluationsnapshot
   SET payload = CASE
           WHEN jsonb_typeof(payload) = 'object'
               THEN pg_temp.strip_personal_keys(payload)
           ELSE '{}'::jsonb
       END,
       moulinette_url = pg_temp.strip_personal_params(moulinette_url);

UPDATE evaluations_request
   SET reference = 'REF-' || id,
       address = '',
       moulinette_url = pg_temp.strip_personal_params(moulinette_url),
       application_number = '',
       project_description = '',
       other_contacts = '';

UPDATE petitions_petitionproject
   SET reference = 'REF-' || id,
       moulinette_url = pg_temp.strip_personal_params(moulinette_url),
       original_multi_category_moulinette_url =
           pg_temp.strip_personal_params(original_multi_category_moulinette_url),
       demarche_numerique_dossier_number = NULL,
       demarche_numerique_dossier_id = NULL,
       demarche_numerique_prefill_url = NULL,
       dn_archive = NULL,
       instructor_free_mention = '',
       instructor_private_mention = '',
       applicant_name = '',
       organization = '',
       city = '';

UPDATE petitions_simulation
   SET moulinette_url = pg_temp.strip_personal_params(moulinette_url),
       comment = '';

UPDATE petitions_statuslog SET update_comment = '', applicant_message = '';

-- Hedges keep their attributes but not their geometry, and add computed intrinsic category and length.
UPDATE hedges_hedgedata
   SET data = COALESCE(
           (SELECT jsonb_agg(
                       (h - 'latLngs')
                       || jsonb_build_object(
                              'length', round(pg_temp.hedge_length(h)::numeric, 3),
                              'intrinsic_category', pg_temp.hedge_intrinsic_category(h))
                       ORDER BY i)
              FROM jsonb_array_elements(data) WITH ORDINALITY AS t(h, i)
             WHERE jsonb_typeof(h) = 'object'),
           '[]')
 WHERE jsonb_typeof(data) = 'array';

UPDATE hedges_hedgedata SET data = '[]' WHERE jsonb_typeof(data) <> 'array';

-- A hedge identifier opens the real drawing on production, and can leak geolocation.
-- Keep a matching with a generated uuid.
CREATE TEMP TABLE hedge_ids AS
    SELECT id AS old_id, gen_random_uuid() AS new_id FROM hedges_hedgedata;

UPDATE petitions_petitionproject p
   SET hedge_data_id = h.new_id
  FROM hedge_ids h
 WHERE p.hedge_data_id = h.old_id;

-- Payloads keep the simulation data, without its personal keys, and the link
-- to their hedge data under its new id.
UPDATE petitions_resultsnapshot r
   SET payload = CASE
           WHEN jsonb_typeof(r.payload) <> 'object' THEN '{}'::jsonb
           WHEN h.new_id IS NULL THEN pg_temp.strip_personal_keys(r.payload)
           ELSE pg_temp.strip_personal_keys(r.payload)
                || jsonb_build_object('haies', h.new_id::text)
       END,
       moulinette_url = pg_temp.strip_personal_params(r.moulinette_url)
  FROM petitions_resultsnapshot r2
  LEFT JOIN hedge_ids h ON h.old_id::text = r2.payload ->> 'haies'
 WHERE r2.id = r.id;

UPDATE hedges_hedgedata d
   SET id = h.new_id
  FROM hedge_ids h
 WHERE d.id = h.old_id;

-- PACAGE numbers identify farmers.
UPDATE hedges_pacage p
   SET pacage_num = 'PACAGE-' || n.rank
  FROM (SELECT pacage_num, row_number() OVER () AS rank FROM hedges_pacage) n
 WHERE p.pacage_num = n.pacage_num;

UPDATE urlmappings_urlmapping SET url = pg_temp.strip_personal_params(url);

-- One salt per run: visitors stay countable within a copy, but no value
-- matches a real cookie or email hash.
  WITH s AS MATERIALIZED (SELECT gen_random_uuid()::text AS salt)
UPDATE analytics_event e
   SET session_key = md5(e.session_key || s.salt),
       unique_id = md5(e.unique_id || s.salt)
  FROM s;

-- Located events keep the salted id of their ~500 m grid cell (computed by
-- pseudonymization.sql before the coordinates are removed): projects stay
-- countable per location within a copy, without exposing the location.
UPDATE analytics_event e
   SET metadata = jsonb_set(e.metadata, '{france_500_grid_cell}', to_jsonb(g.grid_cell))
  FROM pg_temp.event_grid_cell g
 WHERE g.id = e.id;

-- Prefectural orders live in a public-read bucket: the path is the secret.
UPDATE petitions_statuslog SET prefectural_order = '';
