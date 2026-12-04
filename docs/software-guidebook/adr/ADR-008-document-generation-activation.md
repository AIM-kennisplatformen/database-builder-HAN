# ADR-008 Document generation activation in TypeDB

## Status

Implemented. Supersedes the generation activation and cleanup parts of [ADR-006](ADR-006-document-vector-storage.md).

## Decision

Publish the complete passage generation to Qdrant before setting the active generation in TypeDB. Record the successful outcome and generation in PostgreSQL after TypeDB activation. Preserve prior generations for separate offline cleanup.

## Reasoning

## Consequences

If recording the outcome fails after activation, TypeDB still identifies the generation a reader should use. A later ingestion run can reconcile PostgreSQL after checking the source version and processing policy. Cleanup must consult TypeDB before removing an unreferenced generation. [Publication and interruption paths](../sharepoint-documents/processing-and-storage.md#freshness-and-interruption-boundaries)

## Evidence

- [Commit introducing document publication to Qdrant and TypeDB](https://github.com/AIM-kennisplatformen/database-builder-HAN/commit/c8ef4527353d43ba0d94ad42f5510b97198a1a0e)
- [Publication sequence](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/document_ingestion/processing.py)
- [Ingestion integration tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/documents/test_ingestion.py)
