# ADR-010 Document processing state in PostgreSQL

## Status

Accepted.
Supersedes [ADR-008](ADR-008-document-generation-activation.md) and the document activation and retry portions of [ADR-009](ADR-009-request-driven-ingestion.md).

## Decision

Store the canonical SharePoint document in TypeDB so it can be annotated independently of ingestion.
The document owns its encoded identity, drive ID, item ID, file name, and optional title.
In the annotation schema discussion, the maintainer specified that processing policy, chunk count, content version, and active generation belong in PostgreSQL.

## Consequences

Ingestion writes the complete Qdrant generation and the TypeDB document before activating the generation through the successful PostgreSQL file outcome.
Search and offline cleanup resolve the active generation from PostgreSQL. [Publication and storage](../sharepoint-documents/processing-and-storage.md)
