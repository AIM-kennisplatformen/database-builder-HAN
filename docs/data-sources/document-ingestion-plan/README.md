# Document ingestion plan

## Purpose and delivery scope

This plan describes document processing for the existing group-drive metadata flow, which discovers eligible SharePoint drives, inventories file metadata, and publishes completed refreshes to PostgreSQL. Document ingestion extends that flow: refresh metadata for the selected drives, then download and process eligible files from each newly published snapshot.

The delivery supports files on discovered Microsoft Graph group drives only. It extracts searchable text from DOCX, TXT, MD, text-based PDF, and XLSX files, creates passages with source locations, embeds them, and publishes complete Qdrant generations. A scanned or image-only file receives an explicit `no_readable_text` outcome. OCR and vision are outside this delivery. Project annotations and TypeDB graph ingestion are separate capabilities; automatic extraction of project metadata is out of scope.

## Flow

1. Validate the group, drive, path, and extension selection before writing metadata.
2. Refresh metadata for selected drives, even when published metadata already exists.
3. Select eligible files from each drive's newly published metadata snapshot. A drive whose refresh fails has no document processing in this run; other successfully refreshed drives may continue.
4. Process files independently. A file failure or unsupported format does not stop other files.
5. Publish a file's new passage generation only after processing succeeds and the source content version is confirmed unchanged. Keep the prior complete generation available when a rebuild fails.
6. Report a run identifier, progress, per-drive refresh outcomes, and per-file processing outcomes so the caller can see successes, skips, and failures.

## Decisions at a glance

| Concern           | Delivery behavior                                                                                                                                                        |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Source scope      | Discovered group drives and files selected by drive, path, and extension. Separately shared files are excluded.                                                          |
| Metadata refresh  | Always refresh selected drives before selecting files for processing. Process only from each newly published snapshot.                                                   |
| Selectors         | Use include and exclude drive/path/extension selectors. Apply the agreed specificity and conflict rules described in [selection and API behavior](selection-and-api.md). |
| Supported formats | DOCX, TXT, MD, text-based PDF, and XLSX. Unsupported or unreadable files receive per-file outcomes.                                                                      |
| No readable text  | Report `no_readable_text`; OCR and image-only extraction are deferred.                                                                                                   |
| Processing        | Extract text and structure, form passages with best-available source locations, and embed passages.                                                                      |
| Publication       | Publish complete per-file Qdrant generations through an active-generation reference in PostgreSQL. A failed rebuild leaves the previous complete generation active.      |
| Change detection  | Reprocess when source content or relevant processing policy changes. Verify the source content version before publication.                                               |
| Access            | Ingestion records observations; it does not grant reader access. Search checks the requesting user's current Graph access at query time.                                 |

## Document map

- [Selection and API behavior](selection-and-api.md) defines selection, refresh ordering, outcomes, and run visibility.
- [Processing and storage](processing-and-storage.md) defines supported file processing, source locations, and atomic publication.
- [Delivery plan](delivery-plan.md) sequences the work and lists acceptance scenarios.

## Existing decisions and open gate

PostgreSQL remains the source of truth for source metadata and processing outcomes. TypeDB records the ingested document title, drive/item identity, and active vector generation. Qdrant stores passage text and vectors with the same drive/item identity and generation. Write a complete new Qdrant generation before updating TypeDB; retain the previous generation when a rebuild fails.

## Local services and configuration

The root `compose.yaml` starts local TypeDB Community Edition and Qdrant services alongside PostgreSQL. Run `docker compose up -d typedb qdrant`, then set `TYPEDB__HOST=127.0.0.1`, `TYPEDB__PORT_RPC=1729`, `TYPEDB__DATABASE=han`, and the TypeDB username/password in the local environment (TypeDB CE's documented initial local credentials are `admin` / `password`; replace them for shared or deployed environments). Qdrant uses `QDRANT__HOST=127.0.0.1` and `QDRANT__PORT_HTTP=6333` by default; startup creates the configured collection if it does not exist. Set `OPENAI__API_KEY` before ingesting documents; Nebius embedding requests use `OPENAI__EMBEDDING_MODEL=Qwen/Qwen3-Embedding-8B` and `OPENAI__HOST=https://api.tokenfactory.nebius.com/v1/`. Docling's local chunk tokenizer uses `sentence-transformers/all-MiniLM-L6-v2` and downloads on first use. The API starts without an OpenAI key but fails embedding clearly at request time if the key is missing.

Search remains access-first under [ADR-007](../../software-guidebook/adr/ADR-007-access-first-document-search.md). A Microsoft Search hit identity check has not been validated in the HAN tenant: the current validator received HTTP 403 because the configured application lacks the required file-search permission. Validate whether the available delegated Graph access can support query-time checks. If broad enumeration is incomplete, use a smaller candidate set and check selected files directly before returning their passages. Record any remaining limitation. Do not use stored metadata as proof of current reader access.

## Deferred beyond this delivery

OCR and vision; automatic project metadata extraction; separately shared files and broader external sources; a scheduled worker; resumable durable runs and reconnect endpoints; shared concurrent rebuilds; extensive priority, usage, and cost controls; embedding-model corpus cutover; verified-deletion purge; and production deployment are outside this scope. Keep implementation choices and operational controls proportionate to a local demonstration. Use the repository's `InteractiveBrowserCredential` rule with an empty Graph scopes list for Graph calls.
