# ADR-009 Request-driven ingestion and publication recovery

## Status

Accepted. Supersedes the scheduled-worker part of [ADR-005](ADR-005-processing-model.md) and its open cancellation and recovery descriptions. Clarifies the current implementation status described in [ADR-002](ADR-002-application-structure.md), preserving its application split.

## Date

2026-12-04

## Context

ADR-002 and ADR-005 were written while ingestion and worker execution were still in design. The ingestion API now runs employee sync, UBW FRIS workbook import, and selected SharePoint document ingestion. Source mappings and publication boundaries are implemented. The separate MCP application and project annotation interface remain in progress. [Software Architecture](../06-software-architecture.md) · [Pipeline design issue #16](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/16) · [MCP design issue #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17) · [Annotation issue #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20)

The confirmed delivery scope uses ingestion started explicitly by an operator. Scheduled refreshes are outside that scope.

## Decision

Run operator-requested ingestion in the API process. Employee sync and document ingestion stream events through SSE. Workbook uploads return a completed JSON response. Domain use cases and ports remain independent of HTTP and SSE. [Employee sync route](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/employees/sync.py) · [Document ingestion route](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/documents/ingestion.py) · [Workbook upload route](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/ubwfris/snapshots/ingest.py)

Use the implemented publication and recovery boundaries. PostgreSQL retains source records, operation outcomes, and refresh state. TypeDB holds published graph facts and the active document generation. Operators inspect the persisted outcome before starting another request after a failure. [Operation lookup and recovery](../12-operation-support.md)

- Employee sync records cancellation before publication as an interrupted request and discards unpublished staging. Publication is shielded from cancellation. Startup and later publication attempts replay pending publications. Startup then marks other running syncs interrupted. [Sync cancellation](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/employee_sync.py) · [Publication recovery](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/typedb.py)
- Workbook failure cleanup and startup recovery check the stored publication marker against TypeDB. A committed publication is reconciled in PostgreSQL, and startup clears remaining interrupted snapshots. [Workbook recovery](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/ubwfris/store/typedb.py)
- Document ingestion retains completed drive checkpoints and active generations. A later request refreshes and selects files again. It can reconcile a TypeDB generation without downloading or embedding when the known content tag and processing policy match and PostgreSQL has not recorded that generation. [Document recovery boundaries](../sharepoint-documents/processing-and-storage.md#freshness-and-interruption-boundaries)

Run one API instance with one worker, as startup recovery treats running operations as interrupted work from the previous process. [Startup wiring](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py) · [Infrastructure](../10-infrastructure.md)

## Consequences

- Operators start ingestion and inspect its persisted outcome after a request.
- Request timeouts and disconnects can interrupt ingestion before publication.
- PostgreSQL and TypeDB have separate publication and recovery boundaries.
- Acceptable data age remains open in the [Quality Attributes](../03-quality-attributes.md). The planned annotation interface must preserve editorial intent across document reprocessing, as tracked in [issue #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20).

## Related Decisions

- [ADR-002 Application structure](ADR-002-application-structure.md)
- [ADR-004 Data storage](ADR-004-data-storage.md)
- [ADR-005 Ingestion processing model](ADR-005-processing-model.md)
- [ADR-008 Document generation activation in TypeDB](ADR-008-document-generation-activation.md)
