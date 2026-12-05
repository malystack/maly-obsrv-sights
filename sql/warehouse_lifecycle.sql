WITH events AS (
    SELECT DISTINCT * FROM {private}.warehouse_lifecycle_source
), lifecycle_instants AS (
    SELECT account_id, workspace_id, warehouse_id, event_time,
           COUNT(*) AS event_count, MIN(event_type) AS event_type
    FROM events
    WHERE event_type NOT IN ('SCALING_UP', 'SCALING_DOWN', 'SCALED_UP', 'SCALED_DOWN')
    GROUP BY account_id, workspace_id, warehouse_id, event_time
), transitions AS (
    SELECT *,
           LAG(event_type) OVER lifecycle AS previous_type,
           LAG(event_count) OVER lifecycle AS previous_count,
           LEAD(event_type) OVER lifecycle AS next_type,
           LEAD(event_count) OVER lifecycle AS next_count,
           LEAD(event_time) OVER lifecycle AS next_time
    FROM lifecycle_instants
    WINDOW lifecycle AS (PARTITION BY account_id, workspace_id, warehouse_id ORDER BY event_time)
)
SELECT e.*,
       CASE WHEN e.event_type = 'STARTING'
                 AND t.event_count = 1 AND t.next_count = 1 AND t.next_type = 'RUNNING'
                 AND (t.previous_type IS NULL OR (t.previous_type = 'STOPPED' AND t.previous_count = 1))
            THEN unix_millis(t.next_time) - unix_millis(e.event_time)
       END AS startup_duration_ms
FROM events e
LEFT JOIN transitions t ON e.account_id = t.account_id AND e.workspace_id = t.workspace_id
 AND e.warehouse_id = t.warehouse_id AND e.event_time = t.event_time
