# Processing and storage

## Per-file pipeline

Process only files from selected, successfully refreshed group drives. A processor selected by detected content type extracts text and useful structure from DOCX, TXT, MD, text-based PDF, and XLSX. Use the Graph extension as a hint, not as the only format check. Keep a per-file outcome so an unsupported, unreadable, or failed file does not stop other files in the run.

Preserve the best source location available for extracted text and each passage: page for PDF, worksheet for spreadsheets, or document-level location when finer detail is unavailable. A document-level location is acceptable when the processor cannot provide a more precise one. Scanned or image-only files receive `no_readable_text`; OCR and vision are deferred.

The delivery pipeline has three stages:

1. Extract text and structure from the source file.
2. Form coherent passages while preserving their source locations.
3. Embed passages using the configured embedding service.

Keep service endpoints and model choices in environment configuration, not in ingestion requests. Do not add content-derived project metadata suggestions in this scope. Project titles, descriptions, and topic tags are entered through the project annotation capability and linked to groups or files with the documented default, override, and exclusion behavior.

## File publication and outcomes

Files are processed independently. Publish a new result only after all required stages succeed and the source content version is confirmed unchanged.

For a file with usable passages:

1. Write the passage points to a new Qdrant generation.
2. After the generation is complete, update PostgreSQL's active-generation reference and record the source content version and processing version.
3. Clean up the previous generation after the switch.

If any step fails before the switch, leave the previous successful generation active and clean up the incomplete generation where possible. Record the failed stage and a file-level `failed` outcome. A crash may leave inactive points for later cleanup, but cleanup must not remove the active generation.

If extraction yields no readable text, record `no_readable_text` and do not create a new Qdrant generation. If the source changes during processing, discard unpublished work and record `outdated` so a later refresh can select the file again. A changed source content version or relevant processor/embedding policy makes the existing result eligible for rebuilding. Metadata-only changes do not by themselves require re-embedding.

Use bounded retries for transient per-file failures. Numeric limits should be chosen during implementation from the local demonstration's observed file sizes, response times, and service behavior. This scope does not require a scheduled worker, resumable job queue, concurrency sharing, or broad cost-control system.

## PostgreSQL and Qdrant responsibilities

PostgreSQL remains authoritative for `(drive_id, item_id)`, source metadata, observed content version, processing outcome, processing version, and the active Qdrant generation. Qdrant stores passage text and vectors with source location, Graph drive/item identity, PostgreSQL metadata ID, generation ID, and passage identity. Qdrant is not exposed directly to Studio or API callers.

The active-generation reference ensures search sees a complete generation. Keep the prior complete generation active when a rebuild fails; do not expose partial points. A new embedding model must not be mixed with incompatible vectors in one similarity search. Model cutover tooling and corpus migration are outside this delivery; use one configured embedding model for the demonstration corpus.

## Access and deleted observations

At query time, use the requesting user's current Graph access to constrain candidate files before returning passages. Group membership or stored metadata alone does not establish access to every file. If Graph enumeration proves incomplete, use a smaller candidate set and directly check selected files. Keep any remaining limitation explicit in the demonstration and its documentation.

A delegated deleted marker or missing item can mean the ingesting operator lost visibility, rather than that the shared file was deleted. Do not remove shared document data or vectors solely because one operator's observation is missing. A verified-deletion purge workflow is outside this delivery.
