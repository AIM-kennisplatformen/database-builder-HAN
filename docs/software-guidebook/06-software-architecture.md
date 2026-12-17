# Software architecture

The HAN backend imports source data, publishes annotations, and provides expertise lookup to Studio.
The HTTP API and the mounted MCP service run in the same FastAPI application and share its application lifecycle. [System context](01-context.md#systems-and-data) · [Application wiring](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py)

## Runtime overview

```plantuml
{{#include diagrams/system-containers.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/system-containers.puml}}
```

</details>

The React annotation browser uses the HTTP API to browse files, save annotations, and follow ingestion progress.
Studio uses the HTTP API for sign-in and the mounted MCP service for authenticated access to expertise data. HAN checks the reader's current file access before using SharePoint annotations as evidence. [External interfaces](07-external-interfaces.md) · [Infrastructure](10-infrastructure.md)

PostgreSQL retains source records, saved annotations, provenance, and operation history.
TypeDB holds the published knowledge graph.
Qdrant stores extracted passages and their vectors by file and generation. [Data and provenance](09-data.md)

## Ingestion components

The ingestion workflows run when an operator requests a sync or import.
HTTP handlers start the use cases, which coordinate source readers and publication adapters.
Progress and final outcomes are available to the operator. [Code map](08-code.md)

### Employee sync

```plantuml
{{#include diagrams/employee-sync-components.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/employee-sync-components.puml}}
```

</details>

### UBW FRIS workbook import

```plantuml
{{#include diagrams/workbook-import-components.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/workbook-import-components.puml}}
```

</details>

### SharePoint document ingestion

```plantuml
{{#include diagrams/document-ingestion-components.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/document-ingestion-components.puml}}
```

</details>

### Publication and recovery

- **Employee sync.** HAN stages profile changes before publishing them to TypeDB. A source failure before publication leaves the previous facts available, and PostgreSQL retains the operation outcome. [Employee sync recovery](12-operation-support.md#interrupted-ingestion)
- **Workbook import.** An ambiguous or unmatched employee name retains its source evidence without creating a resolved employee link. The snapshot and worksheet row identify the source. Recovery reconciles an import if TypeDB committed before PostgreSQL recorded completion. [Workbook data](09-data.sources.ubwfris.md#how-han-uses-the-data) · [Workbook recovery](12-operation-support.md#interrupted-ingestion)
- **SharePoint ingestion.** A failed drive refresh retains the previous checkpoint and skips file processing for that drive in the current run. HAN writes the complete Qdrant generation and the TypeDB document before activating the generation in PostgreSQL. A failed rebuild leaves the previous complete generation active. [Processing and storage](09-data.sharepoint-documents.md#freshness-and-interruption-boundaries)

## Annotation interface components

The team workspace browses SharePoint files and opens the file and defaults editors.
The standalone workspace edits named annotations independently of the team browser.
Both keep unsaved drafts in browser storage and use the same HTTP client for saved data. [Using the annotation interface](02-functional-overview.md#using-the-annotation-interface) · [Client code](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/client/src)

```plantuml
{{#include diagrams/annotation-interface-components.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/annotation-interface-components.puml}}
```

</details>

## MCP service components

FastMCP runs inside the HAN backend.
Requests pass through authentication before dispatch, and expertise lookup uses the verified reader identity to scope its evidence.
The search discovers candidate paths from the requested topic in TypeDB, checks their publication backing in PostgreSQL, and ranks the paths supported by sources the reader can use. [External interfaces](07-external-interfaces.md) · [Expertise search](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/src/infrastructure/expertise)

```plantuml
{{#include diagrams/mcp-service-components.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/mcp-service-components.puml}}
```

</details>

See the [Decision log](13-decision-log.md) for the architectural decisions and their history.
