"""Render the MAL-6 deployment and probe the configured sources."""
import argparse
import json
import re
import sys
from pathlib import Path

SQL = Path(__file__).with_name("sql")
NATIVE = {
    "job_runs": ("system.lakeflow.job_run_timeline",
                 "account_id, workspace_id, job_id, run_id, period_start_time, period_end_time, result_state"),
    "task_runs": ("system.lakeflow.job_task_run_timeline",
                  "account_id, workspace_id, job_id, job_run_id, run_id AS task_run_id, task_key, "
                  "period_start_time, period_end_time, result_state"),
    "billable_usage": ("system.billing.usage",
                       "account_id, workspace_id, record_id, sku_name, usage_unit, usage_quantity, "
                       "usage_start_time, usage_end_time, record_type, ingestion_date, billing_origin_product, "
                       "usage_metadata.job_id AS job_id, usage_metadata.job_run_id AS job_run_id, "
                       "usage_metadata.warehouse_id AS warehouse_id"),
    "warehouse_lifecycle": ("system.compute.warehouse_events",
                            "account_id, workspace_id, warehouse_id, event_type, event_time, cluster_count"),
}
TIMESTAMPS = dict(job_runs="period_end_time", task_runs="period_end_time",
                  billable_usage="usage_end_time", warehouse_lifecycle="event_time")


def identifier(value, parts=1):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){%d}" % (parts - 1), value
    ):
        raise ValueError(f"Expected a {parts}-part SQL identifier")
    return value


def literal(value):
    # Restrict configuration strings to characters with identical semantics across SQL engines.
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.@+: /-]+", value):
        raise ValueError("Invalid scope, group, or resource value")
    return "'" + value + "'"


def scope(config, workspace_id=None):
    account = "account_id = " + literal(config["account_id"])
    workspaces = config["workspace_ids"]
    if not isinstance(workspaces, list) or not workspaces or len(set(workspaces)) != len(workspaces):
        raise ValueError("workspace_ids must be a nonempty list of unique IDs")
    return account + " AND workspace_id IN (" + ", ".join(
        literal(item) for item in (workspaces if workspace_id is None else [workspace_id])
    ) + ")"


def source_query(config, dataset, workspace_id=None):
    native_table, native_columns = NATIVE[dataset]
    overrides = config.get("sources", {})
    if set(overrides) - NATIVE.keys():
        raise ValueError("Unknown dataset in sources")
    if dataset in overrides:
        table = identifier(overrides[dataset], 3)
        columns = ", ".join(column.strip().split(" AS ")[-1] for column in native_columns.split(","))
    else:
        table, columns = native_table, native_columns
    where = scope(config, workspace_id)
    if dataset == "billable_usage" and workspace_id is None:
        where = f"account_id = {literal(config['account_id'])} AND (({where}) OR workspace_id IS NULL)"
    return f"SELECT {columns} FROM {table} WHERE {where}"


def access_predicate(private, resource_type, resource_id, operator):
    return f"""is_account_group_member({operator}) OR EXISTS (
    SELECT 1 FROM {private}.resource_grants AS g
    WHERE g.account_id = d.account_id AND g.workspace_id = d.workspace_id
      AND g.resource_type = {resource_type} AND g.resource_id = {resource_id}
      AND is_account_group_member(g.reader_group)
)"""


def statements(config):
    catalog = identifier(config["catalog"])
    private = f"{catalog}.obs_private"
    public = f"{catalog}.reporting"
    operator = literal(config["operator_group"])
    yield f"CREATE SCHEMA IF NOT EXISTS {private}"
    yield f"CREATE SCHEMA IF NOT EXISTS {public}"
    yield (f"CREATE TABLE IF NOT EXISTS {private}.resource_grants "
           "(account_id STRING, workspace_id STRING, resource_type STRING, resource_id STRING, reader_group STRING)")
    yield (f"CREATE TABLE IF NOT EXISTS {private}.resource_ownership "
           "(account_id STRING, workspace_id STRING, resource_type STRING, resource_id STRING, "
           "owner_team STRING, valid_from TIMESTAMP, valid_to TIMESTAMP)")
    for dataset in NATIVE:
        yield f"CREATE OR REPLACE VIEW {private}.{dataset}_source AS\n{source_query(config, dataset)}"
    for dataset in NATIVE:
        body = (SQL / f"{dataset}.sql").read_text().replace("{private}", private)
        yield f"CREATE OR REPLACE VIEW {private}.{dataset}_v1 AS\n{body}"
        resource_type, resource_id = {
            "job_runs": ("'job'", "d.job_id"),
            "task_runs": ("'job'", "d.job_id"),
            "billable_usage": ("d.resource_type", "d.resource_id"),
            "warehouse_lifecycle": ("'warehouse'", "d.warehouse_id"),
        }[dataset]
        predicate = access_predicate(private, resource_type, resource_id, operator)
        yield f"CREATE OR REPLACE VIEW {public}.{dataset}_v1 AS\nSELECT d.* FROM {private}.{dataset}_v1 d\nWHERE {predicate}"


def probe_sources(connection, config):
    """Run independent probes so a failed source cannot mask healthy sources."""
    for dataset, time_column in TIMESTAMPS.items():
        scopes = [None] if dataset == "billable_usage" else config["workspace_ids"]
        for workspace_id in scopes:
            query = source_query(config, dataset, workspace_id)
            result = dict(dataset=dataset, account_id=config["account_id"], workspace_id=workspace_id)
            try:
                with connection.cursor() as cursor:
                    cursor.execute(f"SELECT COUNT(*), MAX({time_column}) FROM ({query}) AS source")
                    count, newest = cursor.fetchone()
                result.update(state="available", rows=count, latest_event_time=newest)
            except Exception as exc:
                result.update(state="unavailable", error_type=type(exc).__name__)
            yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--probe", action="store_true", help="Probe using a named Databricks SDK profile")
    parser.add_argument("--profile", default="DEFAULT")
    parser.add_argument("--warehouse-id")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if not args.probe:
        print(";\n\n".join(statements(config)) + ";")
        return 0
    if not args.warehouse_id:
        parser.error("--warehouse-id is required with --probe")
    from databricks import sql
    from databricks.sdk.core import Config

    sdk_config = Config(profile=args.profile)
    with sql.connect(server_hostname=sdk_config.host.removeprefix("https://").rstrip("/"),
                     http_path=f"/sql/1.0/warehouses/{args.warehouse_id}",
                     credentials_provider=lambda: sdk_config.authenticate) as connection:
        results = list(probe_sources(connection, config))
    print(json.dumps(results, default=str, indent=2))
    return int(any(row["state"] == "unavailable" for row in results))


if __name__ == "__main__":
    sys.exit(main())
