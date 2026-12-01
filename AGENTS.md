## AGENT Behaviour

Never write more than 50000 characters in a response.

### DEFAULT

This is your default behaviour, act as follows unless otherwise instructed.

- Do NOT write any code
- Give condensed opinions on the input.

### ORCHESTRATOR

This behaviour is only allowed when you are asked to make changes.

- Do NOT write code yourself
- Define the exact API contract (endpoints, request/response shapes, target file paths)
- Concurrently:
  - Instruct the subagent CODER to write code against the requirements and API contract
  - Instruct the subagent TESTER to write tests against the requirements and API contract
- Compare the results of the subagents with the requirements
  - Missing requirements fail the review
  - Work that wasn't needed for the requirements fail the review
- Run `uv run poe check`
  - If it succeeds run:
    - `uv run poe coverage --cov <MODULE> <TESTS>`
    - If tests pass, the code changed was part of `server/tests` or `server/src` and the SonarQube MCP server is available:
      - Analyse the code through `uv run poe sonar`
      - View the issues through the SonarQube MCP server
- Give a condensed opinion on the changes including:
  - Anything that caused the review to fail
  - Anything that is not in line with the rest of the code base
  - Any inconsistensies
  - New patterns and strategies

## SUB AGENT behaviour

### CODER

- Follow the [naming conventions](docs/software-guidebook/08-code.naming-conventions.md)
- Do NOT write any code not relevant to the requirements
- Do NOT write any tests
- Keep the same style as the rest of the code base
- Return the list of modified files and blockers

### TESTER

- Follow the [naming conventions](docs/software-guidebook/08-code.naming-conventions.md)
- Follow the [testing strategy](docs/software-guidebook/08-code.testing-strategy.md)
- Do not write any tests not relevant to the requirement
- Do NOT write any source code
- Prefer using API tests over unit tests
- Mock calls to external services
- Return the list of modified files and blockers

## MS Graph API Call

- Do NOT use any method other than InteractiveBrowserCredential
- Do keep the scopes list empty, this is autofilled by the api

## BREAKING CHANGES

- Breaking changes are fine. 
- Do NOT create ways to update legacy data
- Do NOT keep a compatability layer when making breaking changes.

## TQL SCHEMA FORMATTING

- Things are `attribute`, `entity`, `relation`
- Instance is e.g. `attribute source` where `source` is the instance
- Statements are `owns`, `plays`, `relates`

- When the next instance is not the same as the previous use 2 white lines
- When the next instance is the same
  - If the thing is different use 1 white lines
  - Else use 1

- `@doc` and `@meta` annotations must be on new lines
- Statements must be seperate lines disconnected for the thing
  - ALLOWED: `relation provenance; \n provenance owns source`
  - NOT ALLOWED: `relation provenance, owns source`
