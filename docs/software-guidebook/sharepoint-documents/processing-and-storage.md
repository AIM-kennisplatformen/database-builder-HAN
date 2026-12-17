# SharePoint document data

A SharePoint file can have one canonical document in TypeDB, several observations in PostgreSQL, and more than one passage generation in Qdrant. The drive ID and item ID identify the same file across those stores. [Source fields](../../data-sources/msgraph/documents.md#file-metadata)

## Storage responsibilities

| Record                              | Store      | Identity and contents                                                                                                                                                                                                                                                                                                                          |
| ----------------------------------- | ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Drive checkpoint and observations   | PostgreSQL | A published discovery run belongs to an operator and drive. It records file visibility, path, source URL, content version, hashes when available, and other metadata. [Discovery records and views](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/016_document_source_records.py) |
| Canonical document                  | TypeDB     | The encoded document identity joins to its SharePoint drive and item IDs. It carries a file name and an optional title. Editors can annotate it before it has passages. [TypeDB annotations](../09-data.typedb.md#annotations)                                                                                                                 |
| File attempts and active generation | PostgreSQL | `document_current_processing` separates the latest attempt and deferred state from the active generation, including the active content version, policy version, and passage count. [Processing view](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/018_document_chunk_count.py)   |
| Passage points                      | Qdrant     | Each point has a vector and text. Its payload includes drive, item, generation, and passage index, plus a page or worksheet when available. [Qdrant payload](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/documents/vector_store/qdrant.py)                                                |

## File publication and outcomes

A generation represents the complete set of indexed passages from one successful file attempt. Text comes from supported DOCX, Markdown, UTF-8 text, text-based PDF, or XLSX files. A passage without a finer-grained location refers to the document as a whole. [Supported source content](../../data-sources/msgraph/documents.md#content-and-use)

The new Qdrant points and TypeDB document are written first. The successful PostgreSQL outcome then makes the generation active. A failed rebuild leaves the previous complete generation active. A graph document can exist even when a file attempt has no active passage generation. [Document processing state](../adr/ADR-010-document-processing-state.md)

## Access and deleted observations

A missing or deleted observation can reflect a change in the operator's access. It does not establish that the shared file was deleted.
The canonical document and indexed passages have a separate lifecycle from an operator's inventory. Expertise lookup uses live checks when considering published file annotations. [Expertise access](../07-external-interfaces.md#find-expertise)

## Freshness and interruption boundaries

The active generation records its observed content version and processing policy. Metadata changes can update an observation without replacing the passages. Changing the embedding model or chunk settings alone leaves the current processing policy version unchanged. The active generation can therefore predate the current configuration. [Selection rules](selection-and-api.md#select-drives-and-files)

A failed inventory refresh leaves the previous checkpoint intact. Older passage generations can remain in Qdrant after a rebuild. During offline cleanup, confirm the active generation in PostgreSQL before removing points and keep any generation whose status cannot be verified. [Operation and recovery guidance](../12-operation-support.md#interrupted-ingestion)
