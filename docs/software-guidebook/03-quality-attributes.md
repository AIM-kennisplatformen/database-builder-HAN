# Quality Attributes

The discovery features define what staff can do in Studio. The quality attributes define what makes those features dependable in use, including whether results are usable, grounded in evidence, resilient to refresh failures, and visible to the right person. [Architecture quality goals #15](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/15) · [Functional Overview](02-functional-overview.md)

## Priority quality attributes

### Interoperability

Staff work in Studio, so discovery depends on Studio and the HAN service exchanging information that Studio can use to answer a question and present sources.

| Demo check                                                          | Expected outcome                                                        |
| ------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| Ask for known project context and a passage through Studio and MCP. | Studio presents authorized project context and a cited passage.         |
| Ask a known expert-discovery question through Studio and MCP.       | Studio presents contactable colleagues with source-backed explanations. |

The end-to-end Studio checks remain part of the planned integration. [SharePoint search #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21) · [MCP design #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17)

### Functional correctness

Staff use a match to decide whom to contact or which project to investigate. A misleading match can send them to the wrong person or make project involvement look like a verified skill.
Withholding unsupported or disputed claims protects the accuracy of results at the cost of fewer matches.

| Demo check                                        | Expected outcome                                                                                                                       |
| ------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| Compare expert matches with known source records. | Each match explains its connection and cites its source. A match supported only by project participation describes that participation. |
| Reprocess a file with an override or exclusion.   | The override or exclusion still takes precedence over the group default.                                                               |

[Original correctness scenarios](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/f0e8c9be034e1819ff4b2427d2d2226f716a995a/docs/software-guidebook/03-quality-attributes.md#functional-suitability--functional-correctness) · [Expert Discovery Journey](02-functional-overview.md#expert-discovery-journey) · [Annotation #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20)

### Fault tolerance

A failed refresh or rebuild can interrupt ingestion after staff already have useful results.
Keeping the last complete publication available protects those results, while recording the failure lets operators distinguish retained data from a successful refresh. The trade-off is that readers can see older information and need provenance and age to interpret it.

| API integration test coverage                                        | Expected outcome                                                        |
| -------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| A document rebuild fails or a source changes during ingest.          | The prior complete generation stays active and the failure is recorded. |
| An ingestion run is interrupted.                                     | The interrupted work has a durable outcome the operator can inspect.    |
| TypeDB activates a generation before PostgreSQL records the outcome. | A later eligible attempt reconciles the recorded outcome.               |

[Ingestion integration tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/documents/test_ingestion.py) · [Interrupted ingestion](12-operation-support.md#interrupted-ingestion)

### Confidentiality

An indexed file can contain material the current reader cannot access, and a trace can expose raw passages outside the search response.
The search design accepts the latency of a delegated Microsoft Graph lookup on each request so access changes are reflected in the next result.

| Demo check                                                                         | Expected outcome                                                                                            |
| ---------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| Compare two readers with different permissions and revoke access between requests. | Each response uses only the files verified for that reader on that request.                                 |
| Trigger a Microsoft Graph access-check failure.                                    | The request returns an error with no document data.                                                         |
| Request expert discovery without a trustworthy identity.                           | The request returns zero colleague results.                                                                 |
| Inspect an exported Studio trace with a known passage.                             | Raw tool output and repeated passage inputs are masked. Usage data and the model response remain available. |

Measure lookup coverage and latency in the HAN tenant. [Access-first decision](adr/ADR-007-access-first-document-search.md) · [SharePoint search #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21) · [Trace design](sharepoint-documents/search-design.md#studio-data-destinations)

### Authenticity

Access decisions depend on whose identity they use. A fabricated identity or a mismatch between the Studio user and the delegated Graph credential could apply someone else's permissions.

| Demo check                                                                                                     | Expected outcome                                               |
| -------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| Send an MCP request with a valid identity.                                                                     | The request binds to the expected user.                        |
| Send an MCP request with absent, altered, or unverifiable claims, or a mismatch with the delegated credential. | The request fails authentication and returns no document data. |

The identity handoff and validation remain part of the MCP integration. [Original security scenarios](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/f0e8c9be034e1819ff4b2427d2d2226f716a995a/docs/software-guidebook/03-quality-attributes.md#security--authenticity) · [Proposed local identity flow](sharepoint-documents/search-design.md#local-identity-and-token-handling) · [MCP design #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17)

## Modularity

Independent sources let discovery continue using available evidence when an optional source is disconnected. Retaining previously published facts preserves usable results, with the trade-off that those facts can age without a refresh.

| Outstanding design check                                 | Expected outcome                                                                              |
| -------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| Disconnect one optional source and refresh another.      | The connected source can still refresh and contribute results.                                |
| Compare stored facts before and after the disconnection. | Facts from the disconnected source remain available for a separate operator removal decision. |

[Original modularity scenario](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/f0e8c9be034e1819ff4b2427d2d2226f716a995a/docs/software-guidebook/03-quality-attributes.md#other-qualities)

## Validation limits

The original correctness and refresh scenarios call for each fact's insertion time to be traceable and preserved after a failed refresh or source disconnection.
This remains an unmet target. Current provenance identifies supporting source records, while per-fact insertion time remains unavailable in the graph provenance table and workbook support view. [Data and provenance lookup](09-data.md#where-to-look) · [Architecture quality goals #15](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/15)

The local demo uses repeatable scenarios. Production response-time, throughput, availability, recovery-time, and data-age targets still need representative usage and data. [Original quality goals](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/f0e8c9be034e1819ff4b2427d2d2226f716a995a/docs/software-guidebook/03-quality-attributes.md#trade-offs)
