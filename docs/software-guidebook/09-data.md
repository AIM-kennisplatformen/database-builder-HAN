# Data

[Data Sources](../data-sources/index.md) describes the external data used by the current ingestion code.

## Where to look

| To find…                                    | Start with…                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| ------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| TypeDB entities, relations, and constraints | [TypeDB domain views](09-data.typedb.md), ordered [TypeQL migrations](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/migrations/typedb/versions), and [schema traceability](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/10#issuecomment-7380960739).                                                                                                                                           |
| The source of a graph fact                  | Use the graph type and its `provenance_id` to find PostgreSQL `fact_type` and `fact_id` source references in the [graph provenance table](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/013_graph_provenance.py) or [workbook fact support view](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/014_workbook_resolution.py). |
| The source of a workbook value or link      | Use the snapshot and worksheet row number. The [workbook mapping and sample findings](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/9#issuecomment-7380589549) identify how names, project codes, and hours figures are interpreted.                                                                                                                                                                                            |
| The active passages for a file              | Find the active generation in PostgreSQL by Microsoft Graph drive and item IDs. Use those IDs and the generation to read the corresponding Qdrant points. [Publication and storage](sharepoint-documents/processing-and-storage.md#storage-responsibilities)                                                                                                                                                                                          |
| The outcome of an import or sync            | Use the operation ID and look up its persisted status under the same operator identity. [Operation and Support](12-operation-support.md)                                                                                                                                                                                                                                                                                                              |

## Saved annotations

PostgreSQL stores team defaults by Microsoft Graph group ID and folder and file annotations by drive and item ID.
If the same item appears under two teams, both teams refer to the same saved annotation.
Names and paths can change without losing the annotation, and a file can be annotated before ingestion.
Each save records the latest editor and edit time. [PostgreSQL migration](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/019_annotations.py)

The saved payload validates editable fields, relation roles, and references to entities defined in the same annotation.
References to existing graph entities are resolved when a saved file annotation is published.
The annotation API reads and replaces these saved records. [Annotation editing API](07-external-interfaces.md#annotation-editing-api) · [Annotation payload](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/models/annotations.py) · [Storage adapter](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/annotations/store.py)

## Annotation publication

The editor publishes a specific saved revision. File annotations use the open SharePoint file as the document identity. Standalone annotations use a stable draft ID and can publish graph facts without creating a document.
Both types can reference existing graph entities by their graph IDs.
Publication applies the graph changes in a single TypeDB transaction.
PostgreSQL records the publisher and revision, the facts each file annotation supports, and a pending publication that can be replayed after an interruption.
Republishing can remove a graph fact created by annotation when the draft stops contributing it and no file or standalone annotation supports it.
Facts that were already present when first referenced remain in the graph. [Publication adapter](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/annotations/publisher.py)

## Interpreting source evidence

Use stable source identifiers to support joins. A workbook name is evidence to resolve against the employee directory, and an unresolved or ambiguous reference can still support facts about the source row or project. Attributing participation to a specific colleague requires a resolved identity. [Workbook validation notes](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/9#issuecomment-7380589549) · [Workbook publication](06-software-architecture.md#publication-and-recovery)

The supplied workbook review found five unparseable rows in one workbook. All person references were matchable to current or former HAN employees in the supplied workbooks. Use these observations to understand the supplied data; the integration tests separately cover ambiguous and unmatched names. [Workbook validation notes](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/9#issuecomment-7380589549) · [Workbook tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/ubwfris/snapshots/test_ingest.py)

A Microsoft Graph inventory observation belongs to the ingestion operator who made it. A missing file may indicate changed visibility. Access to a retained passage depends on the planned live check for the Studio reader. [Access and deleted observations](sharepoint-documents/processing-and-storage.md#access-and-deleted-observations) · [Reader access design](sharepoint-documents/search-design.md#access-first-search)

Workbook snapshots can contain overlapping business facts. Selecting a reporting period and a snapshot requires an agreed business rule before summing figures across exports.
IB reports hours for a supplied period and includes a source-provided remaining-hours figure. RHA supplies the date the hours were registered, so a view grouped by when the work occurred needs evidence of the work date. Combining those measures for a weekly view or a capacity answer requires validated period and business rules. [Workbook semantics](../data-sources/ubwfris.md#how-han-uses-the-data) · [Workbook validation notes](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/9#issuecomment-7380589549)

Employee identity and work contact details are personal organizational data. Visibility of the evidence behind an expertise match also depends on the source. Keep confidential workbooks and production personal data out of repository examples. Reader access rules for personal and team hour information remain open. [Earlier data sensitivity notes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/f0e8c9be034e1819ff4b2427d2d2226f716a995a/docs/software-guidebook/09-data.md#data-sensitivity) · [MCP design #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17)
