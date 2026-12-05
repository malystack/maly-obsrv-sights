# maly-obsrv-sights

## Product and scope

A self-hosted observability catalog for Databricks. It gives operators and workload owners a consistent way to query platform activity, resource lifecycle, billable usage, and application events across their workspaces. The first supported deployment targets Azure Databricks, one account and region, and Unity Catalog. The company supplies its catalog names, workspace bindings, identities, sources, and retention policies.

A company can install the reference deployment with native sources, adopt existing telemetry sources one dataset at a time, or combine both approaches. The same reporting queries and authorization model apply to all three.

## Architecture

```mermaid
flowchart TD
    N["Databricks system tables"] --> A["Platform source adapters"]
    E["Adopter-managed telemetry"] --> A
    P["Authenticated workload producers"] --> I["Event validation and intake"]
    I --> Q["Restricted quarantine"]
    A --> R["Governed reporting views"]
    I --> R
    O["Resource registry and grants"] --> R
    R --> C["SQL, dashboards, and alerts"]
```

| Component | Responsibility |
| --- | --- |
| Platform sources | Supply native telemetry or approved adopter-managed relations. These may reside inside or outside the reporting catalog. The deployment must be able to read them through an authorized Unity Catalog relation. |
| Source adapters | Map each source into a versioned dataset contract. Document what a row represents, its key, time semantics, units, coverage, and correction behavior. |
| Resource registry | Map native resources to logical workloads and effective-dated ownership. Store current reader entitlements independently. Register shared compute as a resource in its own right. |
| Event intake | Accept authenticated optional workload events, derive identity, validate the schema, and deduplicate accepted records. Route invalid payloads to restricted quarantine. |
| Reporting | Expose versioned operational views and approved aggregates. Provide signal freshness and coverage alongside results. |

### Install and source selection

| Setup | Configuration |
| --- | --- |
| New platform | Start with native adapters for jobs, billing, and warehouse lifecycle. Supply participating workspaces and approved account groups. Read source tables in place. |
| Existing platform | Map approved existing tables or views to the same dataset contracts. The adopter keeps responsibility for collection, schema availability, and refresh. |
| Mixed platform | Select an adapter independently per dataset, for example native job runs and warehouse events with an existing billing feed. |

Choose one authoritative source for each dataset and covered scope. Validate source accessibility, required fields, grain, key uniqueness, and coverage before publishing its views. Multiple sources may cover explicitly disjoint scopes. Treat global billing as account-wide in source selection, even when jobs and warehouse events are collected by region. An inaccessible or stale configured source surfaces as a coverage problem. Source changes are explicit deployment changes with contract checks and reconciliation.

The reference deployment uses SQL views. Materialize when required for retention, query cost, replay, or source access. Where a loader is needed, maintain checkpoints per source and scope, allow bounded reprocessing, and support explicit backfills. Use source-record identity for idempotency. Preserve billing corrections regardless of their arrival order. Keep the last known successful read and observed data timestamp where the source exposes one.

## Initial contracts

| Dataset | Grain and identity | Required behavior |
| --- | --- | --- |
| Job runs | One run per account, workspace, job, and native run ID | Collapse native slices, preserve reported terminal outcome, distinguish running or incomplete records, and expose source IDs and timestamps. |
| Task runs | One execution per account, workspace, job run, and native task run ID | Preserve task attempts separately when available. Do not conflate task names with execution IDs. |
| Billable usage | One source billing record per account and record ID | Preserve signed quantity, unit, SKU, interval, and correction type for native records. Report quantities by compatible unit. Track attributed and unallocated amounts. Estimates and invoice values have separate measure names. An aggregate cost feed needs a separate contract because it cannot supply record-level reconciliation. |
| Warehouse lifecycle | One observed lifecycle event per warehouse and source event key, with account and workspace scope | Preserve start, running, stop, and scaling events. Derive startup duration from an unambiguous start and running pair within the same lifecycle. Expose unknown for incomplete or ambiguous pairs. |
| Source coverage | One record per dataset and configured scope | Publish collection state, observed freshness where available, last successful read, and known gaps. A failed probe and a successful empty read have distinct states. |

Use native resource type and ID with account scope and workspace scope when applicable. Logical workload IDs connect company-defined deployments across environments. Resolve cost ownership at the event or usage time. Use current grants to authorize reads. Report shared or ambiguous usage in its own bucket unless the adopter supplies an explicit allocation rule. When a rule applies, track the basis for allocation and reconcile allocated totals against the original usage.

### Coverage expansion

