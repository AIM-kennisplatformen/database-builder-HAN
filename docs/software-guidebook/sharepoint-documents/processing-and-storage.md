# Processing and storage

## Per-file pipeline

Process only files from selected, successfully refreshed group drives. The processor dispatches on the file extension. TXT must be UTF-8. Docling handles DOCX, MD, text-based PDF, and XLSX. Keep a per-file outcome so an unsupported, unreadable, or failed file does not stop other files in the run.

Preserve the best source location available for extracted text and each passage: page for PDF, worksheet for spreadsheets, or document-level location when finer detail is unavailable. A document-level location is acceptable when the processor cannot provide a more precise one. Files without usable text receive a chunking-stage failure; OCR and vision are deferred.

The delivery pipeline has three stages:

1. Extract text and structure from the source file.
2. Form coherent passages while preserving their source locations.
3. Embed passages using the configured embedding service.

Service endpoints and models are configured in the environment. The planned project annotation interface is tracked in [issue #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20).

## File publication and outcomes

Files are processed independently. Publish a new result only after all required stages succeed and, when a known `cTag` is available, the source content version is confirmed unchanged.

For a file with usable passages:

1. Write the passage points to a new Qdrant generation.
2. Record the canonical document in TypeDB, using the current SharePoint file name and preserving any annotated title.
3. Record the successful file outcome and chunk count in PostgreSQL. That transaction makes the new generation active with its content version and processing policy.
   Prior generations remain in Qdrant for offline cleanup.

A failed rebuild leaves the previous complete generation active.
When the new generation is known to be inactive, ingestion discards its passage points where possible.
A failure during extraction, embedding, Qdrant publication, or the TypeDB document write is recorded against the file.
A PostgreSQL error whose commit cannot be confirmed aborts the request.

If extraction yields no readable text, record a chunking-stage failure and do not create a new Qdrant generation. If a known source content tag changes or disappears before publication, discard unpublished work and record a `source_changed` file failure without overwriting shared processing state. A later refresh can select its current version.

Selection compares the source `cTag` and processing-policy version with the stored processing state to determine whether a published result is outdated. The API route currently supplies the policy version `content-v2`. Changing an embedding model, vector dimension, or chunk limit in configuration leaves that policy version unchanged and alone does not make an unchanged file eligible for rebuilding. An exact-file include can explicitly request reprocessing, subject to the usual exclusions, file claim, and source-version checks. Metadata-only changes do not by themselves require re-embedding. [Selection rules](selection-and-api.md#select-drives-and-files) · [Policy version in the ingestion route](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/documents/ingestion.py)

File processing runs within the ingestion request. An unsupported extension or a file without usable text produces a `failed` event at the `chunking` stage.

## Storage responsibilities

PostgreSQL stores source observations, checkpoints, and file attempts.
Its `document_current_processing` view exposes the latest successful generation ID, content version, processing policy, and chunk count per SharePoint drive and item.
TypeDB stores the canonical document with its encoded identity, drive and item IDs, file name, and optional title.
Qdrant stores passage text and vectors with source location, drive and item IDs, generation ID, and passage identity.
The API controls access to the indexed passages.

The active-generation reference ensures search sees a complete generation. Keep the prior complete generation active when a rebuild fails; do not expose partial points. A new embedding model must not be mixed with incompatible vectors in one similarity search. Model cutover tooling and corpus migration are outside this delivery; use one configured embedding model for the demonstration corpus.

## Access and deleted observations

A drive checkpoint records the ingesting operator's observations. The [reader access design](search-design.md#access-first-search) requires checking the requesting user's current Microsoft Graph access before returning indexed passages.

A delegated deleted marker or missing item can mean the ingesting operator lost visibility, rather than that the shared file was deleted. Do not remove shared document data or vectors solely because one operator's observation is missing. A verified-deletion purge workflow is outside this delivery.

## Freshness and interruption boundaries

After acquiring a file claim, ingestion reads its current observation and processing state again. If those values changed, it reapplies the original selection. A file already completed by another run becomes a successful no-op unless an explicit selector still requests reprocessing. A changed observation or lost visibility records a file failure without changing shared processing state.

For a known content tag, ingestion asks Microsoft Graph for the current `cTag` after embedding and before Qdrant publication.
When the discovered tag differs from the known active tag in PostgreSQL, ingestion also checks it before downloading.
A changed or disappearing tag fails as `source_changed`.
Files with unknown tags are processed without a version check.
A source version can change between the check and the PostgreSQL commit.

| Interruption point                                           | Preserved state and recovery                                                                             |
| ------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------- |
| Discovery before checkpoint publication                      | Discard unpublished staging and retain the prior inventory and cursor.                                   |
| Download, conversion, or embedding before Qdrant publication | Retain the prior publication. Cancellation aborts the operation and releases its file claims.            |
| Qdrant publication or TypeDB document write                  | A failure or cancellation before PostgreSQL activation discards staged passage points where possible.    |
| During the PostgreSQL outcome transaction                    | The successful file outcome and activation commit together.                                              |
| PostgreSQL outcome response is ambiguous                     | Read back the successful file attempt. Keep the points if the commit succeeded or could not be verified. |
| Process crash                                                | Startup marks running operations and claims interrupted and removes unfinished inventory staging.        |

A TypeDB document write can survive an interrupted file attempt.
The graph document can be annotated independently of whether that attempt activates a passage generation.

Run one application instance with one worker. Startup recovery treats every running row as belonging to a previous process.

Offline orphan cleanup requires ingestion to be stopped.
Group Qdrant points by `(drive_id, item_id, generation_id)` and look up the active generation in the PostgreSQL `document_current_processing` view.
Keep the active generation and any points whose status cannot be verified.
Remove only confirmed unreferenced generations.
