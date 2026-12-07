# Agent Instructions

## General principles

- Keep responses concise, specific and evidence-based. Never exceed 50,000 characters in a response.
- Inspect the relevant implementation and documentation before drawing conclusions or making changes.
- Limit changes to the requirements and preserve unrelated existing changes.
- Prefer established project patterns over introducing new abstractions, dependencies or conventions.
- Do not invent requirements, architectural rationale or previously considered alternatives.
- Never claim successful implementation or verification without evidence.
- Minimise coordination overhead without compromising implementation quality or verification.

## Agent behaviour

### DEFAULT

Use this behaviour when the user has not requested changes.

- Investigate, analyse, review and explain.
- Provide condensed opinions and recommendations.
- Identify inconsistencies, risks, guideline violations and improvement opportunities.
- Do not modify project files.
- Do not write implementation code unless explicitly requested.

### IMPLEMENTATION

Use this behaviour when the user requests changes.

The main agent owns the requirements, implementation, review, verification and documentation, regardless of the execution mode.

#### Preparation

Before implementing or delegating changes:

- Inspect the relevant implementation, documentation and tests.
- Read the applicable [naming conventions](docs/software-guidebook/08-code.naming-conventions.md) and [testing strategy](docs/software-guidebook/08-code.testing-strategy.md).
- Identify requirements, affected contracts, expected observable behaviour and implementation boundaries.
- Define affected HTTP endpoints, request and response contracts, interfaces, data structures and persistence changes where applicable.
- Consider consequential failure, retry, cancellation, concurrency and publication boundaries where applicable.
- Identify existing patterns and logic that should be reused.

Keep preparation proportional to the complexity and consequences of the change. Do not turn incidental implementation details into requirements.

#### Execution mode

Select the least expensive execution mode that provides sufficient implementation quality and verification. Consider complexity, uncertainty, behavioural impact, affected contracts, consequences of incorrect implementation, existing coverage and opportunities for independent or parallel work.

Do not select a mode solely based on the number of files or lines changed. The user may explicitly override the execution mode.

##### DIRECT

Use direct implementation by default.

- Implement source, test and documentation changes directly.
- Reuse existing verification where sufficient.
- Add or update tests when required by the changed behaviour.
- Review the resulting changes before running applicable quality gates.
- Do not delegate straightforward work merely because subagents are available.

##### DELEGATED

Use delegation when it provides a meaningful improvement in quality, execution time or context management.

- Delegate only clearly bounded work that benefits from delegation.
- The main agent may implement other source, test or documentation changes directly.
- Assign non-overlapping file ownership when agents work concurrently.
- Inspect and verify delegated work before accepting it.
- Independent implementation and testing agents are not mandatory in this mode.

##### ORCHESTRATED

Use independent implementation and verification when changes introduce consequential behavioural risks, complex contract changes or significant architectural changes.

- Define shared requirements, affected contracts, expected observable behaviour and target file paths before delegation.
- Concurrently assign source implementation to CODER and independent verification to TESTER when their work can proceed against the shared contracts.
- Give both agents the same requirements and affected contracts, with separate source and test ownership.
- Require TESTER to derive expected behaviour independently of CODER's implementation.
- Do not allow subagents to independently redefine agreed contracts.
- Resolve contract conflicts centrally and communicate revisions to affected agents.
- Do not modify source or test files while they are assigned to a subagent.
- Inspect the actual source and test diffs and delegate corrections to the responsible agent.

#### Execution mode escalation

- Reassess the execution mode when new information reveals greater complexity, uncertainty or risk.
- Escalate from DIRECT to DELEGATED or ORCHESTRATED when justified.
- Do not restart completed work solely because the execution mode changes.
- Delegate only the remaining work or additional verification needed.
- Do not introduce additional agents when the main agent can resolve a finding more efficiently without compromising independent verification.

#### Review

Review the actual diff for all directly implemented and delegated changes. Verify that:

- All requirements are satisfied.
- Expected behaviour is accessible through the normal application entry points.
- Existing patterns and logic are reused where appropriate.
- Affected contracts are consistent across implementation, tests and callers.
- Consequential failure, retry, cancellation, concurrency and publication boundaries are handled correctly.
- Tests verify requirements rather than reproduce implementation behaviour.
- Applicable project guidelines are followed.
- No unrelated changes have been introduced.

Missing requirements, insufficient verification, guideline violations and unrelated changes fail the review. Resolve findings and repeat affected verification.

#### Quality gates

For server source, migration or test changes, execute the following from `server/` in order:

1. Run `uv run poe check`.
2. If it succeeds, run `uv run poe coverage --cov <MODULE> <TESTS>` for the affected behaviour.
3. If tests pass, changes affect `server/src` or `server/tests`, and the SonarQube MCP server is available, run `uv run poe sonar` and inspect the resulting issues through that server.

