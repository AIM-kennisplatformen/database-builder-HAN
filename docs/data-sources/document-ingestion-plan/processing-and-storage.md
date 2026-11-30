# Processing and storage

## Per-file pipeline

Process only files from selected, successfully refreshed group drives. A processor selected by detected content type extracts text and useful structure from DOCX, TXT, MD, text-based PDF, and XLSX. Use the Graph extension as a hint, not as the only format check. Keep a per-file outcome so an unsupported, unreadable, or failed file does not stop other files in the run.

Preserve the best source location available for extracted text and each passage: page for PDF, worksheet for spreadsheets, or document-level location when finer detail is unavailable. A document-level location is acceptable when the processor cannot provide a more precise one. Files without usable text receive a chunking-stage failure; OCR and vision are deferred.

The delivery pipeline has three stages:

1. Extract text and structure from the source file.
2. Form coherent passages while preserving their source locations.
3. Embed passages using the configured embedding service.

Keep service endpoints and model choices in environment configuration, not in ingestion requests. Do not add content-derived project metadata suggestions in this scope. Project titles, descriptions, and topic tags are entered through the project annotation capability and linked to groups or files with the documented default, override, and exclusion behavior.

## File publication and outcomes

Files are processed independently. Publish a new result only after all required stages succeed and, when a known `cTag` is available, the source content version is confirmed unchanged.

For a file with usable passages:

1. Write the passage points to a new Qdrant generation.
2. After the generation is complete, activate it in TypeDB together with its source content version, processing policy, and chunk count.
3. Record that generation and the successful outcome in PostgreSQL. Retain prior generations for separate offline cleanup.

If any step fails before the switch, leave the previous successful generation active and clean up the incomplete generation where possible. Record the failed stage and a file-level `failed` outcome. A crash may leave inactive points for later cleanup, but cleanup must not remove the active generation.

If extraction yields no readable text, record a chunking-stage failure and do not create a new Qdrant generation. If a known source content tag changes or disappears before publication, discard unpublished work and record a `source_changed` file failure without overwriting shared processing state; a later refresh can select its current version. A changed source content version or relevant processor/embedding policy makes the existing result eligible for rebuilding. Metadata-only changes do not by themselves require re-embedding.

Use bounded retries for transient per-file failures. Numeric limits should be chosen during implementation from the local demonstration's observed file sizes, response times, and service behavior. This scope does not require a scheduled worker, resumable job queue, concurrency sharing, or broad cost-control system.

## PostgreSQL and Qdrant responsibilities

PostgreSQL stores `(drive_id, item_id)`, source observations, checkpoint scopes, processing selections, and durable outcomes. TypeDB identifies the live active Qdrant generation. PostgreSQL records the last successfully reconciled generation and can temporarily lag TypeDB after a publication succeeds but its outcome write fails. Qdrant stores passage text and vectors with source location, Graph drive/item identity, generation ID, and passage identity. Qdrant is not exposed directly to Studio or API callers.

The active-generation reference ensures search sees a complete generation. Keep the prior complete generation active when a rebuild fails; do not expose partial points. A new embedding model must not be mixed with incompatible vectors in one similarity search. Model cutover tooling and corpus migration are outside this delivery; use one configured embedding model for the demonstration corpus.

## Access and deleted observations

At query time, use the requesting user's current Graph access to constrain candidate files before returning passages. Group membership or stored metadata alone does not establish access to every file. If Graph enumeration proves incomplete, use a smaller candidate set and directly check selected files. Keep any remaining limitation explicit in the demonstration and its documentation.

A delegated deleted marker or missing item can mean the ingesting operator lost visibility, rather than that the shared file was deleted. Do not remove shared document data or vectors solely because one operator's observation is missing. A verified-deletion purge workflow is outside this delivery.

## Freshness and interruption boundaries

After acquiring a file claim, ingestion reads its current observation and processing state again. If those values changed, it reapplies the original selection. A file already completed by another run becomes a successful no-op unless an explicit selector still requests reprocessing. A changed observation or lost visibility records a file failure without changing shared processing state.

For a known content tag, ingestion asks Graph for the current `cTag` after embedding and immediately before Qdrant publication. Reusing a matching TypeDB generation performs that check before recording its outcome instead. A conflicting known TypeDB tag also causes an early check before conversion, preventing an older observation from replacing a newer publication. Unknown tags cannot establish immutable content: they receive normal processing, cannot use generation recovery, and have no tag-based freshness guarantee. A `cTag` check and activation are separate remote calls; a change between them remains possible.

| Interruption point                                           | Preserved state and recovery                                                                                                                                                  |
| ------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Discovery before checkpoint publication                      | Discard unpublished staging; retain the prior catalog and cursor.                                                                                                             |
| Download, conversion, or embedding before Qdrant publication | No new generation is active; retain the prior publication. Cancellation aborts the operation and releases its file claims.                                                    |
| Qdrant publication before TypeDB activation                  | Cancellation reaches an explicit checkpoint and discards the known unactivated generation. A process crash can leave orphan points.                                           |
| TypeDB activation response is ambiguous                      | Read back activation; retain a confirmed active generation. If readback fails, preserve potentially active points.                                                            |
| TypeDB activation succeeds, PostgreSQL outcome fails         | Keep the active generation. A later retry verifies source and policy and reconciles PostgreSQL without downloading or embedding again.                                        |
| During the PostgreSQL outcome transaction                    | The attempt and shared processing state commit together or roll back together. A published TypeDB generation remains active; retry reconciles an outcome that did not commit. |
| Process crash                                                | At next startup mark running operations and file claims interrupted and clear unfinished inventory staging; retain completed checkpoints and publications.                    |

Run one application instance with one worker. Startup recovery treats every running row as belonging to a previous process.

Offline orphan cleanup requires ingestion to be stopped. Group Qdrant points by `(drive_id, item_id, generation_id)` and read the raw TypeDB `source-file-active-generation` attribute for each identity, including legacy entities without content, policy, or chunk-count attributes. Preserve the referenced generation. Preserve every generation when the TypeDB read fails or its identity/activation is ambiguous. Delete only generations confirmed unreferenced, including replaced prior generations. Do not use `get_active_generation()` for this decision: it intentionally omits incomplete legacy publication metadata. Automatic orphan deletion and immediate prior-generation removal are outside the current workflow.

Claims prevent concurrent local processing of the same file. They cannot make PostgreSQL, Graph, Qdrant, and TypeDB one transaction. Cancellation has explicit cleanup boundaries; a process crash can occur between any two remote writes and requires reconciliation or the offline cleanup described above.
