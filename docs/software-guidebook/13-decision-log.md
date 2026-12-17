# Decision Log

These records capture architectural choices and their status. The [Architecture chapter](06-software-architecture.md) describes what currently runs.

| Record                                                   | Decision and implementation status                                                                                                                                 |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [ADR-001](adr/ADR-001-runtime-and-deployment-target.md)  | Initial container deployment decision. [Deployment](11-deployment.md) describes the current local Compose setup.                                                   |
| [ADR-002](adr/ADR-002-application-structure.md)          | Accepted application split. ADR-009 clarifies the implemented ingestion API and the MCP application still in progress.                                             |
| [ADR-003](adr/ADR-003-programming-language.md)           | Accepted Python as the language for both backend applications.                                                                                                     |
| [ADR-004](adr/ADR-004-data-storage.md)                   | Accepted TypeDB for graph facts and PostgreSQL for retained sources and ingestion state.                                                                           |
| [ADR-005](adr/ADR-005-processing-model.md)               | Original processing decision. ADR-009 supersedes its scheduled-worker part and records the implemented cancellation and recovery boundaries.                       |
| [ADR-006](adr/ADR-006-document-vector-storage.md)        | Accepted Qdrant for vectors and PostgreSQL for document inventory. ADR-010 records the current activation and cleanup boundaries.                                  |
| [ADR-007](adr/ADR-007-access-first-document-search.md)   | Accepted live delegated access checks before local search. Tenant lookup and Studio integration still require validation.                                          |
| [ADR-008](adr/ADR-008-document-generation-activation.md) | Originally activated complete Qdrant generations in TypeDB. Superseded by ADR-010.                                                                                 |
| [ADR-009](adr/ADR-009-request-driven-ingestion.md)       | Accepted operator-requested ingestion in the API process, with persisted outcomes and publication recovery. Scheduled refreshes are outside the delivery scope.    |
| [ADR-010](adr/ADR-010-document-processing-state.md)      | Keeps canonical documents in TypeDB and activates passage generations in PostgreSQL. Supersedes the document activation and recovery parts of ADR-008 and ADR-009. |

For a choice observed in the implementation, cite the source and leave reasoning empty until someone involved in the decision can supply it. Preserve an earlier ADR and point to the record that supersedes it.
