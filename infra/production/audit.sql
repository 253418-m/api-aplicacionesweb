\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;
SELECT current_database(), current_user, current_setting('server_version_num') AS server_version;
SELECT version_num FROM alembic_version;
SELECT content_type, status, site_key, count(*) FROM documents GROUP BY 1,2,3 ORDER BY 1,2,3;
SELECT count(*) FILTER (WHERE retired_at IS NULL) AS active,
       count(*) FILTER (WHERE retired_at IS NULL AND is_default) AS active_defaults
FROM templates;
SELECT count(*) AS missing_published_snapshot FROM documents
WHERE status IN ('PUBLICADO', 'ARCHIVADO') AND frozen_template IS NULL;
SELECT site_key, slug, count(*) FROM documents WHERE site_key IS NOT NULL GROUP BY 1,2 HAVING count(*) > 1;
SELECT 'templates' AS entity, count(*) FROM templates
UNION ALL SELECT 'documents', count(*) FROM documents
UNION ALL SELECT 'canvas_blocks', count(*) FROM canvas_blocks
UNION ALL SELECT 'review_reports', count(*) FROM review_reports
UNION ALL SELECT 'review_requests', count(*) FROM review_requests
UNION ALL SELECT 'review_idempotency', count(*) FROM review_idempotency
UNION ALL SELECT 'admin_users', count(*) FROM admin_users;
SELECT deployment_key, desired_revision, public_revision, public_operation_id FROM delivery_destinations;
SELECT deployment_key, delivery_state, count(*) FROM delivery_operations GROUP BY 1,2 ORDER BY 1,2;
ROLLBACK;