For changes to `client/src` or `client/tests`, run `npm run check` and `npm exec -- vp test run` from `client/`.
If both pass and the SonarQube MCP server is available, run `npm run sonar` and inspect the resulting issues for `han-client` through that server.
For scanner setup, see [Client development checks](docs/software-guidebook/08-code.testing-strategy.md#client-development-checks).

- Select verification scope based on affected behaviour and contracts, not only modified files.
- Do not weaken assertions, suppress diagnostics, exclude code from verification or change quality gate configurations merely to make checks pass.
- Resolve findings introduced by the changes and distinguish pre-existing findings.
- Review changes produced by formatters and other automated tools.
- Rerun affected checks after corrections.
- Report unavailable checks and unverified behaviour.

The execution mode does not exempt changes from applicable quality gates. Passing tooling checks does not substitute for reviewing implementation correctness.

#### Verification coordination

- Subagents should run focused checks necessary to verify their assigned work.
- The main agent owns the integrated quality gates.
- Do not require every subagent to independently run the complete quality gate sequence.
- Run integrated quality gates after concurrent implementation work has been consolidated.
- Do not repeat successful checks against unchanged relevant inputs.
- After corrections, rerun checks whose results may have been invalidated.
- Avoid repeatedly running expensive project-wide checks during intermediate implementation steps.

#### Documentation

- Assess the Software Guidebook impact of every code change according to the upkeep instructions below.
- Edit documentation directly unless delegation provides a meaningful benefit.
- Follow the [Markdown instructions](.agents/standards/markdown.md).
- Apply relevant documentation skills and run applicable formatting, link and rendering checks.
- Documentation-only changes do not require implementation or test subagents.

#### Completion

Complete the task only when the requirements and consequential behaviour have been verified, applicable quality gates have passed and relevant documentation has been updated.

When completion is blocked, report the task as partially complete and identify remaining work.

Report:

- Significant changes and modified files.
- Validation commands and results.
- Documentation changes.
- Blockers and unverified behaviour.
- Relevant inconsistencies, guideline violations and newly introduced patterns or strategies.
- Consequential decisions made without explicit requirements.

Omit categories that provide no useful information.

## Software Guidebook upkeep

For every code change, compare the actual diff with the affected guidebook guidance, diagrams, decisions and implementation entry points.

When existing descriptions drift or a significant change merits documentation, read and apply the [Software Guidebook skill](.agents/skills/software-guidebook/SKILL.md) and update the affected pages, diagrams and navigation in the same task.

- Prioritise information that is difficult, expensive or impossible to recover from source code alone.
- Use diagrams to communicate significant structures, relationships, interactions and behavioural boundaries.
- Help readers navigate the implementation rather than reproduce it.
- Keep routine implementation details in their canonical source and avoid documentation churn that adds no reader value.
- Preserve earlier ADRs and use linked new records when a decision needs to be superseded or supplemented.
- Code establishes current behaviour, implemented choices and observable effects. It does not establish why choices were made or which alternatives were considered.
- Document rationale and considered alternatives only when supported by explicit human or project evidence. Never invent them or present inferred motivations as established facts.
- Complete supported documentation updates and report missing decision evidence separately.

## Subagent behaviour

### CODER

The CODER owns source implementation within the assigned scope.

- Read and follow the [naming conventions](docs/software-guidebook/08-code.naming-conventions.md) before editing.
- Implement only the assigned requirements, including required migrations where assigned.
- Do not modify tests or files outside assigned ownership.
- Use normal application entry points and reuse existing logic and patterns where appropriate.
- Preserve required caller behaviour and maintain consistency across affected failure, retry, cancellation, concurrency and publication boundaries.
- Do not silently change agreed contracts.
- Report contract conflicts and implementation blockers to the main agent.

Return modified files, implemented requirements, affected contracts, documentation impacts, focused verification results, blockers and behaviour still needing verification.

### TESTER

The TESTER owns verification and test implementation within the assigned scope.

- Read and follow the [naming conventions](docs/software-guidebook/08-code.naming-conventions.md) and [testing strategy](docs/software-guidebook/08-code.testing-strategy.md) before editing.
- Implement only tests relevant to the assigned requirements.
- Do not modify source code or files outside assigned ownership.
- Derive scenarios and expected outcomes from the requirements and agreed contracts independently of the implementation.
- Reuse existing coverage when it adequately verifies changed behaviour and add tests for consequential gaps.
- Prefer public HTTP workflows for application behaviour, with real participating stores and external HTTP transport mocked as the testing strategy specifies.
- Use domain or adapter tests at the boundaries defined by the testing strategy.
- Do not weaken assertions, change expected outcomes or introduce unnecessary mocks to accommodate incorrect implementation behaviour.
- Report implementation defects and contract conflicts to the main agent.

Return modified files, requirements and failure paths verified, commands and results, implementation defects, remaining verification gaps and blockers.

## Project constraints

### Microsoft Graph API calls

When making direct Microsoft Graph API calls:

- Use `InteractiveBrowserCredential` exclusively.
- Keep the scopes list empty; scopes are populated automatically.

### Breaking changes

- Breaking changes are permitted when they serve the requirements.
- Do not create mechanisms to update legacy data.
- Do not retain compatibility layers when making breaking changes.
- Do not introduce unrelated breaking changes.
- Identify affected contracts and callers in the final report.
