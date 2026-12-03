# Cloud Operations

CloudConvection provides an extensible cloud operation layer built on top of the Runtime execution engine. Cloud operation handlers implement infrastructure workflows using cloud provider abstractions, reusable cloud modules, and a transaction-based action execution mechanism.

This document first introduces the transaction framework, then explains how it is used by the OS Upgrade workflow and migration allocation components.

## 1. Cloud Operation Architecture

Cloud operation handlers live under `handlers/` and are invoked by the Runtime executor as task handlers.

They build on several layers:

| Layer | Responsibility |
|---|---|
| Runtime Handler | Provides the task execution entry point and execution context |
| Transaction Controller | Coordinates ordered actions, execution logs, recovery, and compensating rollback |
| Cloud Modules | Provides reusable cloud-specific capabilities, such as migration and resource operations |
| Cloud Providers | Abstracts cloud platform APIs and resource representations |

The supplied implementation includes:

- OS upgrade and rollback handlers.
- Resource Balance allocation.
- Critical Balance allocation.
- Cluster Balance allocation.
- Reusable cloud provider and migration components.

The transaction framework is particularly important for long-running infrastructure operations involving multiple dependent API calls and external side effects.

## 2. Transaction-Based Action Execution

The transaction framework is implemented in:

- [`transaction_controller.py`](https://github.com/<OWNER>/convec-runtime/blob/main/modules/task_transaction/transaction_controller.py)
- [`txlog_service.py`](https://github.com/<OWNER>/convec-runtime/blob/main/modules/task_transaction/txlog_service.py)

It provides a persistent execution mechanism for multi-step operations. Rather than treating a cloud operation as one indivisible function call, the operation is decomposed into an ordered collection of Actions.

Each Action can define:

- A forward execution function.
- An optional compensating rollback function.

The transaction controller coordinates these functions and persists their execution history through transaction logs.

This is a compensating transaction model for distributed cloud operations, not an ACID transaction spanning external cloud APIs.

### 2.1 Transaction Structure

The transaction framework uses three conceptual elements:

**Action**

An Action represents one step in an operation. Actions are supplied in a defined order and identified by their action key and ordering information.

An Action may provide both an execute function and a rollback function. A rollback function is optional because some operations are prechecks or do not have a meaningful automatic compensation.

**Transaction Header**

The Header represents the persistent context of an operation.

It stores shared `contextdata`, which allows later Actions and recovery attempts to access information collected or generated during earlier steps.

For example, an OS upgrade operation may persist source server information, volume references, network port information, target image information, and resources discovered during recovery.

**Transaction Log**

Transaction logs record individual Action execution and rollback attempts.

The framework distinguishes Header records from Execute and Rollback records:

| Record | Purpose |
|---|---|
| Header | Stores operation-level context and persistent transaction information |
| Execute TxLog | Records an Action's forward execution |
| Rollback TxLog | Records an Action's compensating rollback |

Rollback records use `assoc_zindex` to associate a rollback attempt with its corresponding original Execute record.

This association makes it possible to distinguish the original forward operation from its compensation and to track rollback progress independently.

### 2.2 Forward Execution

The transaction controller's `execute` mechanism creates or loads the transaction Header and processes the supplied Actions in their configured order.

For each Action, the controller:

1. Resolves the Action and its execution position.
2. Checks the existing transaction history to determine whether the Action needs execution or recovery.
3. Persists an Execute TxLog before invoking the Action.
4. Invokes the Action's forward execution function.
5. Updates the transaction log according to the execution outcome.
6. Proceeds to the next Action only after the current Action has completed successfully.

The Execute TxLog is persisted before the external operation is invoked. This makes the execution attempt visible even if the process terminates while the cloud API operation is in progress.

The transaction log distinguishes execution states such as:

| State | Meaning |
|---|---|
| `PENDING` | The Action has not started |
| `ACTIVE` | The Action is currently executing or its outcome is not yet confirmed |
| `COMPLETED` | The forward Action completed successfully |
| `FAILED` | The forward Action failed |

The controller uses persisted transaction history to resume an interrupted operation instead of assuming that every Action must start from the beginning.

An `ACTIVE` record is particularly important. If a process terminates after an external API request but before recording its completion, the actual cloud resource state may be uncertain. Recovery must inspect the existing state and safely resume or reconcile the Action.

### 2.3 Persistent Context and Recovery

The transaction Header's `contextdata` provides persistent shared context across Action invocations.

The transaction log service provides operations for retrieving execution history and updating the Header context.

For example, an Action may discover a resource that was created successfully before the previous process terminated. It can persist the recovered resource information in the Header so subsequent Actions do not depend exclusively on the original in-memory context.

The recovery model therefore combines:

- Persistent transaction history.
- Shared Header context.
- Action-level resource discovery.
- Idempotent execution and compensation logic.

Transaction logs record what the controller knows about an operation; they do not independently prove the current state of an external cloud resource. Resource-state inspection remains necessary when an API call may have succeeded before an interruption.

### 2.4 Compensating Rollback

The transaction controller's `rollback` mechanism performs compensating operations for previously executed Actions.

Rollback follows the reverse order of the forward execution sequence, preserving the dependency relationship between Actions.

For example, if the forward operation is:

```text
Action A → Action B → Action C
```

the compensating sequence is:

```text
Rollback C → Rollback B → Rollback A
```

The controller uses completed Execute records to identify the Actions eligible for compensation. Rollback TxLogs are associated with their original Execute records through `assoc_zindex`.

The rollback mechanism also accounts for interrupted or failed execution attempts. A failed Action may have partially changed an external resource before reporting failure, so its compensation may also need to be considered.

Rollback progress is persisted independently from forward execution progress. If a rollback Action fails, the controller stops proceeding with subsequent compensations rather than assuming that the operation has been fully reversed.

A subsequent rollback attempt can use the existing transaction history to continue handling outstanding compensations.

The framework therefore provides:

- Reverse-order compensation.
- Persistent rollback history.
- Association between forward and compensating operations.
- Recovery of interrupted rollback attempts.
- Explicit handling of rollback failures.

Not every external operation can be reversed completely. Some cloud-side effects may be irreversible or may require manual reconciliation.

### 2.5 Transaction Execution Lifecycle

The following diagram summarizes the transaction framework:

```mermaid
flowchart TD
    A["Transaction Handler"] --> B["Load or Create Transaction Header"]
    B --> C["Load Persistent Context and TxLogs"]
    C --> D["Select Next Action"]

    D --> E{"Action already completed?"}
    E -- Yes --> F["Continue to Next Action"]
    E -- No --> G["Create Execute TxLog"]
    G --> H["Persist ACTIVE State"]
    H --> I["Invoke Action.execute()"]

    I --> J{"Execution Result"}
    J -- Success --> K["Persist COMPLETED"]
    J -- Failure --> L["Persist FAILED"]

    K --> M{"More Actions?"}
    M -- Yes --> D
    M -- No --> N["Forward Execution Completed"]

    L --> O["Enter Failure Handling"]
    O --> P["Invoke Compensating Rollback"]

    P --> Q["Select Executed Actions in Reverse Order"]
    Q --> R["Create Rollback TxLog"]
    R --> S["Invoke Action.rollback()"]

    S --> T{"Rollback Result"}
    T -- Success --> U["Persist Rollback Completion"]
    T -- Failure --> V["Persist Rollback Failure"]
    U --> W{"More Compensations?"}
    W -- Yes --> Q
    W -- No --> X["Rollback Completed"]
    V --> Y["Stop and Require Further Recovery"]
```

The diagram illustrates the logical execution model. Actual recovery decisions depend on the persisted transaction records and the resource-state checks implemented by individual Actions.

## 3. OS Upgrade Workflow

The OS Upgrade implementation is a concrete example of the transaction framework applied to a multi-step cloud infrastructure operation.

The main handler is:

[`handlers/os_upgrade/os_upgrade_handler.py`](https://github.com/<OWNER>/convec-runtime/blob/main/handlers/os_upgrade/os_upgrade_handler.py)

The rollback entry point is:

[`handlers/os_upgrade/os_upgrade_rollback_handler.py`](https://github.com/<OWNER>/convec-runtime/blob/main/handlers/os_upgrade/os_upgrade_rollback_handler.py)

The handler implements an ordered collection of transaction Actions:

| Order | Action | Forward execution | Compensating rollback |
|---:|---|---|---|
| 1 | `Check` | Precheck | Not provided |
| 2 | `StopMonitor` | Stop monitoring | Provided |
| 3 | `DetachPorts` | Detach network ports | Provided |
| 4 | `DetachVolumes` | Detach volumes | Provided |
| 5 | `CreateVolumeSnapshots` | Create volume snapshots | Provided |
| 6 | `CreateNewVolumes` | Create target volumes | Provided |
| 7 | `StopSourceServer` | Stop source server | Provided |
| 8 | `CreateTargetServer` | Create target server | Provided |
| 9 | `AttachVolumes` | Attach volumes to target | Provided |
| 10 | `AttachPorts` | Attach network ports to target | Provided |
| 11 | `Orchestration` | Execute the orchestration step | Provided |

The `Check` Action performs prechecks and does not define a rollback function. The remaining listed Actions provide forward and compensating functions.

### 3.1 Input Validation and Execution Context

`OsUpgradeHandler.handle(parameters)` validates the required operation parameters, including:

- `platform_name`
- `server_id`
- `server_ip`
- `target_os`
- `target_image_name`

It also parses optional disk migration parameters and validates related settings, including target hostnames and orchestration target information.

The handler then loads dynamic resources and prepares the execution context.

The context includes information such as:

- Cloud provider and platform references.
- Source server and its attached resources.
- Target OS and target image information.
- Volume migration mode and target volume properties.
- Target hostnames and availability-zone information.
- Network and orchestration settings.
- Cleanup and monitoring options.

This context is shared with the transaction Actions so that they can operate on the same logical upgrade operation.

### 3.2 Initial Resource Snapshot

When no existing transaction Header is available for the current execution and workflow scope, the handler loads static resource information.

This information includes the source server, OS and data volumes, network ports, floating IPs, source flavor, target image, disk migration configuration, and other resources needed by subsequent Actions.

The handler serializes the relevant information into transaction `contextdata`.

This initial snapshot gives later Actions a consistent reference to the original operation context.

When a transaction Header already exists, the handler can reuse its persisted context rather than blindly rebuilding the operation from scratch.

### 3.3 Transaction Execution

The handler establishes its workflow scope using a WSN:

```text
os_upgrade:{platform_name}:{server_id}
```

It then checkpoints the operation and invokes the transaction controller:

```python
execute_transactions(
    self,
    wsn,
    thisActions,
    contextcache,
    global_contextdata=contextdata,
    progress_range=(10, 90)
)
```

The transaction controller executes the configured Actions in order and records their progress in the transaction logs.

The progress range reserves part of the Handler's overall progress reporting for preparation and finalization outside the individual transaction Actions.

After successful execution, the handler updates the WSN to include the `task_execution_id`, reports progress as 100, and returns a successful `HandlerExecutionResult`.

If an Action fails, the handler returns a failure result based on the transaction error information.

### 3.4 Recovery-Oriented Resource Discovery

The OS Upgrade implementation demonstrates why persistent transaction context and resource-state inspection are important.

For example, the attach-ports Action can:

1. Load the saved global context from the transaction Header.
2. Reconstruct the port and floating-IP information.
3. Inspect the target server reference.
4. If the saved target server reference is missing, discover the target server through the `device_id` of an attached port.
5. Discover the relevant attached boot volumes.
6. Persist recovered target-server and volume information back into the transaction Header.
7. Reconstruct the target-server context and continue the attachment operation.

This approach addresses a common problem in infrastructure automation: an external cloud API may have successfully changed resource state even though the local process did not complete its corresponding transaction-log update.

The transaction Header provides persistent operation context, while resource discovery helps recover the actual state of the cloud environment.

### 3.5 Separate Rollback Handler

OS Upgrade rollback is exposed through a separate Runtime handler:

[`OsUpgradeRollbackHandler`](https://github.com/<OWNER>/convec-runtime/blob/main/handlers/os_upgrade/os_upgrade_rollback_handler.py)

The rollback handler validates its input parameters, reconstructs the relevant WSN and execution context, loads dynamic resources, and invokes the transaction controller's rollback mechanism.

The rollback WSN can include the failed execution identifier to distinguish rollback operations associated with different upgrade attempts.

The handler then updates the rollback workflow scope and reports completion.

This separation makes rollback an explicit operation rather than assuming that every Runtime failure, timeout, or cancellation automatically reverses cloud-side effects.

### 3.6 OS Upgrade Execution Overview

```mermaid
flowchart TD
    A["OsUpgradeHandler"] --> B["Validate Parameters"]
    B --> C["Load Dynamic Resources"]
    C --> D{"Existing Transaction Header?"}

    D -- No --> E["Load Static Resource Information"]
    E --> F["Create Initial ContextData"]
    D -- Yes --> G["Load Persisted Transaction Context"]

    F --> H["Checkpoint"]
    G --> H

    H --> I["execute_transactions()"]
    I --> J["Execute Ordered Actions"]

    J --> K["Persist Execute TxLogs"]
    K --> L{"All Actions Successful?"}

    L -- Yes --> M["Update WSN and Progress"]
    M --> N["Return Success"]

    L -- No --> O["Return Handler Failure"]
    O --> P["Explicit Rollback Handler"]
    P --> Q["Reconstruct Transaction Context"]
    Q --> R["rollback_transactions()"]
    R --> S["Compensate in Reverse Order"]
    S --> T["Update Rollback WSN and Progress"]
```

## 4. Idempotency and Compensation Considerations

The transaction controller provides persistent orchestration and recovery, but it cannot guarantee that external cloud API calls execute exactly once.

For example, an API request may succeed on the cloud platform while the local process terminates before the corresponding Execute TxLog is marked `COMPLETED`.

When the operation resumes, the controller may need to invoke the Action again.

Action implementations should therefore inspect the current resource state before performing changes.

Examples include:

- Checking whether a server is already stopped before requesting another stop.
- Checking whether a port is already detached or attached.
- Checking whether a target volume or snapshot already exists.
- Discovering an already-created target server instead of creating another one.
- Checking whether a compensating operation has already been applied.

The same principle applies to rollback Actions. A compensating function should inspect current resource state before attempting to reverse an operation again.

This is an Action-level design requirement, not a blanket guarantee that every operation in the current implementation is idempotent.

The transaction framework should be understood as providing persistent execution coordination, recovery support, and compensating rollback—not an atomic transaction across independent cloud services.

## 5. Migration Allocation Workflows

CloudConvection also provides migration-related cloud orchestration through three allocation strategies:

- Resource Balance.
- Critical Balance.
- Cluster Balance.

These strategies are implemented in separate allocation controllers and share the lower-level migration component.

### 5.1 Migration Component

The reusable migration component is located under:

[`modules/cloud/migration/`](https://github.com/<OWNER>/convec-runtime/tree/main/modules/cloud/migration)

Its main controller is:

[`migration_controller.py`](https://github.com/<OWNER>/convec-runtime/blob/main/modules/cloud/migration/migration_controller.py)

The component also includes migration-related services for allocation, resource handling, OpenStack interaction, and migration record management.

The allocation controllers calculate migration plans, while the lower-level migration component is responsible for the migration operations.

These responsibilities should remain distinct when describing the system.

### 5.2 Resource Balance

Resource Balance identifies source hosts with high CPU or memory utilization and selects eligible destination hosts with available capacity.

Its allocation strategy considers VM characteristics, including resource usage, production landscape, and priority.

The controller produces `Allocation` objects representing selected source and destination assignments.

Source code:

[`resource_balance_handler.py`](https://github.com/<OWNER>/convec-runtime/blob/main/handlers/balance/resource_balance/resource_balance_handler.py)

[`resource_balance allocation controller`](https://github.com/<OWNER>/convec-runtime/tree/main/handlers/balance/resource_balance/controllers)

### 5.3 Critical Balance

Critical Balance focuses on the distribution of critical VMs across eligible hosts.

It calculates an expected distribution using VM resource characteristics, including memory and volume-related features, and identifies source hosts whose actual distribution exceeds the expected balance.

The controller then selects candidate VMs and destination hosts according to its distribution and capacity criteria.

Source code:

[`critical_balance_handler.py`](https://github.com/<OWNER>/convec-runtime/blob/main/handlers/balance/critical_balance/critical_balance_handler.py)

[`critical_balance allocation controller`](https://github.com/<OWNER>/convec-runtime/tree/main/handlers/balance/critical_balance/controllers)

### 5.4 Cluster Balance

Cluster Balance focuses on VM distribution within clusters.

It considers cluster membership, eligible hypervisors, resource utilization, and VM characteristics when selecting source and destination hosts.

It updates its planned host distribution as allocations are constructed, helping avoid repeatedly planning migrations against an unchanged cluster distribution.

Source code:

[`cluster_balance_handler.py`](https://github.com/<OWNER>/convec-runtime/blob/main/handlers/cluster_management/cluster_balance/cluster_balance_handler.py)

[`cluster_balance allocation controller`](https://github.com/<OWNER>/convec-runtime/tree/main/handlers/cluster_management/cluster_balance/controllers)

### 5.5 Migration Workflow Stages

The migration orchestration should be understood as a sequence of distinct responsibilities:

```mermaid
flowchart TD
    A["Inspect Cloud and Cluster State"] --> B["Calculate Source and Destination Candidates"]
    B --> C["Construct Allocation Objects"]
    C --> D["Prepare Migration Execution Configuration"]
    D --> E["Migration Controller"]
    E --> F["Execute Migration Operations"]
    F --> G["Track Migration Records and Outcomes"]
    G --> H["Reconcile Migration State"]
```

The allocation controllers are responsible for planning. They do not, by themselves, prove that a VM migration has completed successfully.

The migration execution component and its associated records are responsible for the subsequent migration lifecycle.

## 6. Summary

CloudConvection's cloud operation layer combines reusable cloud provider abstractions, operation-specific handlers, and a persistent transaction framework.

The transaction controller provides the foundation for multi-step operations by coordinating ordered Actions, persisting execution history, maintaining shared context, recovering interrupted operations, and performing compensating rollback.

OS Upgrade demonstrates how this framework can be applied to a complex infrastructure workflow involving servers, volumes, snapshots, ports, and orchestration steps.

The migration components demonstrate a complementary pattern in which specialized allocation controllers calculate migration plans and delegate migration execution to a reusable lower-level component.

Together, these mechanisms provide an extensible foundation for orchestrating cloud infrastructure operations while making execution progress, recovery, and external side effects explicit.
