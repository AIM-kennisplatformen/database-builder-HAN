# Testing strategy

Tests should protect domain rules and application workflows through assertions about observable outcomes. Test count and coverage percentage are diagnostics, not targets. Avoid tests that restate model fields or depend on private implementation details.

This strategy applies to [`server/`](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server). See the [Code chapter](08-code.md#where-code-belongs) for the application boundaries these tests exercise.

| Layer                 | Test approach                                                                  | Mock boundary                           |
| --------------------- | ------------------------------------------------------------------------------ | --------------------------------------- |
| Domain use cases      | Unit tests for decisions, transitions, and failure handling                    | Domain ports, using `create_autospec()` |
| External adapters     | Isolated tests with production client libraries and recorded HTTP interactions | HTTP transport                          |
| Application workflows | Integration tests through FastAPI with real PostgreSQL, Qdrant, and TypeDB     | External HTTP transport only            |

## Integration tests

Start each application workflow through its public HTTP endpoint, using the shared application lifespan, API client, and isolated migrated PostgreSQL fixtures. Create ordinary prerequisite state through public workflows too. Use direct queries or store calls to arrange exceptional states that cannot reasonably be reached through the API, and direct queries to inspect state without a public read endpoint. A test that writes the workflow result through a store and only reads it through HTTP covers the store and read endpoint, not the workflow.

Keep the route, use case, persistence adapters, and PostgreSQL, Qdrant, and TypeDB instances real where they participate in the request. For external HTTP services, use the real client and adapter with cassette replay and a deny transport for unmatched requests. Do not use fakes or replace an internal adapter or domain port in integration tests. Give each source and store that needs test setup its own fixture; do not configure Qdrant or TypeDB as side effects of the Microsoft Graph client fixture.

Cover representative success, validation, ownership, failure, and feature-gate behavior where relevant. For SSE endpoints, inspect the event sequence, operation identifier, terminal result, and resulting persistent state. For interrupted operations, disconnect or cancel the HTTP request and verify cleanup and preservation of previously published data where applicable. Calling a route function or closing its generator alone is not an API integration test.

## Unit tests

Put unit tests only in `server/tests/unit/domain/` or `server/tests/unit/infrastructure/`. Do not write unit tests for API routes, request validation, or response formatting; test that behavior through HTTP in integration tests. Do not put unit tests directly under `server/tests/unit/`.

Unit test domain decisions, invariants, and consequential state transitions. For collaborators, use `create_autospec(..., instance=True, spec_set=True)` against the relevant interface, then configure the mock's `return_value` or `side_effect` for each scenario. Do not patch module globals with `monkeypatch`, write hand-built fakes, or substitute in-memory implementations. For use cases, mock [domain ports](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/src/domain/ports) this way.

Use a local async generator for a streaming source, and `aclosing` when consuming a use case's async generator so it closes reliably. Assert emitted events, raised domain errors, and consequential port calls and arguments. Assert call order when it is part of the behavior, such as staging before publication or discarding after failure. Cover generator closure and cancellation separately, checking that cleanup completes. Test a model directly only when it enforces a domain rule.

## Outbound adapter tests

For external HTTP APIs, use `pytest-recording` cassettes to replay requests and responses captured through the production adapter and client library. Keep the adapter and SDK real; VCR intercepts the HTTP transport. Shared VCR configuration uses replay-only mode and matches method, scheme, host, port, path, query, and body while filtering authorization and volatile credentials.

Each suite replays sanitized HTTP cassettes from its own fixtures directory.
The integration Microsoft Graph client uses a deny transport for requests without a cassette, and the root test configuration blocks network access while permitting the configured PostgreSQL host and loopback addresses.
[Unit cassettes](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/tests/unit/fixtures/cassettes) · [Integration cassettes](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/tests/integration/fixtures/cassettes)

Assert the mapped domain result or error as well as the outbound request. Unexpected calls, mismatched requests, and network fallback must fail. Inject transport failures separately because they have no API response to record.

Production Microsoft Graph access in [`main.py`](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py) uses `InteractiveBrowserCredential` with an empty scopes list. The integration tests replace that production client with an anonymous client backed by cassette replay and the deny transport.

## Database tests

Use real PostgreSQL, Qdrant, and TypeDB to verify persistence behavior. Do not unit test database infrastructure with mocked database clients. Integration setup migrates and resets the isolated test database before each workflow and prepares isolated Qdrant and TypeDB state. Use direct SQL, Qdrant queries, and TypeDB queries to assert consequential stored data, temporal history, staging cleanup, and transaction behavior. Give each store its own setup and cleanup fixture. Direct adapter integration tests are appropriate when they isolate a persistence rule more clearly than an HTTP workflow; do not count them as workflow coverage.

## Other adapter tests

Test workbook parsers with representative workbooks and meaningful parsed or rejected outcomes.

## Layout and review

Mirror `server/src/` under `server/tests/unit/` and `server/tests/integration/` where the corresponding code has tests.
Group HTTP workflows by capability under `integration/api/routes/`, direct adapter tests under `integration/infrastructure/`, and migration tests under `integration/migrations/`.
Keep fixture definitions and data in the owning suite's `fixtures/` directory.
Register fixtures through explicit imports in a test module or the nearest applicable `conftest.py`.
Use fixtures for reusable collaborator construction and cleanup, and give each source or store that needs setup its own fixture.
Keep scenario-specific mock configuration, generators, and expected values local to the test.
Split tests when setup branches represent different behaviors.

Each test should protect a real regression, use an expectation independent of the implementation under test, and survive a refactor that preserves behavior. Avoid duplicating scenarios across layers unless each layer verifies a distinct guarantee. Keep schema tests only where they protect a documented API compatibility promise.

Run the suite from `server/` with `uv run pytest`.
[pytest.toml](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/pytest.toml) configures the test runner.
Use `uv run poe coverage` to run the [coverage task](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/pyproject.toml).

## Local SonarQube

Keep `SONAR_TOKEN` in the ignored `.env.sonar` file in the repository root.
From that directory, start SonarQube and its MCP service with `docker compose --env-file .env.sonar -f compose.development.yaml up -d --wait sonarqube-mcp`.
Compose passes the token to the MCP service as `SONARQUBE_TOKEN`, and the service connects to SonarQube over the Compose network.

In the same file, set `SONAR_SERVER_TOKEN` to the project analysis token for `han-server` and `SONAR_CLIENT_TOKEN` to the project analysis token for `han-client`.
Run `uv run poe sonar` from `server/` or `npm run sonar` from `client/` to load and use the matching token automatically.
The server and client scanners default to `http://localhost:9000`.
Export `SONAR_HOST_URL` to use a different instance.

## Client development checks

Put client tests in `client/tests/` and mirror the directory structure of `client/src/`.
From `client/`, run `npm run check` for formatting, linting, and type checking, then `npm exec -- vp test run` for tests.

On first setup, create a local project with the key `han-client` if it does not exist.
Review the results in the `han-client` project in SonarQube or through the SonarQube MCP server.
