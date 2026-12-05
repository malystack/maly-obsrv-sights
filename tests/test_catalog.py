import json
import unittest
from pathlib import Path

import duckdb
from duckdb.sqltypes import BIGINT, BOOLEAN, TIMESTAMP, VARCHAR

from catalog import probe_sources, statements


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.db = duckdb.connect()
        self.addCleanup(self.db.close)
        self.groups = {"team one"}
        self.db.create_function("is_account_group_member", lambda group: group in self.groups,
                                [VARCHAR], BOOLEAN, side_effects=True)
        self.db.create_function("unix_millis", lambda stamp: int(stamp.timestamp() * 1000),
                                [TIMESTAMP], BIGINT)
        self.config = json.loads(Path("config.example.json").read_text())
        self.db.execute("""
        ATTACH ':memory:' AS native;
        ATTACH ':memory:' AS adopter;
        ATTACH ':memory:' AS observability_demo;
        CREATE SCHEMA native.lakeflow;
        CREATE SCHEMA native.billing;
        CREATE SCHEMA native.compute;
        CREATE SCHEMA adopter.finops;

        CREATE TABLE native.lakeflow.job_run_timeline (
          account_id VARCHAR, workspace_id VARCHAR, job_id VARCHAR, run_id VARCHAR,
          period_start_time TIMESTAMP, period_end_time TIMESTAMP, result_state VARCHAR
        );
        INSERT INTO native.lakeflow.job_run_timeline VALUES
          ('example-account','100','j','r','2026-01-01 00:00','2026-01-01 01:00',NULL),
          ('example-account','100','j','r','2026-01-01 01:00','2026-01-01 01:05','FAILED'),
          ('example-account','100','j','r','2026-01-01 01:05','2026-01-01 02:00',NULL),
          ('example-account','200','j','r','2026-01-01 00:00','2026-01-01 00:01','SUCCEEDED'),
          ('outside','100','j','r','2026-01-01 00:00','2026-01-01 00:01','SUCCEEDED');

        CREATE TABLE native.lakeflow.job_task_run_timeline (
          account_id VARCHAR, workspace_id VARCHAR, job_id VARCHAR, job_run_id VARCHAR,
          run_id VARCHAR, task_key VARCHAR, period_start_time TIMESTAMP,
          period_end_time TIMESTAMP, result_state VARCHAR
        );
        INSERT INTO native.lakeflow.job_task_run_timeline VALUES
          ('example-account','100','j','r','t1','load','2026-01-01 00:00','2026-01-01 01:00',NULL),
          ('example-account','100','j','r','t1','load','2026-01-01 01:00','2026-01-01 01:05','FAILED'),
          ('example-account','100','j','r','t2','load','2026-01-01 01:05','2026-01-01 01:06','SUCCEEDED');

        CREATE TABLE native.billing.usage (
          account_id VARCHAR, workspace_id VARCHAR, record_id VARCHAR, sku_name VARCHAR,
          usage_unit VARCHAR, usage_quantity DECIMAL(20,6), usage_start_time TIMESTAMP,
          usage_end_time TIMESTAMP, record_type VARCHAR, ingestion_date DATE,
          billing_origin_product VARCHAR, usage_metadata STRUCT(job_id VARCHAR, job_run_id VARCHAR, warehouse_id VARCHAR)
        );
        INSERT INTO native.billing.usage VALUES
          ('example-account','100','1','sku','DBU',10,'2026-01-01','2026-01-02','ORIGINAL','2026-01-02','JOBS',{'job_id':'j','job_run_id':'r','warehouse_id':NULL}),
          ('example-account','100','2','sku','DBU',-10,'2026-01-01','2026-01-02','RETRACTION','2026-01-05','JOBS',{'job_id':'j','job_run_id':'r','warehouse_id':NULL}),
          ('example-account','100','3','sku','DBU',7,'2026-01-01','2026-01-02','RESTATEMENT','2026-01-05','JOBS',{'job_id':'j','job_run_id':'r','warehouse_id':NULL}),
          ('example-account',NULL,'4','storage','GB',5,'2026-01-01','2026-01-02','ORIGINAL','2026-01-02','STORAGE',NULL),
          ('example-account','200','5','sku','DBU',3,'2026-01-01','2026-01-02','ORIGINAL','2026-01-02','SQL',{'job_id':'j','job_run_id':NULL,'warehouse_id':'shared'});
        INSERT INTO native.billing.usage SELECT * FROM native.billing.usage WHERE record_id = '3';

        CREATE TABLE native.compute.warehouse_events (
          account_id VARCHAR, workspace_id VARCHAR, warehouse_id VARCHAR, event_type VARCHAR,
          event_time TIMESTAMP, cluster_count INT
        );
        INSERT INTO native.compute.warehouse_events VALUES
          ('example-account','100','good','STARTING','2026-01-01 00:00',0),
          ('example-account','100','good','RUNNING','2026-01-01 00:01',1),
          ('example-account','100','good','SCALED_UP','2026-01-01 00:02',2),
          ('example-account','100','good','STOPPED','2026-01-01 00:03',0),
          ('example-account','100','good','STARTING','2026-01-01 00:04',0),
          ('example-account','100','missing','STARTING','2026-01-01 00:00',0),
          ('example-account','100','ambiguous','STARTING','2026-01-01 00:00',0),
          ('example-account','100','ambiguous','STARTING','2026-01-01 00:01',0),
          ('example-account','100','ambiguous','RUNNING','2026-01-01 00:02',1),
          ('example-account','200','missing','RUNNING','2026-01-01 00:02',1);
        """)
        self.deploy()
        self.db.execute("""
        INSERT INTO observability_demo.obs_private.resource_grants VALUES
          ('example-account','100','job','j','team one'),
          ('example-account','100','job','j','team one'),
          ('example-account','200','job','j','team two');
        INSERT INTO observability_demo.obs_private.resource_ownership VALUES
          ('example-account','100','job','j','team one','2025-01-01','2026-02-01'),
          ('example-account','100','job','j','team two','2026-02-01',NULL);
        """)

    def deploy(self):
        for sql in statements(self.config):
            self.db.execute(sql.replace("FROM system.", "FROM native."))

    def report(self, dataset, projection="*"):
        return self.db.execute(
            f"SELECT {projection} FROM observability_demo.reporting.{dataset}_v1 ORDER BY ALL"
        ).fetchall()

    def test_run_keys_and_latest_state(self):
        self.assertEqual(self.report("job_runs", "workspace_id, run_id, result_state, end_time"),
                         [("100", "r", None, None)])
        self.assertEqual(self.report("task_runs", "task_run_id, result_state"),
                         [("t1", "FAILED"), ("t2", "SUCCEEDED")])
        self.groups = {"team two"}
        self.assertEqual(self.report("job_runs", "workspace_id, result_state"), [("200", "SUCCEEDED")])

    def test_warehouse_startup(self):
        self.groups = {"observability operators"}
        metrics = self.report("warehouse_lifecycle", "warehouse_id, event_time, event_type, startup_duration_ms")
        self.assertEqual([(w, ms) for w, _, event, ms in metrics if event == "STARTING"],
                         [("ambiguous", None), ("ambiguous", None), ("good", 60000),
                          ("good", None), ("missing", None)])
        self.assertIn("SCALED_UP", {event for _, _, event, _ in metrics})

    def test_billing_corrections_and_source_swap(self):
        projection = "record_id, usage_unit, usage_quantity, attribution_state, owner_team"
        team_rows = self.report("billable_usage", projection)
        self.assertEqual(sum(row[2] for row in team_rows), 7)
        self.assertEqual({row[4] for row in team_rows}, {"team one"})
        self.groups = {"observability operators"}
        operator_rows = self.report("billable_usage", projection)
        self.assertEqual(len(operator_rows), 5)
        self.assertEqual(sum(row[2] for row in operator_rows if row[1] == "DBU"), 10)
        self.assertEqual(sum(row[2] for row in operator_rows if row[1] == "GB"), 5)
        self.assertEqual([row[3] for row in operator_rows[-2:]], ["unallocated", "unallocated"])
        self.db.execute("""
        CREATE TABLE adopter.finops.existing_cost_records AS
        SELECT account_id, workspace_id, record_id, sku_name, usage_unit, usage_quantity,
               usage_start_time, usage_end_time, record_type, ingestion_date, billing_origin_product,
               usage_metadata.job_id AS job_id, usage_metadata.job_run_id AS job_run_id,
               usage_metadata.warehouse_id AS warehouse_id
        FROM native.billing.usage
        """)
        self.config["sources"]["billable_usage"] = "adopter.finops.existing_cost_records"
        self.deploy()
        self.assertEqual(self.report("billable_usage", projection), operator_rows)
        self.groups = {"team one"}
        self.assertEqual(self.report("billable_usage", projection), team_rows)
        self.groups = set()
        self.assertEqual(self.report("billable_usage", projection), [])

    def test_probe_distinguishes_empty_and_unavailable(self):
        self.config["sources"] = {
            "job_runs": "native.lakeflow.job_run_timeline",
            "warehouse_lifecycle": "native.compute.warehouse_events",
            "billable_usage": "adopter.finops.missing",
        }
        self.config["workspace_ids"].append("300")
        rows = {(r["dataset"], r["workspace_id"]): r for r in probe_sources(self.db, self.config)}
        self.assertEqual(rows["job_runs", "300"]["rows"], 0)
        self.assertEqual(rows["job_runs", "300"]["state"], "available")
        self.assertEqual(rows["billable_usage", None]["state"], "unavailable")

    def test_rejects_invalid_identifiers(self):
        self.config["sources"]["billable_usage"] = "adopter.finops.cost; DROP TABLE x"
        with self.assertRaises(ValueError):
            list(statements(self.config))
