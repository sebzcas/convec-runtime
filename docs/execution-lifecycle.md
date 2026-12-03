# Runtime Execution Lifecycle

The Runtime component is responsible for consuming dispatched task executions, acquiring execution ownership, invoking handlers, maintaining execution leases, and reporting execution outcomes.

Its execution lifecycle combines Redis Streams message consumption with database-backed lease coordination. Redis provides message delivery and pending-entry recovery, while PostgreSQL maintains authoritative task execution state and execution ownership.

## 1. Consumer Responsibilities

The consumer reads messages from Redis Streams using consumer groups. It maintains a local task map keyed by stream and message ID, preventing the same message from being scheduled more than once concurrently within one Runtime process.

The consumer applies backpressure using `max_concurrency`. When capacity is exhausted, it waits for a local task to complete before reading more messages.

The supplied runtime configuration includes:

| Setting             |     Default |
|---------------------|------------:|
| `max_concurrency`   |        `10` |
| `recovery_interval` | `5` seconds |
| `recovery_count`    |        `10` |
| `pel_min_idle_ms`   |     `60000` |
| `block_ms`          |      `3000` |
| `consumer_group`    |    Required |

The consumer runs two independent loops:

- **Consume loop:** Reads new messages using Redis `XREADGROUP` with the `>` ID.
- **Recovery loop:** Periodically uses `XAUTOCLAIM` to reclaim sufficiently idle pending entries from the consumer group's Pending Entries List (PEL).

These loops allow Runtime to process new dispatches while recovering messages that were previously delivered but not fully acknowledged.

## 2. Message Processing and Acknowledgement

For each received message, Runtime performs the following steps:

1. Decode the message and extract `task_execution_id`.
2. Acknowledge malformed messages so they do not remain permanently pending.
3. Load and validate the corresponding task execution and related records.
4. Attempt database lease acquisition.
5. After the lease transaction commits successfully, invoke the consumer's acquisition callback to acknowledge the Redis message using `XACK`.
6. Continue handler execution independently of Redis pending-entry tracking.

An important semantic distinction is that `XACK` confirms that Runtime has acquired execution ownership; it does not indicate that the business task has completed.

Acknowledgement occurs only after the database lease transaction has committed. This ordering ensures that a message is not acknowledged before execution ownership has been established.

If acknowledgement fails after lease acquisition, Runtime continues executing the task. The message may subsequently be encountered by pending-entry recovery, where the persisted database state and lease information are used to determine whether execution should proceed.

The consumer distinguishes three processing outcomes:

- **ACK:** The message can be acknowledged, including messages that are malformed, missing, deleted, or already associated with terminal executions.
- **RETRY:** The message remains pending for subsequent recovery or processing.
- **ACKED:** The message has already been acknowledged, typically after successful lease acquisition.

## 3. Database-Backed Execution Lease

The execution lease is the central mechanism for coordinating execution ownership across distributed Runtime workers.

A Redis message alone does not grant a worker the right to execute a task. Before invoking a handler, Runtime must successfully acquire a lease associated with the corresponding `TaskExecution` record.

The lease uses two important fields:

- `lease_owner`: Identifies the Runtime worker that currently owns the execution.
- `fencing_token`: A monotonically increasing ownership token used to distinguish successive execution owners.

### 3.1 Lease Acquisition

After loading and validating the task execution, Runtime attempts to acquire its lease through the LeaseManager.

Lease acquisition is coordinated through PostgreSQL and is performed transactionally. The database state determines whether the execution can be acquired, rather than relying on Redis message delivery status alone.

A successful acquisition establishes the execution owner and its fencing token, together with the lease expiration information.

The executor proceeds to handler execution only after the acquisition succeeds.

If acquisition fails, Runtime resolves the message according to the persisted execution state instead of blindly executing it again.

### 3.2 Lease Renewal

A lease is time-limited. For long-running handlers, Runtime must periodically renew the lease to maintain execution ownership.

During handler execution, the executor coordinates:

- Handler execution.
- Periodic lease renewal.
- Interruption monitoring.

Lease renewal extends the execution's ownership period while the worker continues to hold a valid lease.

If renewal fails or the lease manager detects that ownership is no longer valid, Runtime signals lease loss to the executor.

Lease loss takes priority over ordinary handler completion. A worker that no longer owns the execution must not report itself as the current execution owner.

### 3.3 Fencing Token and Stale Worker Protection

A fencing token distinguishes the current execution owner from previous owners.

When an execution lease expires and Control processes the expired lease, it increments the execution's fencing token while transitioning the execution to `NEEDS_RECONCILIATION`.

The previous Runtime worker still holds its original token, which is now stale.

Subsequent renewal or completion operations using that old token fail ownership validation. This prevents a stale worker from overwriting the execution state after Control has already taken over reconciliation.

