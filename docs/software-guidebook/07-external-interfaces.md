# External Interfaces

The initial local demonstration plans to consume the Microsoft Graph API and a UBW FRIS data dump, and to provide an MCP interface to Studio.
These interfaces have not been implemented in this repository.

## APIs Provided

### HAN MCP server

- **Type**: Model Context Protocol (MCP) server for graph context requested by Studio.
- **Base URL**: Not selected; a local URL is possible when Studio and the MCP server run on the same machine.
- **Versioning**: Not defined.
- **Authentication**: Studio must convey the authenticated user's identity. The identity format, trust mechanism, and authorization rules remain open under [issue #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17).
- **Rate limits**: Not defined.
- **Documentation**: The planned user interaction is in the [Functional Overview](02-functional-overview.md); the MCP contract and tool definitions remain open under [issue #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17).

The MCP server will supply source-backed colleague and project context for Studio's discovery requests.
Its request and response contracts, transport, failure responses, and service guarantees have not been specified.

## APIs Consumed

| Service             | Purpose                                     | Auth method                                                            | Rate limits | Failure handling |
| ------------------- | ------------------------------------------- | ---------------------------------------------------------------------- | ----------- | ---------------- |
| Microsoft Graph API | Colleague identity and contact information. | Delegated OAuth for current access; pipeline credential handling open. | Throttling. | Policies open.   |

### Microsoft Graph API

- **Purpose**: The planned pipeline needs colleague identity and work contact data for discovery results. The [Microsoft Graph employee source reference](../data-sources/msgraph/employees/index.md) lists the fields used for employee sync and workbook name matching.
- **Fallback behavior**: Not defined for unavailable Graph data. Pipeline and graph refresh behavior remain under [issue #16](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/16).
- **Timeout policy**: Not defined.
- **Retry policy**: Not defined. A future extractor must handle HTTP `429` and honor `Retry-After`.
- **Circuit breaker**: Not defined.

The current delegated scopes are listed with the [employee profile calls](../data-sources/msgraph/employees/index.md#delegated-scopes) and the [Teams and SharePoint file calls](../data-sources/msgraph/documents/index.md#graph-endpoints-and-delegated-scopes).

## Events/Messages

### Published Events

No published event interface has been defined for this project.

### Consumed Events

No consumed event interface has been defined for this project.

## File Interfaces

| Interface          | Format          | Location        | Frequency       | Direction |
| ------------------ | --------------- | --------------- | --------------- | --------- |
| UBW FRIS demo dump | Not established | Not established | Not established | Import    |

UBW FRIS has an API, but this project has no access to it and plans to use a data dump instead.
Real UBW FRIS data is unavailable; the dump supports demo project-data mapping only.
Its usable fields, file contract, and import failure handling remain unresolved under [issue #9](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/9).
