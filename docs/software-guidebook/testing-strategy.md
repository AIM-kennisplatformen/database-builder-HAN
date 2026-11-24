# Testing strategy

Tests should detect broken workflows and domain rules through meaningful assertions about observable outcomes.
Test count and coverage percentage are diagnostics, not targets.
Avoid tests that merely restate manually declared model fields or private implementation details.

This strategy applies to [`server/`](../../server/).
Document processing remains under development: test stable rules as they emerge, complete its domain tests when the contract settles, and add API tests when an HTTP endpoint exists.

## API tests

Exercise every existing [endpoint](../../server/src/api/routes/) and its associated workflows through HTTP requests to the FastAPI app, with outbound connections replaced by fakes.
Cover representative success, validation, ownership, failure, and feature-gate behavior where relevant.
For SSE endpoints, inspect the streamed events and resulting state.
For operations that can be interrupted, disconnect or cancel an active request and verify the final operation state, cleanup of staged work, and preservation of previously published data where applicable.
Calling a route function or closing its generator alone does not count as an API test.

## Domain tests

Unit test every defined domain decision, invariant, and consequential state transition for metadata ingestion, employee sync, and UBWFRIS import.
For use cases, mock [domain ports](../../server/src/domain/ports/) with `create_autospec(..., instance=True, spec_set=True)` and configure the outcomes or failures needed for each scenario.
Use a local async generator for a streaming source, and `aclosing` when consuming a use case's async generator so it is closed reliably.
Assert emitted events, raised domain errors, and the consequential port calls and arguments.
Assert `mock_calls` in order when the sequence is part of the workflow, such as staging before publication or discarding after a failure; avoid pinning down call order that has no behavioral significance.
Cover generator closure and cancellation of an active operation separately. Check cleanup after the generator has closed or the cancelled task has finished; for cancellation, verify that awaited cleanup completes.
Use an in-memory fake when the state it models is itself the behavior being tested, rather than building one for routine use-case orchestration.
Test a model directly only when it enforces a domain rule.

## Outbound adapter tests

For external HTTP APIs, replay request and response pairs captured from real calls through the production adapter and request-building SDK, using an offline transport.
Assert the mapped domain result or error as well as the outbound request.
Match method, path, query, relevant headers, and body; compare structured values by meaning, and ignore authorization and volatile transport headers.
Unexpected calls, mismatched requests, and network fallback must fail the test.
Test transport failures separately as injected faults because they have no API response to record.

Capture recordings with an authorized account, then remove tokens, cookies, personal data, tenant details, and other secrets or identifying values before committing them.
Store Graph recordings under `server/tests/fixtures/graph/`.
Replace identifiers consistently across requests, responses, and pagination links, and verify the sanitized recording still replays offline.
Capturing recordings is an explicit maintenance task, never part of the normal test run.
Production [Graph access](../../server/src/main.py) uses `InteractiveBrowserCredential` with an empty scopes list; tests do not authenticate.

Test database adapters with fake connections for now.
A real database suite needs database provisioning and isolation; a shared database constrains parallel execution, while isolated databases make setup and runs substantially slower and more expensive.
Keep database adapter assertions focused on consequential data and transaction behavior.
Test workbook parsers with representative workbooks and meaningful parsed or rejected outcomes.

## Layout and review

Mirror `server/src/` under `server/tests/`. Put reusable fakes and fixtures in separate support locations; keep scenario-specific mocks and generators local to their tests.
Each test should protect a real regression, use an expectation independent of the implementation under test, and survive a refactor that preserves behavior.
Avoid duplicate scenarios across layers unless each layer protects a different failure.
Keep targeted schema tests only where they protect a documented API compatibility promise.
Rewrite worthwhile existing scenarios to this standard; before removing an old test, map its behavior to a replacement or explicitly decide it is outside the contract.

Run the suite from `server/` with `uv run pytest`; the [test configuration](../../server/pyproject.toml) also provides a coverage task.
