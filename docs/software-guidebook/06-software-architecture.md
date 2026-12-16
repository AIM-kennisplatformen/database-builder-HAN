# Software Architecture

The backend ingests source data for discovery in Studio.
The ingestion API publishes employee and workbook facts to TypeDB and indexes SharePoint passages in Qdrant.
The planned Discovery server gives Studio a separate read path. [System context](01-context.md#systems-and-data) · [Application structure ADR](adr/ADR-002-application-structure.md)

## Container diagram

The diagram shows the annotation browser, the ingestion API, its data stores, and the external services it calls. [Application wiring](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py)

```plantuml
{{#include diagrams/system-containers.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/system-containers.puml}}
```

</details>

### Containers

| Container          | Kind                    | Technology        | Purpose                                                                                                    | Communicates with                                                                                             |
| ------------------ | ----------------------- | ----------------- | ---------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| Annotation browser | Web application         | React, TypeScript | Browses groups, edits annotations, and submits selected files for ingestion.                               | Ingestion API over HTTP and SSE using the generated OpenAPI request types.                                    |
| Ingestion API      | Application process     | Python, FastAPI   | Runs operator-requested syncs and imports, and serves the annotation editing API.                          | Operators over HTTP and SSE, Microsoft Graph and the embedding service over HTTPS, and all three data stores. |
| Ingestion store    | Database service        | PostgreSQL        | Retains source records, provenance, operation history, active document generations, and saved annotations. | Ingestion API via SQL.                                                                                        |
| Knowledge graph    | Database service        | TypeDB            | Holds published facts and document identities, and provides existing entities for annotation.              | Ingestion API via TypeQL.                                                                                     |
| Passage index      | Vector database service | Qdrant            | Holds passage text, locations, and vectors by file and generation.                                         | Ingestion API over the Qdrant HTTP API.                                                                       |

The [application entry point](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py) wires the running API to its stores and external clients. The [infrastructure chapter](10-infrastructure.md) covers the local runtime and setup.

## Component diagram for the Ingestion API

Routes identify the operator and start one of three ingestion workflows in the API process. The diagram shows which responsibilities each workflow uses to read source data, track ingestion, and publish facts or passages. [Code map](08-code.md) · [Pipeline design issue #16](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/16)

```plantuml
{{#include diagrams/ingestion-components.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/ingestion-components.puml}}
```

</details>

### Components

| Component                   | Kind                              | Responsibility                                                                                                                          | Key interfaces                                                                                                                                                                                                                                                                                                                             |
| --------------------------- | --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| HTTP interface              | Routes and request dependencies   | Resolve the operator with Microsoft Graph `GET /me`, translate requests into use-case inputs, and return progress or completed results. | [Ingestion API contracts](07-external-interfaces.md#ingestion-api), [operation lookup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/operations.py), and [operator identity](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/dependencies/api.py).        |
| Employee sync               | Use case                          | Stream profiles from the configured group, stage updates, then publish the completed sync.                                              | `EmployeeSource` and `EmployeeWriter`. [Sync use case](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/employee_sync.py)                                                                                                                                                                |
| Workbook import             | Use case and IB/RHA parsers       | Validate workbook rows, report skipped rows, and publish the usable rows as a snapshot.                                                 | `UbwfrisParser` and `UbwfrisWriter`. [Import use case](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/ubwfris_ingest.py)                                                                                                                                                               |
| Document ingestion          | Use cases                         | Refresh selected drive inventories, choose files from the refreshed snapshots, and track their processing as one durable operation.     | `DocumentSource` and `DocumentWriter`. [Ingestion use cases](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/src/domain/use_cases/document_ingestion)                                                                                                                                                        |
| MS Graph source access      | Outbound adapters                 | Supply employee profiles, drive inventory, and file content through delegated Microsoft Graph calls.                                    | [Employee source](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/source.py) · [Document source](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/documents/source.py)                                                          |
| Ingestion state             | Persistence adapters              | Record source rows, drive checkpoints, durable operation outcomes, and active generations in PostgreSQL.                                | [Operation lookup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/operation_run_store.py) · [Data and provenance map](09-data.md#where-to-look)                                                                                                                                          |
| Knowledge Graph Publication | Publication adapters              | Publish employee and workbook facts and record SharePoint documents in TypeDB.                                                          | [Employee profile publication](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/profile_publication.py) · [Workbook publication adapter](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/ubwfris/store/workbook_graph.py) |
| Passage publication         | Use case and publication adapters | Embed passages, write complete generations to Qdrant, record the document in TypeDB, and activate the generation in PostgreSQL.         | `DocumentVectorizer`, `DocumentVectorStore`, and `IngestedDocumentStore`. [Document processing and publication](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/document_ingestion/processing.py)                                                                                       |

### Publication and recovery

- **Employee sync.** A source failure before publication leaves the previous published facts available. PostgreSQL retains the operation outcome. [Employee workflow tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/employees/test_sync.py)
- **Workbook import.** Unparseable rows are reported. The import checks the stored employee directory first and uses Microsoft Graph when the directory has no match. Ambiguous or unmatched names retain their source evidence without asserting a resolved employee identity. The snapshot and row number identify the contributing workbook record. Tests cover recovering an import when TypeDB commits the publication before PostgreSQL completion. [Workbook mapping evidence](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/9#issuecomment-7380589549) · [Workbook workflow tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/ubwfris/snapshots/test_ingest.py)
- **SharePoint ingestion.** A drive refresh failure preserves its previous checkpoint and skips file processing for that drive in the current run. File failures are recorded individually. The processing path extracts and chunks content, embeds passages, and checks known source versions before publication. Ingestion writes the complete Qdrant generation and the TypeDB document, then activates the generation by recording the successful file outcome in PostgreSQL. [Publication and interruption paths](sharepoint-documents/processing-and-storage.md#freshness-and-interruption-boundaries) · [Ingestion workflow tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/documents/test_ingestion.py)

Microsoft Graph refreshes depend on the operator's current tenant visibility. Workbook imports depend on supplied demo exports and the quality of their rows and identity fields. [Microsoft Graph document scope](../data-sources/msgraph/documents.md) · [Workbook evidence and limitations](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/9#issuecomment-7380589549)

## Studio sign-in and planned read path

Studio starts sign-in through the HAN API, which opens a fresh Microsoft sign-in on the HAN workstation and issues a token for the verified user.
The credential used to obtain that identity is isolated from ingestion. [Studio authentication API](07-external-interfaces.md#studio-authentication-api)

Studio calls scoped MCP tools. The proposed identity binding verifies who is asking, and the SharePoint access check determines which files that person can currently use.
The access-first sequence applies before project links or passages derived from SharePoint are retrieved. The expert-discovery query and its authorization rules remain open. [MCP design issue #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17) · [SharePoint search design](sharepoint-documents/search-design.md#access-first-search)

### Responsibilities and interfaces

| Component               | Kind                      | Responsibility                                                                                                                                    | Key interfaces                                                                                                                                                                                                 |
| ----------------------- | ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Discovery tools         | MCP handlers              | Return project links with provenance, cited passages, or colleague matches with a sourced explanation.                                            | Studio MCP client. Tool names, request and response schemas, and transport remain open.                                                                                                                        |
| Reader identity binding | Authentication middleware | Resolve the HAN identity token and match the user ID to Microsoft Graph `GET /me` under the credential used for the read.                         | [Local identity flow](sharepoint-documents/search-design.md#local-identity-and-token-handling).                                                                                                                |
| SharePoint access check | Authorization use case    | Establish the current reader's verified set of `(drive_id, item_id)` pairs for each request.                                                      | Delegated Microsoft Graph lookup. The exact lookup and identity join require tenant validation. [ADR-007](adr/ADR-007-access-first-document-search.md)                                                         |
| TypeDB retrieval        | Read adapter              | Read project annotation links and sourced expertise facts through queries owned by the backend.                                                   | TypeQL queries to TypeDB. [Project annotations](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20) · [Expert discovery journey](02-functional-overview.md#expert-discovery-journey)       |
| Passage retrieval       | Use case and read adapter | Resolve the active generation for verified files and search its Qdrant passages. Return a SharePoint link and the best available source location. | PostgreSQL active-generation lookup and Qdrant queries filtered by verified file identity and generation. [Search acceptance criteria](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21) |

### Access, failures, and validation

- Return an explicit error and withhold document data if the reader's identity or access check fails. When Microsoft Graph verifies only a subset, return results for that subset and report the limited coverage. [ADR-007](adr/ADR-007-access-first-document-search.md)
- The delegated Microsoft Search probe returned HTTP 403. Validate a working lookup and its exact file IDs in the HAN tenant, then demonstrate the Studio flow with different users and access revoked between requests. Project context depends on the planned annotation interface. [Tenant probe](sharepoint-documents/search-design.md#deferred-decisions-and-validation-gates) · [Annotation #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20) · [Search #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21)
- For Studio tracing, the proposed policy masks raw tool output and repeated passage inputs while retaining tool and token usage and the model response. Verify that boundary with a test trace containing a known passage. [Studio data destinations](sharepoint-documents/search-design.md#studio-data-destinations)

## Key architectural decisions

| Choice                                                                                      | Recorded rationale                                                                                                                        | ADR                                                    |
| ------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| Keep the ingestion API and Discovery server in separate applications.                       | A second build enables independent deployments, with compatibility required across the shared graph. The API can start refreshes locally. | [ADR-002](adr/ADR-002-application-structure.md)        |
| Use Python for both backend applications.                                                   | The developer already knows Python, and its Microsoft Graph SDK supports the project’s interactive delegated sign-in.                     | [ADR-003](adr/ADR-003-programming-language.md)         |
| Run operator-requested ingestion in the API process and keep use cases independent of HTTP. | The operator receives progress or a final outcome, and persisted operation state supports inspection and recovery after interruption.     | [ADR-009](adr/ADR-009-request-driven-ingestion.md)     |
| Use PostgreSQL for retained sources and TypeDB for graph facts.                             | Retained sources support reprocessing and diagnosis. Keeping them separate from the graph requires coordinated publication and recovery.  | [ADR-004](adr/ADR-004-data-storage.md)                 |
| Store passage vectors and text in Qdrant.                                                   | The document-discovery capability needs similarity search with file-ID filtering.                                                         | [ADR-006](adr/ADR-006-document-vector-storage.md)      |
| Check a reader's file access before SharePoint retrieval.                                   | Use the reader's current access even though contacting Microsoft Graph on each request adds latency.                                      | [ADR-007](adr/ADR-007-access-first-document-search.md) |
| Activate complete document generations in PostgreSQL.                                       | Keep passage processing state separate from canonical graph data.                                                                         | [ADR-010](adr/ADR-010-document-processing-state.md)    |
