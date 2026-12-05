# maly-obsrv-sights

MAL-6 delivers Unity Catalog views for job runs, task runs, signed billable usage, and SQL warehouse lifecycle. See [the architecture](DESIGN.md) for adoption options and later milestones.

## Configure and deploy

1. Create or choose a Unity Catalog catalog in one Azure Databricks account and region. Run deployment as a designated view owner that can read the chosen sources and create objects in the target schemas.
2. Copy `config.example.json` and set the catalog, account, participating workspaces, and operator account group. Catalog and relation names use simple SQL identifiers. Start with an empty `sources` object for native system tables. Set any dataset entry to an approved three-part table or view to replace its source.
3. Render `python3 catalog.py config.json > deploy.sql`. Review the generated SQL and run its statements in order on the target warehouse. On a source switch, compare old and new source coverage and signed totals before redeploying. The view definitions are replaced individually, so schedule the change appropriately and retain the previous config for rollback.
4. Populate the two restricted registry tables. Both use account ID, workspace ID, resource type (`job` or `warehouse`), and native resource ID. Add current Databricks account groups to `resource_grants`. Add historical owner teams and UTC effective intervals `[valid_from, valid_to)` to `resource_ownership`. Null end means open-ended. For dedicated workspaces, provision resource grants from the approved workspace inventory.
5. Grant approved account groups `USE CATALOG`, `USE SCHEMA` on `reporting`, and `SELECT` on the intended reporting views. The view owner retains upstream access. Keep `obs_private` and the source relations restricted. Audit inherited grants and verify with actual team identities before onboarding.

## Source contracts

Each override provides the canonical columns shown in the corresponding generated `*_source` projection. An adopter can create a mapping view to alias or cast its own columns. IDs and labels are strings, times are UTC timestamps, `cluster_count` is an integer, `ingestion_date` is a date, and usage is a signed decimal quantity. Scope and identity fields must be present except for nullable workspace on account-level billing and optional resource metadata on billing.

| Dataset | Source grain | Reporting behavior |
| --- | --- | --- |
| job_runs | One timeline slice per account, workspace, job and run | Returns one row per run. The latest slice determines completion, including a new unfinished slice after a repair. Observed start can be later than true start at the retention boundary. |
| task_runs | One timeline slice per job run and native task run | Preserves separate task attempts. |
| billable_usage | One signed source billing record per account and record ID | Identical replays collapse. Keep correction records with distinct IDs and sum within each unit. Preserve job and warehouse metadata. Warehouse usage stays attached to the warehouse even when job metadata is present. Resolve ownership at usage start and surface missing or conflicting assignments. |
| warehouse_lifecycle | One event per account, workspace, warehouse, time, type and cluster-count tuple | Preserve observed events. Measure an unambiguous start-to-running transition in milliseconds. Stops, repeated starts, tied lifecycle transitions, and missing events can leave startup duration unknown. |

A record-level billing adapter must preserve original, retraction and restatement records with stable unique IDs. Validate the key before deployment. Account-level rows without workspace or resource IDs are visible to operators. Readers on two different resources can see the same shared resource only when explicitly granted access to it. Group entitlement controls reading independently of historical allocation.

## Check coverage and run tests

Optional live coverage probe after installing `databricks-sql-connector` and `databricks-sdk` in a separate environment:

```sh
python3 catalog.py config.json --probe --profile sandbox --warehouse-id YOUR_WAREHOUSE_ID
```

It reports scoped row counts and latest event time for readable sources, including a distinct unavailable state for failed reads. Billing is probed once per account across the configured workspaces. Event time shows source recency, not delivery latency. Run under the deployment identity and evaluate freshness against the adopter's observed lag. The query scans configured source scope.

```sh
python3 -m pip install -r requirements-test.txt
python3 -m unittest discover -s tests -v
```

DuckDB tests run the generated views with synthetic inputs and test implementations of the Databricks timestamp and account-group functions. For the live validation, create a test job run and a warehouse transition, prove exact source schemas and report totals, validate lag and the OAuth probe, exercise SQL grants and dashboard access with real accounts, then repeat the billing switch against a controlled mapping view.

See [the Databricks validation runbook](VALIDATION.md) for the live checks.
