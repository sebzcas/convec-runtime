# convec-runtime

Part of [CloudConvection](https://github.com/sebzcas/CloudConvection).

`convec-runtime` is the worker-side execution service and cloud-operation runtime of CloudConvection. It consumes dispatched task executions, acquires database-backed leases, loads and runs handlers, renews execution ownership, handles interruption, and reports outcomes.

It also contains cloud provider adapters, internal resource models, cloud modules, migration services, transaction support, and business handlers.

```mermaid
flowchart TB
    API[REST API / Django]

    subgraph Control["convec-control"]
        Scheduler[Task Scheduler]
        Dispatcher[Task Dispatcher]
        Recovery[Recovery Manager]
        Aggregator[Task / Batch Aggregator]
    end

    subgraph Messaging["Redis"]
        Streams[Redis Streams]
    end

    subgraph Runtime["convec-runtime"]
        Consumer[Stream Consumer]
        Lease[Lease Manager]
        Executor[Task Executor]
        Handler[Handler Registry]
    end

    DB[(PostgreSQL)]
    Cloud[Cloud Platforms]

    API --> Scheduler
    Scheduler --> DB
    Dispatcher --> Streams
    Recovery --> DB
    Recovery --> Streams
    Aggregator --> DB

    Streams --> Consumer
    Consumer --> Lease
    Lease --> DB
    Lease --> Executor
    Executor --> Handler
    Handler --> Cloud
    Executor --> DB
```

Related repository: `convec-control` (https://github.com/sebzcas/convec-control)

_See the [CloudConvection Architecture Overview](https://github.com/sebzcas/CloudConvection/blob/main/docs/architecture.md) for the overall system architecture._

## Responsibilities

- Consume Redis Streams messages through consumer groups.
- Apply bounded local concurrency and backpressure.
- Recover pending stream entries using `XAUTOCLAIM`.
- Acquire and renew execution leases before running handlers.
- Use fencing tokens to protect execution ownership.
- Dynamically load handler classes by handler key.
- Handle execution timeout, cancellation, shutdown, and cleanup.
- Report success, failure, timeout, cancellation, or reconciliation outcomes.
- Provide AWS and OpenStack provider adapters.
- Implement cloud-operation handlers such as OS Upgrade and VM balance workflows.

## Main implementation areas

| Path                               | Responsibility                                                                                  |
|------------------------------------|-------------------------------------------------------------------------------------------------|
| `core/controllers/consumer.py`     | Redis stream consumption, local task tracking, pending-entry recovery, acknowledgement          |
| `core/controllers/executor.py`     | Execution context loading, lease acquisition, handler invocation, timeout/interruption handling |
| `core/managers/lease_manager.py`   | Lease acquisition, renewal, ownership, and interruption checks                                  |
| `core/managers/heartbeat.py`       | Worker heartbeat/status maintenance                                                             |
| `core/services/result_reporter.py` | Persist execution results                                                                       |
| `core/services/streams.py`         | Runtime stream access support                                                                   |
| `core/handler.py`                  | Handler base classes and handler execution interface                                            |
| `handlers/`                        | Business operation handlers                                                                     |
| `modules/cloud/providers/`         | Cloud provider abstraction and AWS/OpenStack adapters                                           |
| `modules/cloud/migration/`         | Lower-level migration allocation/execution services                                             |
| `modules/task_transaction/`        | Transaction log and transaction orchestration support                                           |
| `orm/`                             | Runtime-side ORM models and database helpers                                                    |
| `_sqls/`                           | SQL schema and history-table scripts                                                            |

## Execution boundary

Runtime acknowledges a stream message after successful database lease acquisition, not after handler completion. The lease is the execution-ownership mechanism; Redis is the dispatch transport.

If a handler cannot be safely stopped or its external side effects cannot be determined, Runtime can report `NEEDS_RECONCILIATION` instead of treating the outcome as an ordinary retryable failure.

## Cloud operation documentation

- [Execution lifecycle](docs/execution-lifecycle.md)
- [Handler development](docs/handler-development.md)
- [Cloud providers](docs/cloud-providers.md)
- [Cloud operations](docs/cloud-operations.md)
- [Migration allocation strategies](docs/migration-allocation.md)


## Getting Started

### 1. Install Dependencies

It is recommended to use a Python virtual environment.

```bash
pip install -r requirements.txt
```

### 2. Configure the Runtime

Review the configuration for the selected environment before starting the worker.

The `--env` argument specifies which environment configuration to load. For example, `local` loads the local environment configuration.

Make sure the required database and Redis configurations are correctly configured.

### 3. Start a Worker

```bash
python main.py \
    --worker-name worker-001 \
    --groups shenyang hohhot \
    --env local
```

**Command-line arguments:**

| Argument        | Description                                |
|-----------------|--------------------------------------------|
| `--worker-name` | Unique name identifying the Runtime worker |
| `--groups`      | Task groups consumed by this worker        |
| `--env`         | Environment configuration to load          |

A worker can subscribe to multiple task groups. The configured groups should correspond to the groups used by Control when dispatching tasks.
