# Testing strategy

Tests should protect domain rules and application workflows through assertions about observable outcomes. Test count and coverage percentage are diagnostics, not targets. Avoid tests that restate model fields or depend on private implementation details.

This strategy applies to [`server/`](../../server/). The employee synchronization and deletion tests are the reference for application workflow tests. Document ingestion has domain, API unit, and persistence tests, but still needs HTTP-driven workflow coverage. The existing API unit tests do not follow the layout required below.

| Layer                 | Test approach                                                                  | Mock boundary                           |
| --------------------- | ------------------------------------------------------------------------------ | --------------------------------------- |
| Domain use cases      | Unit tests for decisions, transitions, and failure handling                    | Domain ports, using `create_autospec()` |
| External adapters     | Isolated tests with production client libraries and recorded HTTP interactions | HTTP transport                          |
| Application workflows | Integration tests through FastAPI with real PostgreSQL, Qdrant, and TypeDB     | External HTTP transport only            |

## Current coverage

The test tree is split into unit tests and integration tests. Unit tests belong only under `server/tests/unit/domain/` and `server/tests/unit/infrastructure/`; integration tests are grouped by application capability.

- [`test_employee_sync.py`](../../server/tests/unit/domain/use_cases/test_employee_sync.py) covers employee use-case outcomes, failures, closure, and cancellation.
- [`test_employee_source.py`](../../server/tests/unit/infrastructure/msgraph/test_employee_source.py) covers Graph request construction, pagination, mapping, and transport failures.
- [`test_employees.py`](../../server/tests/integration/test_employees.py) covers seven employee workflows: successful synchronization, unchanged records, changed records, source failure preserving published data, invalid limits, deletion, and deletion while a sync is active.
- Document ingestion has domain unit tests, Docling and embedding adapter tests, cassette-backed Graph source tests, and PostgreSQL operation tests that arrange ingestion state through the store and read it through HTTP. Those tests do not cover the ingestion workflow through its HTTP endpoint. UBWFRIS coverage should be assessed separately as its API contracts become stable.

The employee integration tests start the application, reset an isolated test database, and use real PostgreSQL. They exercise the employee sync SSE endpoint, the operation read endpoint, and employee deletion through HTTP. Direct database queries are retained for published employee versions and staging state, which have no public read endpoint.

## Integration tests

Start each application workflow through its public HTTP endpoint, using the shared application lifespan, API client, and isolated migrated PostgreSQL fixtures. Create ordinary prerequisite state through public workflows too. Use direct queries or store calls to arrange exceptional states that cannot reasonably be reached through the API, and direct queries to inspect state without a public read endpoint. A test that writes the workflow result through a store and only reads it through HTTP covers the store and read endpoint, not the workflow.

Keep the route, use case, persistence adapters, and PostgreSQL, Qdrant, and TypeDB instances real where they participate in the request. For external HTTP services, use the real client and adapter with cassette replay and a deny transport for unmatched requests. Do not use fakes or replace an internal adapter or domain port in integration tests. Give each source and store that needs test setup its own fixture; do not configure Qdrant or TypeDB as side effects of the Graph client fixture.

Cover representative success, validation, ownership, failure, and feature-gate behavior where relevant. For SSE endpoints, inspect the event sequence, operation identifier, terminal result, and resulting persistent state. For interrupted operations, disconnect or cancel the HTTP request and verify cleanup and preservation of previously published data where applicable. Calling a route function or closing its generator alone is not an API integration test.

Extend this coverage to document metadata and UBWFRIS workflows. Do not infer that every endpoint is covered from testing one capability; add workflows as each API contract becomes stable.

## Unit tests

Put unit tests only in `server/tests/unit/domain/` or `server/tests/unit/infrastructure/`. Do not write unit tests for API routes, request validation, or response formatting; test that behavior through HTTP in integration tests. Do not put unit tests directly under `server/tests/unit/`.

Unit test domain decisions, invariants, and consequential state transitions. For collaborators, use `create_autospec(..., instance=True, spec_set=True)` against the relevant interface, then configure the mock's `return_value` or `side_effect` for each scenario. Do not patch module globals with `monkeypatch`, write hand-built fakes, or substitute in-memory implementations. For use cases, mock [domain ports](../../server/src/domain/ports/) this way.

Use a local async generator for a streaming source, and `aclosing` when consuming a use case's async generator so it closes reliably. Assert emitted events, raised domain errors, and consequential port calls and arguments. Assert call order when it is part of the behavior, such as staging before publication or discarding after failure. Cover generator closure and cancellation separately, checking that cleanup completes. Test a model directly only when it enforces a domain rule.

Current domain unit tests cover employee sync and document ingestion. Add domain coverage for other workflows as their rules are implemented.

## Outbound adapter tests

For external HTTP APIs, use `pytest-recording` cassettes to replay requests and responses captured through the production adapter and client library. Keep the adapter and SDK real; VCR intercepts the HTTP transport. Shared VCR configuration uses replay-only mode and matches method, scheme, host, port, path, query, and body while filtering authorization and volatile credentials.

Sanitized Graph cassettes are committed under [`tests/fixtures/graph`](../../server/tests/fixtures/graph/). Normal tests do not authenticate or record live calls. The integration Graph client uses a deny transport for requests without a cassette, and the root test configuration blocks network access while permitting the configured PostgreSQL host and loopback addresses.

Assert the mapped domain result or error as well as the outbound request. Unexpected calls, mismatched requests, and network fallback must fail. Inject transport failures separately because they have no API response to record.

Production Graph access in [`main.py`](../../server/src/main.py) uses `InteractiveBrowserCredential` with an empty scopes list. The integration tests replace that production client with an anonymous client backed by cassette replay and the deny transport.

## Database tests

Use real PostgreSQL, Qdrant, and TypeDB to verify persistence behavior. Do not unit test database infrastructure with mocked database clients. Integration setup migrates and resets the isolated test database before each workflow and prepares isolated Qdrant and TypeDB state. Use direct SQL, Qdrant queries, and TypeDB queries to assert consequential stored data, temporal history, staging cleanup, and transaction behavior. Give each store its own setup and cleanup fixture. Direct adapter integration tests are appropriate when they isolate a persistence rule more clearly than an HTTP workflow; do not count them as workflow coverage.

Current PostgreSQL integration coverage includes employee synchronization and deletion, and document ingestion operation persistence. Document ingestion still needs HTTP-driven integration coverage with real Qdrant and TypeDB instances.

## Other adapter tests

Test workbook parsers with representative workbooks and meaningful parsed or rejected outcomes. UBWFRIS parser tests are not yet present.

## Layout and review

Keep unit tests under the domain and infrastructure directories only. Group integration tests by application capability, keeping related workflows together until a module grows enough to justify splitting it. Use fixtures for reusable collaborator construction and cleanup; give each source or store that needs setup its own fixture. Keep scenario-specific mock configuration, generators, and expected values local to the test. Split tests when setup branches represent different behaviors.

Each test should protect a real regression, use an expectation independent of the implementation under test, and survive a refactor that preserves behavior. Avoid duplicating scenarios across layers unless each layer verifies a distinct guarantee. Keep schema tests only where they protect a documented API compatibility promise.

Run the suite from `server/` with `uv run pytest`; the [test configuration](../../server/pyproject.toml) also provides a coverage task.
