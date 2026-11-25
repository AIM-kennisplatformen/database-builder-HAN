# Testing strategy

Tests should protect domain rules and application workflows through assertions about observable outcomes. Test count and coverage percentage are diagnostics, not targets. Avoid tests that restate model fields or depend on private implementation details.

This strategy applies to [`server/`](../../server/). The current suite concentrates on employee synchronization and its Graph adapter. Document metadata and UBWFRIS routes exist, but their domain and integration workflows do not yet have tests.

| Layer | Test approach | Mock boundary |
| --- | --- | --- |
| Domain use cases | Unit tests for decisions, transitions, and failure handling | Domain ports, using `create_autospec()` |
| External adapters | Isolated tests with production client libraries and recorded HTTP interactions | HTTP transport |
| Application workflows | Integration tests through FastAPI with real PostgreSQL | External HTTP transport only |

## Current coverage

The test tree is split into unit tests and integration tests. Unit tests follow the domain and infrastructure areas; integration tests are grouped by application capability.

- [`test_employee_sync.py`](../../server/tests/unit/domain/use_cases/test_employee_sync.py) covers employee use-case outcomes, failures, closure, and cancellation.
- [`test_employee_source.py`](../../server/tests/unit/infrastructure/msgraph/test_employee_source.py) covers Graph request construction, pagination, mapping, and transport failures.
- [`test_employees.py`](../../server/tests/integration/test_employees.py) covers seven employee workflows: successful synchronization, unchanged records, changed records, source failure preserving published data, invalid limits, deletion, and deletion while a sync is active.
- There are no document metadata or UBWFRIS unit or integration tests yet. The routes exist under [`api/routes/documents`](../../server/src/api/routes/documents/) and [`api/routes/ubwfris`](../../server/src/api/routes/ubwfris/).

The employee integration tests start the application, reset an isolated test database, and use real PostgreSQL. They exercise the employee sync SSE endpoint, the operation read endpoint, and employee deletion through HTTP. Direct database queries are retained for published employee versions and staging state, which have no public read endpoint.

## Integration tests

Use HTTP requests to test complete application workflows. Keep the route, use case, persistence adapter, and PostgreSQL real where they participate in the request. Replace external services at the HTTP transport boundary; do not mock an internal adapter or domain port.

Cover representative success, validation, ownership, failure, and feature-gate behavior where relevant. For SSE endpoints, inspect the event sequence, operation identifier, terminal result, and resulting persistent state. For interrupted operations, disconnect or cancel the HTTP request and verify cleanup and preservation of previously published data where applicable. Calling a route function or closing its generator alone is not an API integration test.

Extend this coverage to document metadata and UBWFRIS workflows. Do not infer that every endpoint is covered from testing one capability; add workflows as each API contract becomes stable.

## Domain tests

Unit test domain decisions, invariants, and consequential state transitions. For use cases, mock [domain ports](../../server/src/domain/ports/) with `create_autospec(..., instance=True, spec_set=True)` and configure outcomes or failures for each scenario.

Use a local async generator for a streaming source, and `aclosing` when consuming a use case's async generator so it closes reliably. Assert emitted events, raised domain errors, and consequential port calls and arguments. Assert call order when it is part of the behavior, such as staging before publication or discarding after failure. Cover generator closure and cancellation separately, checking that cleanup completes. Use an in-memory fake when its state behavior is the subject of the test; avoid building one for routine orchestration. Test a model directly only when it enforces a domain rule.

Current domain unit tests cover employee sync. Add domain coverage for document metadata and UBWFRIS as their rules and workflows are implemented.

## Outbound adapter tests

For external HTTP APIs, use `pytest-recording` cassettes to replay requests and responses captured through the production adapter and client library. Keep the adapter and SDK real; VCR intercepts the HTTP transport. Shared VCR configuration uses replay-only mode and matches method, scheme, host, port, path, query, and body while filtering authorization and volatile credentials.

Sanitized Graph cassettes are committed under [`tests/fixtures/graph`](../../server/tests/fixtures/graph/). Normal tests do not authenticate or record live calls. The integration Graph client uses a deny transport for requests without a cassette, and the root test configuration blocks network access while permitting the configured PostgreSQL host and loopback addresses.

Assert the mapped domain result or error as well as the outbound request. Unexpected calls, mismatched requests, and network fallback must fail. Inject transport failures separately because they have no API response to record.

Production Graph access in [`main.py`](../../server/src/main.py) uses `InteractiveBrowserCredential` with an empty scopes list. The integration tests replace that production client with an anonymous client backed by cassette replay and the deny transport.

## Database tests

Use real PostgreSQL to verify persistence behavior that unit tests cannot establish. Integration setup migrates and resets the isolated test database before each workflow. Assert consequential stored data, temporal history, staging cleanup, and transaction behavior. Add direct adapter tests when they isolate a database rule more clearly than an HTTP workflow.

Current PostgreSQL integration coverage is for employee synchronization and deletion. Document and UBWFRIS persistence workflows still need integration coverage.

## Other adapter tests

Test workbook parsers with representative workbooks and meaningful parsed or rejected outcomes. UBWFRIS parser tests are not yet present.

## Layout and review

Keep unit tests organized around domain and infrastructure modules. Group integration tests by application capability, keeping related workflows together until a module grows enough to justify splitting it. Put shared setup in `conftest.py`; keep scenario-specific mocks, generators, and expected values local to the test.

Each test should protect a real regression, use an expectation independent of the implementation under test, and survive a refactor that preserves behavior. Avoid duplicating scenarios across layers unless each layer verifies a distinct guarantee. Keep schema tests only where they protect a documented API compatibility promise.

Run the suite from `server/` with `uv run pytest`; the [test configuration](../../server/pyproject.toml) also provides a coverage task.