Fencing is particularly important when a worker becomes temporarily unresponsive, loses connectivity, or continues running after its lease has expired.

### 3.4 Lease Expiration and Control Reconciliation

Runtime and Control have separate responsibilities:

- **Runtime:** Acquires and renews execution leases while handlers are running.
- **Control:** Detects expired leases and reconciles the corresponding execution state.

Control periodically examines running executions whose leases have expired. After locking and revalidating the affected records, it increments the fencing token, marks the execution as `NEEDS_RECONCILIATION`, and clears the expired lease ownership fields.

If the expired execution is the latest execution of its TaskInstance, Control also updates the TaskInstance to `NEEDS_RECONCILIATION`.

Lease expiration does not automatically trigger another execution attempt. The previous handler may have performed external side effects before losing its lease, and its actual completion state may be unknown. Reconciliation is required before deciding how to proceed.

## 4. Execution Context and Handler Loading

The executor builds a task context from the persisted `TaskExecution`, `TaskInstance`, and `TaskDefinition` records.

Handler classes are dynamically loaded and cached by `handler_key`.

The supplied example maps:

- `demo.hello` → `handlers.demo.hello_handler.HelloHandler`

A handler must subclass the supported synchronous or asynchronous handler base class:

- `SyncHandler`
- `AsyncHandler`

The executor constructs the corresponding HandlerContext and invokes the handler through the appropriate execution path.

A parent batch TaskInstance is not directly executable by Runtime. Child task executions are the executable units.

## 5. Handler Execution and Interruption Monitoring

After acquiring the lease and acknowledging the Redis message, the executor creates the HandlerContext and invokes the configured handler.

During execution, Runtime monitors both execution ownership and external interruption requests.

The executor coordinates three concurrent activities:

1. Handler execution.
2. Lease renewal.
3. Interruption monitoring, including cancellation and timeout requests.

If the lease is lost, the executor stops treating the handler's eventual result as an authoritative execution outcome.

For timeout, cancellation, or shutdown, Runtime signals the handler and allows a grace period for cleanup. During this period, lease renewal continues so that the worker can retain ownership while attempting to stop the handler safely.

If the handler cannot be confirmed stopped within the grace period, Runtime reports `NEEDS_RECONCILIATION` rather than treating the operation as an ordinary failure.

A synchronous handler running in a thread cannot be forcibly terminated safely merely by cancelling the awaiting asyncio task. Handler implementations should therefore support cooperative interruption and cleanup wherever possible.

## 6. Timeout Semantics

`run_timeout` is read from `TaskInstance.config` and is measured in seconds.

- `0` or `None` means no execution time limit.
- A positive value specifies the maximum execution duration for one `TaskExecution` attempt.

The timeout applies to an individual execution attempt, not the entire logical TaskInstance retry window.

When the timeout is reached, Runtime initiates cooperative interruption and cleanup. If the handler stops successfully, the execution is reported as `TIMEOUT`.

If the handler cannot be confirmed stopped or its external side effects remain uncertain, Runtime reports `NEEDS_RECONCILIATION`.

## 7. Execution Outcome Reporting

The executor distinguishes several execution outcomes:

- Successful completion.
- Ordinary handler failure.
- Timeout.
- Cancellation.
- Runtime shutdown.
- Lease loss.
- Unresolved handler cleanup.

A `HandlerExecutionError` can indicate whether a failure is retryable or whether reconciliation is required.

Other unhandled exceptions are reported as failures with diagnostic traceback information.

Runtime reports execution outcomes through the ResultReporter and completes the execution lifecycle through the lease-management and result-reporting mechanisms.

Lease ownership must be validated when applying execution results. A stale worker must not be allowed to overwrite a newer execution state.

The resulting `TaskExecution` state is subsequently observed by Control, which synchronizes the corresponding logical `TaskInstance` and applies the configured retry or reconciliation policy.

## 8. Resolving Executions That Cannot Acquire a Lease

When lease acquisition fails, Runtime inspects the persisted execution state to determine whether the message should be acknowledged or left pending.

| Execution state                                                | Runtime behavior                                                   |
|----------------------------------------------------------------|--------------------------------------------------------------------|
| Missing or deleted execution                                   | Acknowledge and stop processing                                    |
| Terminal execution                                             | Acknowledge and stop processing                                    |
| `RUNNING` or `CANCELING`                                       | Do not execute again; Control handles expired-lease reconciliation |
| `PENDING` with `PUBLISHED` dispatch status                     | Leave pending for retry/recovery handling                          |
| Pending execution with dispatch not yet confirmed or uncertain | Leave pending for Control's dispatch recovery                      |

Runtime does not take over Control's dispatch-recovery responsibility.

This separation prevents message redelivery from being mistaken for authorization to execute a task again.

