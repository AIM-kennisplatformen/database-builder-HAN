# Data

HAN retains source records, publishes facts to a knowledge graph, and indexes passages from selected SharePoint files. Each store has a different role in tracing a fact back to its source. [Data sources](../data-sources/index.md)

## Storage and ownership

| Data                                      | Where it lives  | What it represents                                                                                                                                                                           |
| ----------------------------------------- | --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Source records and provenance             | PostgreSQL      | Employee profiles, workbook snapshots and rows, SharePoint observations, and references that trace published facts to their sources.                                                         |
| Published knowledge graph                 | TypeDB          | People, projects, document identities, and relationships used by editors and expertise lookup. [TypeDB model](09-data.typedb.md)                                                             |
| Saved annotations and processing outcomes | PostgreSQL      | Editor payloads and revisions, defaults, provenance, ingestion outcomes, and the active passage generation for each file.                                                                    |
| Passage text and vectors                  | Qdrant          | Extracted text, vector, and source location per file and generation. PostgreSQL identifies the active generation. [SharePoint document data](sharepoint-documents/processing-and-storage.md) |
| Unsaved drafts                            | Browser storage | Edits to file and standalone annotations in the current browser profile. [Using the annotation interface](02-functional-overview.md#using-the-annotation-interface)                          |

## Core data model

Use source identifiers to follow a record across stores. Microsoft Graph account IDs identify directory accounts, and TypeDB person IDs identify people. Workbook references retain their snapshot and worksheet row number. A matched identity can support a link to a person, while ambiguous or unmatched names remain in the source record. [Person identities](09-data.typedb.md#person-identities) · [Workbook mappings](../data-sources/ubwfris.md#how-han-uses-the-data)

A SharePoint file is identified by its drive and item IDs across source observations, annotations, and passage generations. A rename or move inside the same drive retains its identity and saved annotation. [SharePoint document data](sharepoint-documents/processing-and-storage.md#storage-responsibilities)

## Where to look

| To find                                    | Start here                                                                                                                                                                                                                                                                                                                                                                                |
| ------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A source behind an imported graph fact     | Match the graph type and `provenance_id` against the [graph provenance table](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/013_graph_provenance.py) or [workbook fact support view](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/014_workbook_resolution.py). |
| The annotation supporting a published fact | The [annotation fact sources view](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/021_annotation_workspace.py) maps a publication fact ID to a SharePoint file or standalone annotation.                                                                                                                                      |
| The active passages for a file             | Use its drive and item IDs to find the active generation in PostgreSQL, then use all three IDs to find the Qdrant points. [Storage responsibilities](sharepoint-documents/processing-and-storage.md#storage-responsibilities)                                                                                                                                                             |
| An import or sync outcome                  | Look up the operation ID under the identity that started it. [Operation lookup](12-operation-support.md#find-an-operation)                                                                                                                                                                                                                                                                |

## Data flow and lifecycle

A successful refresh publishes employee and workbook facts to TypeDB while PostgreSQL retains the source evidence and the outcome. A failed refresh can leave the prior publication in place. For SharePoint, the active generation changes only after the new passage points and graph document have been written. [Publication and recovery](06-software-architecture.md#publication-and-recovery)

### Saved annotations

Team defaults are keyed by group ID. Folder templates and document defaults use drive and folder IDs. Document suggestions follow the current SharePoint ancestor chain. Copying a default puts a snapshot into the draft, which can later be saved as part of the annotation. [Reuse defaults](02-functional-overview.md#reuse-defaults)

### Annotation publication

PostgreSQL records the pending change before the TypeDB transaction and records the committed payload, revision, editor, and fact support after it. A later save can recover an interrupted publication.
Editing or deleting a saved annotation can withdraw facts it created. Facts with other support and the canonical SharePoint document identity remain. [Publication adapter](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/annotations/publication/publisher.py)

### Project annotations

PostgreSQL stores a default project per group and a decision per file within a group. A file override or exclusion wins over the team default, and reprocessing preserves the decision and revision. [Project links](02-functional-overview.md#link-a-file-to-a-project)

## Interpreting source evidence

Workbook exports can overlap. Select a reporting period and snapshot before summing figures. IB reports hours for a supplied period and includes remaining hours from the workbook. RHA reports the date hours were registered, which may differ from the date worked. [Workbook fields](../data-sources/ubwfris.md#how-han-uses-the-data)

## Access and external data destinations

A SharePoint observation records what the ingesting operator could see. Expertise lookup checks the reader's current file access before using evidence from an annotation. Document ingestion sends extracted passage text to the configured embedding service. [External interfaces](07-external-interfaces.md) · [SharePoint observations](sharepoint-documents/processing-and-storage.md#access-and-deleted-observations)
