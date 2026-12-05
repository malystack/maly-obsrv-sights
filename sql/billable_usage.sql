WITH usage_records AS (
    SELECT DISTINCT * FROM {private}.billable_usage_source
), attributed_resources AS (
    SELECT *,
           CASE WHEN warehouse_id IS NOT NULL THEN 'warehouse'
                WHEN job_id IS NOT NULL THEN 'job' END AS resource_type,
           COALESCE(warehouse_id, job_id) AS resource_id
    FROM usage_records
), owners AS (
    SELECT u.account_id, u.record_id, MIN(o.owner_team) AS owner_team,
           COUNT(DISTINCT o.owner_team) AS owner_count
    FROM attributed_resources u
    JOIN {private}.resource_ownership o
      ON u.account_id = o.account_id AND u.workspace_id = o.workspace_id
     AND u.resource_type = o.resource_type AND u.resource_id = o.resource_id
     AND u.usage_start_time >= o.valid_from
     AND (o.valid_to IS NULL OR u.usage_start_time < o.valid_to)
    GROUP BY u.account_id, u.record_id
)
SELECT u.*,
       CASE WHEN o.owner_count = 1 THEN o.owner_team END AS owner_team,
       CASE WHEN o.owner_count = 1 THEN 'attributed'
            WHEN o.owner_count > 1 THEN 'ambiguous'
            ELSE 'unallocated' END AS attribution_state
FROM attributed_resources u
LEFT JOIN owners o ON u.account_id = o.account_id AND u.record_id = o.record_id