## 9. Two Separate Recovery Mechanisms

CloudConvection has two distinct recovery mechanisms operating at different layers.

### Redis Pending-Entry Recovery

Runtime's recovery loop uses `XAUTOCLAIM` to reclaim sufficiently idle pending stream entries.

Its responsibility is to recover messages that remain in the Redis consumer group's PEL, for example when a consumer fails before acknowledging a message.

It does not independently determine whether a task execution should be retried at the business level.

### Control Dispatch Recovery

Control's dispatch recovery examines persisted dispatch state and checks whether the corresponding indexed Redis message exists.

It handles uncertain dispatch outcomes, stale dispatch claims, and missing messages according to the configured dispatch policy.

These mechanisms complement one another:

- Redis pending-entry recovery handles message delivery and acknowledgement.
- Control dispatch recovery handles the consistency between persisted dispatch state and Redis message existence.

Neither mechanism should be described as the same retry loop.

## 10. Execution Lifecycle Diagram

The following diagram summarizes the interaction between message consumption, lease acquisition, handler execution, lease maintenance, and result reporting.

```mermaid
flowchart TD
    A["Redis Streams Consumer"] --> B["Executor"]
    B --> C["Load Task Context"]
    C --> D["Acquire Lease"]
    D --> E{"Lease acquired?"}

    E -- No --> F["Resolve Unacquired Message"]
    F --> G["ACK / RETRY / Wait for Control Recovery"]

    E -- Yes --> H["XACK Redis Message"]
    H --> I["Create HandlerContext"]
    I --> J["Load SyncHandler / AsyncHandler"]
    J --> K["Execute Handler"]

    K -. concurrent .-> L["Lease Renewal"]
    K -. concurrent .-> M["Interruption Monitoring"]

    L --> N{"Lease still valid?"}
    N -- No --> O["Signal Lease Loss"]
    O --> P["Stop Treating Handler Result as Authoritative"]

    M --> Q{"Interruption Requested?"}
    Q -- Yes --> R["Cooperative Stop and Cleanup"]
    Q -- No --> K

    K --> S{"Execution Outcome"}
    R --> S

    S --> T["Success / Failure / Timeout / Canceled"]
    S --> U["Unresolved Cleanup / Lease Lost"]

    T --> V["ResultReporter"]
    U --> V

    V --> W["Validate and Complete Execution State"]
    W --> X["TaskExecution State"]
    X --> Y["Control Synchronizes TaskInstance"]

    Y -. expired lease .-> Z["Control Lease Reconciliation"]
    Z -.-> X
```

## 11. Lease Expiration and Fencing Sequence

The following sequence illustrates how fencing protects execution state when a lease expires while a Runtime worker is still running.

```mermaid
sequenceDiagram
    participant R1 as Runtime A
    participant DB as PostgreSQL
    participant C as Control
    participant R2 as Runtime B

    R1->>DB: Acquire Lease
    DB-->>R1: owner=A, token=12
    Note over R1,DB: Runtime A executes Handler<br/>and periodically renews the lease

    Note over DB: Lease expires

    C->>DB: Detect and revalidate expired Lease
    C->>DB: Increment fencing token<br/>Mark NEEDS_RECONCILIATION
    Note over DB: token=13

    R1->>DB: Renew or finish using token=12
    DB-->>R1: Ownership validation fails

    R2->>DB: Attempt to acquire execution
    DB-->>R2: Acquisition rejected<br/>Execution requires reconciliation

    Note over R1,R2: Neither stale ownership nor message redelivery<br/>authorizes another execution attempt
```

The sequence demonstrates that lease expiration is not equivalent to a normal retry. Once Control has invalidated the previous fencing token and marked the execution as requiring reconciliation, the old Runtime worker can no longer renew or complete that execution using its stale ownership information.

## 12. Design Considerations

The Runtime execution model is based on several important design decisions:

- **Database-backed ownership:** Execution ownership is established and validated through PostgreSQL rather than inferred from Redis message delivery.
- **Fencing against stale workers:** Fencing tokens prevent previous owners from updating execution state after ownership has been invalidated.
- **Acknowledgement after acquisition:** Redis messages are acknowledged only after the database lease transaction commits.
- **Independent recovery responsibilities:** Runtime recovers pending Redis messages, while Control manages dispatch recovery and expired-lease reconciliation.
- **Explicit uncertainty handling:** Unresolved handler execution and uncertain external side effects are represented as `NEEDS_RECONCILIATION`, rather than being treated as ordinary failures.
- **Cooperative interruption:** Handlers should support interruption and cleanup because asynchronous cancellation cannot safely terminate arbitrary synchronous operations.

Together, these mechanisms provide a distributed execution model that coordinates task ownership, message delivery, handler execution, and failure recovery without assuming exactly-once execution.
