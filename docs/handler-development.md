# Handler Development

## 1. Handler Role

A Handler implements the business operation associated with a task definition. Runtime is responsible for loading, managing, and invoking Handlers, while Control is responsible for task orchestration, scheduling, and dispatch.

The executor dynamically loads Handler classes using the configured `handler_key` and caches loaded classes to avoid repeatedly importing and resolving the same implementation.

This design separates task orchestration from business execution and allows new cloud operations or custom tasks to be integrated without changing the Runtime execution engine.

## 2. Supported Handler Styles

The framework supports two Handler execution styles:

- **SyncHandler** — for synchronous operations, including conventional blocking business logic and cloud API workflows.
- **AsyncHandler** — for asynchronous operations that benefit from coroutine-based execution and non-blocking I/O.

A concrete Handler must subclass the appropriate base class so Runtime can invoke it through the expected execution lifecycle.

The executor handles the differences between synchronous and asynchronous execution, allowing both styles to participate in the same task execution, lease management, timeout, interruption, and result-reporting mechanisms.

The supplied demo mapping includes:

| Property    | Value                         |
|-------------|-------------------------------|
| Handler key | `demo.hello`                  |
| Module      | `handlers.demo.hello_handler` |
| Class       | `HelloHandler`                |

This mapping illustrates how a task definition can reference a Handler implementation through its configured key rather than directly coupling task orchestration to a Python class.

## 3. Execution Context

Handlers receive the runtime-provided execution context and operation parameters.

The execution context provides access to the relevant persisted task records and execution information, including:

- `TaskExecution`
- `TaskInstance`
- `TaskDefinition`

Handlers should use the task execution identity and context supplied by Runtime rather than independently inventing execution identifiers.

This ensures that Handler behavior remains associated with the correct execution attempt and can participate in Runtime's execution-state management and result-reporting mechanisms.

## 4. Handler Lifecycle Customization

In addition to implementing the main business operation, a Handler can customize its behavior at important lifecycle events.

The base Handler interfaces provide extension points for handling timeout and interruption events:

- `handle_timeout()`
- `handle_interruption()`

Concrete Handlers can override these methods to implement operation-specific behavior.

For example:

- A cloud provisioning Handler may need to inspect whether a resource was created before deciding how to handle a timeout.
- A long-running migration Handler may need to stop issuing new operations and perform cleanup when interrupted.
- A multi-step infrastructure Handler may need to release temporary resources or persist intermediate operation state before exiting.
- A Handler performing external operations may need to distinguish a safely interrupted operation from one whose side effects remain uncertain.

These hooks allow individual Handlers to define their own interruption and cleanup policies without embedding business-specific logic in the generic Runtime executor.

The default lifecycle behavior remains managed by the base Handler and executor. Custom implementations should preserve the expected execution and result-reporting contracts.

## 5. Timeouts and Cooperative Interruption

`run_timeout` is configured in seconds on the TaskInstance.

- `0` and `None` mean unlimited execution time.
- A positive value specifies the execution time limit for one `TaskExecution` attempt.

Runtime manages timeout detection and coordinates interruption with the running Handler.

When a timeout, cancellation, or shutdown request occurs, Runtime signals the Handler and allows a grace period for cooperative cleanup. During this period, lease renewal continues so that execution ownership can be maintained while the Handler attempts to stop safely.

The Handler can customize its response by overriding `handle_timeout()` and `handle_interruption()`.

This is particularly important for synchronous Handlers. Cancelling an asyncio task that awaits a worker thread does not forcibly terminate the underlying synchronous function or undo external side effects.

Handlers that perform long-running work should therefore be designed with cooperative interruption and cleanup in mind.

If the Handler cannot be confirmed stopped within the configured grace period, or if its external side effects remain uncertain, Runtime reports `NEEDS_RECONCILIATION` rather than treating the operation as an ordinary failure.

## 6. Idempotency and External Side Effects

A Handler may be invoked in an environment where dispatch messages are duplicated or an earlier execution attempt ended with an uncertain outcome.

Before repeating a cloud operation, inspect the current resource state and make the operation safe to repeat wherever possible.

Examples include:

- Checking whether a resource already exists before creating it.
- Checking attachment state before attaching or detaching a resource.
- Discovering resources created by an earlier attempt.
- Checking whether a requested state transition has already been completed.

If the Handler cannot determine whether an external side effect occurred, it should report or propagate an outcome that requires reconciliation rather than claiming a clean failure that can be blindly retried.

Idempotency and reconciliation are especially important for infrastructure operations because external cloud API calls and local execution-state updates cannot generally be committed atomically.

## 7. Error Reporting

Handlers should use the execution result and error mechanisms provided by the Runtime framework.

Where supported, `HandlerExecutionError` can communicate:

- Whether a failure is retryable.
- Whether reconciliation is required.

These attributes allow the executor and Control to distinguish ordinary operation failures from uncertain outcomes that require further investigation.

A Handler should not mark an operation retryable merely because an exception occurred. It should consider whether the operation may have partially changed external resources and whether repeating it is safe.

## 8. Practical Development Checklist

When implementing a new Handler:

- Select `SyncHandler` or `AsyncHandler` according to the operation's execution model.
- Validate required parameters before making cloud changes.
- Use the runtime-provided task execution context and identity.
- Use provider abstractions and internal resource models where available.
- Override `handle_timeout()` and `handle_interruption()` when the operation requires custom timeout, cancellation, or cleanup behavior.
- Check resource state before create, attach, detach, update, or delete operations.
- Make forward and compensating operations repeatable wherever feasible.
- Keep long-running operations cooperatively interruptible.
- Distinguish known failures from uncertain external outcomes.
- Report progress and results through the Handler and Runtime interfaces.

## 9. Extensibility

The Handler framework is designed to support different execution models and operation-specific lifecycle behavior through a consistent Runtime interface.

Its extensibility comes from several complementary capabilities:

- **Execution model flexibility:** Both synchronous and asynchronous Handlers are supported.
- **Dynamic integration:** Handlers are resolved through configurable keys and loaded dynamically.
- **Lifecycle customization:** Handlers can override timeout and interruption hooks to implement custom cleanup and recovery behavior.
- **Cloud provider abstraction:** Handlers can reuse provider interfaces instead of directly coupling business logic to a specific cloud SDK.
- **Operation-level recovery:** Handlers can inspect external resource state and cooperate with retry, reconciliation, and compensating transaction mechanisms.

This allows new business operations and cloud automation workflows to be introduced primarily through independent Handler implementations, while the Runtime engine continues to provide a shared execution lifecycle.
