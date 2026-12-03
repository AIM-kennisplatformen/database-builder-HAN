# Document ingestion

Document ingestion refreshes metadata for selected Teams and SharePoint drives, then processes files from the snapshots published by that run. It extracts passages and source locations from DOCX, TXT, MD, text-based PDF, and XLSX files and publishes embeddings to Qdrant.

1. List the signed-in operator's available group drives with `GET /api/v1/documents/groups/drives`.
2. Run `POST /api/v1/documents/groups/{group_id}/ingestion` with drive, path, and extension selectors.
3. Save the operation ID from the stream. Use `GET /api/v1/operations/{operation_id}` to read the persisted status and summary.

[Selection and API behavior](selection-and-api.md) describes the request, metadata checkpoints, and progress events. [Processing and storage](processing-and-storage.md) describes extraction, publication, and recovery.

The feature requirements and demonstration acceptance criteria are tracked in [issue #19](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/19).

## Local services

The root Compose configuration defines TypeDB and Qdrant alongside PostgreSQL. Run `docker compose up -d typedb qdrant` to start the document stores. Run one application instance with one worker so startup recovery can identify interrupted runs.

Set the TypeDB connection and credentials for the local service. The default local RPC port is `1729` and the default Qdrant HTTP port is `6333`. Set `OPENAI__API_KEY` for the configured embedding service. The repository defaults use `Qwen/Qwen3-Embedding-8B` through the Nebius endpoint. Docling uses a separate local tokenizer for chunking.

## Reader access

The inventory describes what the ingesting operator could see. Returning indexed passages to a reader requires a fresh check of that reader's access. The [SharePoint document search design](search-design.md) records the proposed flow and the outstanding HAN tenant validation. Project annotations and access-checked search are tracked in [issue #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20) and [issue #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21).
