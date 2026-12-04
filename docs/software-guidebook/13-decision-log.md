# Decision Log

These records capture architectural choices and their status. The [Architecture chapter](06-software-architecture.md) describes what currently runs.

| Record                                                   | Decision and implementation status                                                                                                                                          |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [ADR-001](adr/ADR-001-runtime-and-deployment-target.md)  | Accepted runtime target. Container deployment to the existing Linux AMD64 VM.                                                                                               |
| [ADR-002](adr/ADR-002-application-structure.md)          | Accepted application split. The ingestion API is implemented. The separate MCP application is planned.                                                                      |
| [ADR-003](adr/ADR-003-programming-language.md)           | Accepted Python as the language for both backend applications.                                                                                                              |
| [ADR-004](adr/ADR-004-data-storage.md)                   | Accepted TypeDB for graph facts and PostgreSQL for retained sources and ingestion state.                                                                                    |
| [ADR-005](adr/ADR-005-processing-model.md)               | Accepted request-driven employee sync and a future scheduled worker. The API runs ingestion today.                                                                          |
| [ADR-006](adr/ADR-006-document-vector-storage.md)        | Accepted Qdrant for vectors and PostgreSQL for document inventory. ADR-008 supersedes the part about which store activates a generation and when old points are cleaned up. |
| [ADR-007](adr/ADR-007-access-first-document-search.md)   | Accepted live delegated access checks before local search. Tenant lookup and Studio integration still require validation.                                                   |
| [ADR-008](adr/ADR-008-document-generation-activation.md) | Implemented activation of complete Qdrant generations in TypeDB. Reasoning is open.                                                                                         |

For a choice observed in the implementation, cite the source and leave reasoning empty until someone involved in the decision can supply it. Preserve an earlier ADR and point to the record that supersedes it.
