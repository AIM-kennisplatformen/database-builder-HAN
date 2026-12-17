# External interfaces

Studio calls HAN for sign-in and expertise lookup. Both interfaces share the FastAPI listener. HAN calls Microsoft Graph and an OpenAI-compatible embedding service. [Runtime overview](06-software-architecture.md#runtime-overview)

## Interfaces HAN exposes

| Interface             | Caller         | Transport                                                   |
| --------------------- | -------------- | ----------------------------------------------------------- |
| Studio authentication | Studio backend | HTTP with a loopback browser callback for Microsoft sign-in |
| MCP                   | Studio backend | Stateless Streamable HTTP at `/mcp/`                        |

### Studio authentication API

Studio uses its service key to start Microsoft sign-in. The browser completes sign-in through the registered loopback callback. HAN verifies the Graph user and returns an encrypted identity token valid for one hour. Studio can resolve the token back to the verified user ID and supplies it on MCP calls. [Auth routes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/studio_auth.py) · [Local sign-in setup](10-infrastructure.md)

**Failures.** Invalid credentials or tokens return `401`, a sign-in already in progress returns `409`, and a failed Microsoft sign-in returns `503`. An expired token requires a fresh sign-in.

### Find expertise

Studio sends its service key and HAN identity token with each MCP request. The read-only `find_experts` tool returns ranked colleagues, available contact details, and the strongest evidence for each match. Each lookup uses current data and access, so Studio can repeat the request after a disconnect. Coordinate tool contract changes with Studio. [Tool definition](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/mcp/tools/expertise.py) · [MCP configuration](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/mcp/server.py)

The tool matches the full topic name without regard to capitalization.
It searches across stored capitalization variants and shows the stored name in each evidence path.

**Failures.** Invalid authentication returns HTTP `401` before dispatch. Reader identity mismatches and lookup failures return MCP tool errors. If Graph confirms access to only some annotation files, the lookup excludes evidence from the other files and reports partial coverage. [MCP authentication](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/dependencies/mcp.py) · [Expertise access checks](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/expertise/typedb.py)

## Interfaces HAN consumes

| Interface         | Caller      | Transport                                  |
| ----------------- | ----------- | ------------------------------------------ |
| Microsoft Graph   | HAN backend | HTTPS with delegated Microsoft credentials |
| Embedding service | HAN backend | OpenAI-compatible HTTPS API by default     |

### Microsoft Graph

HAN uses interactive delegated credentials for three kinds of work.

- **Identity and directory.** HAN resolves the signed-in user and syncs profiles from the configured employee group. Workbook import can look up names in Graph when they are absent from the stored directory. [Employee data and permissions](09-data.sources.msgraph-employees.md)
- **Teams and SharePoint.** HAN discovers accessible group libraries and channel folders, refreshes file inventories, and downloads selected files for ingestion. Browsing and annotation editing use live group and file access checks. [Document data and permissions](09-data.sources.msgraph-documents.md)
- **Expertise evidence.** HAN matches the token identity to a separate delegated reader credential. It checks each published annotation file by drive and item ID before using its evidence in the result. [Delegated permissions](09-data.sources.msgraph.md#delegated-permissions) · [Expertise access checks](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/expertise/typedb.py)

**Failures.** Employee sync retries transient profile failures. If the sync fails before publication, the previous facts remain available. A failed drive refresh retains the previous checkpoint and skips file processing for that drive in the current run. [Sync retries](12-operation-support.md#measure-employee-sync-performance) · [Ingestion recovery](12-operation-support.md#interrupted-ingestion)

### Embedding service

Document ingestion sends batches of extracted passage text to the configured endpoint, which defaults to Nebius. HAN expects one vector per passage with the dimensions configured for its Qdrant collection. [Embedding configuration](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/config.py) · [Passage storage](09-data.sharepoint-documents.md#storage-responsibilities)

**Failures.** HAN retries rate-limited requests and checks the returned vectors against the batch. If vectorization fails, HAN records a file-level failure and keeps the previous complete generation active when one exists. [Embedding adapter](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/documents/vectorizer.py) · [Publication and outcomes](09-data.sharepoint-documents.md#file-publication-and-outcomes)

### UBW FRIS workbook exports

Operators supply IB and RHA Excel exports containing project, employee, and hours data. [Workbook formats](09-data.sources.ubwfris.md)

**Failures.** The importer reports malformed rows as skipped and rejects workbooks with no valid rows. [Import workflow](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/ubwfris_ingest.py)
