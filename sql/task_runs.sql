WITH slices AS (
    SELECT DISTINCT * FROM {private}.task_runs_source
), ordered AS (
    SELECT *,
           MIN(period_start_time) OVER (
               PARTITION BY account_id, workspace_id, job_id, job_run_id, task_run_id
           ) AS observed_start_time,
           ROW_NUMBER() OVER (
               PARTITION BY account_id, workspace_id, job_id, job_run_id, task_run_id
               ORDER BY period_end_time DESC, period_start_time DESC,
                        result_state DESC NULLS LAST, task_key
           ) AS last_slice
    FROM slices
)
SELECT account_id, workspace_id, job_id, job_run_id, task_run_id, task_key,
       observed_start_time, period_end_time AS last_observed_time,
       CASE WHEN result_state IS NOT NULL THEN period_end_time END AS end_time,
       result_state
FROM ordered
WHERE last_slice = 1