| Priority | Signal | Candidate evidence and validation |
| --- | --- | --- |
| First deployment | Jobs, tasks, billing, SQL warehouse lifecycle | Reconcile known runs, billing corrections, and controlled warehouse transitions against native records. |
| Next | SQL warehouse demand | Use query history for query count, queue time, runtime, and failures where available. Keep demand, capacity, and consumption as separate measures. |
| Next | Genie adoption | Validate documented audit interactions and feedback, query-source IDs, and product billing independently. Publish approved activity aggregates. |
| Next | Databricks Apps | Validate billing, app activity, and opt-in telemetry using controlled requests, failures, and deployments. |
| Next | Classic and serverless compute | Verify resource inventory, node utilization, startup and scaling signals by compute mode. Report unknown where the required transition or utilization evidence is unavailable. |
| Discovery | Pipelines, notebooks, AI/BI, model serving, gateway activity, storage, lineage, audit, identity, and deployments | Establish source availability, grain, retention, sensitive fields, and a reproducible validation case before declaring support. |

## Ownership and access

Allow catalog discovery through Unity Catalog where approved. Grant consumers access through governed reporting views scoped by account-group membership and resource entitlements. Keep raw source data, the entitlement registry, and quarantine restricted to appropriate operator roles. Authorize leadership aggregates explicitly. Run team dashboards with individual data permissions.

Keep source tags available for attribution and diagnostics. Resolve reader permissions through configured grants. For a shared workspace, grant at workload or resource scope. A company with team-dedicated workspaces can opt into workspace-wide entitlements. Workspace bindings and explicit catalog placement support deployments with stricter environment boundaries. Sharing across metastores requires a separately validated authorization and data-release design.

## Custom events

Accept a versioned envelope containing a producer-scoped event ID, event name and severity, event and observation timestamps, a resource reference, optional run or trace context, and allowlisted attributes. Derive producer identity from trusted authentication and check its binding to the resource. Keep raw data and quarantine private. Use a stable producer ID plus event ID for replay detection. An identical replay produces one accepted event. A conflicting payload with the same identity is rejected or quarantined with a reason.

Support a small starter set such as ingestion completion, records processed, retries, and quality checks. Use a Python helper when useful for jobs. Other producers can use the same contract. Best-effort publishing should surface delivery failures and drops independently from workload success. Native workload execution status remains observable when custom delivery fails.

## Delivery and acceptance

1. **MAL-6 — Native sources and portability.** Build versioned contracts, native adapters, and reporting views for the initial datasets. Feed the same usage records through a differently named synthetic billing table in a separate source catalog. Run the same reporting and reconciliation checks against both setups. Compare row counts, signed quantities by unit, attributed and unallocated totals, and access outcomes.
2. **MAL-7 — Governed access.** Use two team identities in a shared workspace, a dedicated workspace, a platform operator, and an aggregate-only reader. Verify SQL and dashboards with overlapping grants, revoked access, shared assets, and unmapped records. Expect zero unauthorized detail rows and no direct consumer access to restricted sources.
3. **MAL-8 — Event intake.** Correlate a structured event to one job run. Verify replay, delayed delivery, malformed input, and a producer claiming an unrelated resource. Valid delivery yields one authorized event and workload status remains independently visible.
4. **MAL-9 — Adoption.** Deploy the same version with a native-only profile and a mixed profile. Verify install, source switch, upgrade, rollback, isolation, and ownership transfer. Record coverage and observed source latency before setting freshness objectives.
5. **MAL-10 — Private pilot.** Qualify connectivity and source coverage, map one shared workspace and its owner groups, and validate with controlled events and actual viewer identities before expanding.

**First release gate**

A multi-slice job counts once, billing corrections reconcile, a warehouse start without a valid running event reports unknown duration, and a source outage is visible in coverage. Switching the billing adapter produces equivalent governed results with the same reporting SQL. Live workspace feature availability and permissions remain deployment validation steps.

## Public references

- [Databricks system tables](https://learn.microsoft.com/en-us/azure/databricks/admin/system-tables/)
- [Job and task timeline tables](https://learn.microsoft.com/en-us/azure/databricks/admin/system-tables/jobs)
- [Billable usage and corrections](https://learn.microsoft.com/en-us/azure/databricks/admin/system-tables/billing)
- [SQL warehouse lifecycle events](https://learn.microsoft.com/en-us/azure/databricks/admin/system-tables/warehouse-events)
- [Unity Catalog dynamic views](https://learn.microsoft.com/en-us/azure/databricks/views/dynamic)
- [Dashboard data permissions](https://learn.microsoft.com/en-us/azure/databricks/dashboards/share/share)
- [OpenTelemetry log data model](https://opentelemetry.io/docs/specs/otel/logs/data-model/)
