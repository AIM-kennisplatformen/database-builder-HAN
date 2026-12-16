# Code

## Where code belongs

```text
server/src/
├── main.py           Application setup and dependency wiring
├── config.py         Application settings
├── state.py          Services shared for the application lifespan
├── dependencies/    Dependencies supplied to API handlers and MCP tools
├── api/              HTTP requests, responses, and transport handling
├── domain/
│   ├── models/       Domain values and data structures
│   ├── exceptions/   Domain failures shared across workflows
│   ├── ports/        Interfaces and their request and result types
│   └── use_cases/    Workflow decisions and sequencing
└── infrastructure/  Implementations of ports, grouped by capability
```

Keep workflow rules in use cases so they can be understood independently of HTTP and storage.
The API translates between HTTP and domain values, and adapters handle the external systems behind domain ports. [Server source](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/src) · [Request-driven processing decision](adr/ADR-009-request-driven-ingestion.md)

Domain code imports only the Python standard library and other domain modules.
Keep port-specific request and result types beside their interface.
HTTP and MCP handle transport validation, and adapters supply runtime services such as cancellation shielding through ports.

FastAPI startup publishes the initialized services through `state.py`. API handlers and mounted MCP tools resolve services through the same module. Shutdown clears the process-local state before closing the services.

## How to split files

A focused responsibility can live in one module.
When a feature has several cohesive responsibilities, group the files in a feature package and name each file for its own job.
For example, a feature package can have `selection.py` and `processing.py` when selection and processing are separate steps that belong to the same workflow.

Keep feature-specific models, errors, and helpers with the feature that owns them.
Use the shared domain packages for types or failures used across workflows. [Module and package conventions](08-code.naming-conventions.md#modules-and-packages)

Use the [testing strategy](08-code.testing-strategy.md) to choose which boundary to exercise.
