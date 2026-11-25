# Delivery plan

Metadata inventory for group drives is already implemented. The remaining work adds file processing and connects it to refreshed metadata, project annotations, and query-time access checks. The work can be developed and reviewed in the following sequence.

## Validate access and file processing

- Test whether the available delegated Graph calls can produce a timely, sufficiently accurate set of accessible files on selected group drives.
- Simulate a second user and a denied file in API tests; directly check selected files when enumeration is incomplete.
- Measure first and subsequent metadata refresh durations.
- Try representative DOCX, TXT, MD, text-PDF, and XLSX files. Verify extracted text and available source locations.
- Confirm access to the configured embedding model and start Qdrant and TypeDB locally.

**Acceptance evidence:** the access approach and any limitation are recorded; one passage has been indexed with a source reference; each supported format has a representative sample or a documented blocker.

## Connect refreshed metadata to file processing

- Build the extraction route and persist per-file processing outcomes.
- Align metadata and ingestion path/extension selection rules, including conflict validation.
- Add change detection so a changed file can be reprocessed.
- Implement the project annotation API and interface: a group-level default project, per-file override, and file exclusion.

**Acceptance evidence:** after metadata refresh, a selected file is processed from the newly published snapshot; one file's failure does not stop another; a user can set the group default and override or exclude an individual file.

## Complete extraction and publication

- Complete the limited TypeDB model and repeatable processing of project/group/file links and provenance.
- Build the project-context MCP tool.
- Extend text extraction and indexing to all required formats, preserving the best available source location.
- Publish only complete Qdrant generations and keep the prior generation active after a failed rebuild.

**Acceptance evidence:** each required format has a successful example or a documented blocker that prompts a scope decision; changed content can be reprocessed without exposing partial results.

## Deliver the working chain

- Build the relevant-passage MCP tool and shared query-time access control for both tools.
- Connect the tools to the chat application.
- Run the end-to-end demonstration with the available account and API tests for simulated denied access.
- Capture Langfuse traces, document the limits of the live access check, and prepare the test report and Software Guidebook handover.

**Acceptance evidence:** a project answer and a passage with source reference are returned for accessible files; denied files and their passages do not appear.

## Acceptance requirements

- Each metadata refresh selects from chosen group drives and each selected file has a traceable outcome. Unsupported, unreadable, or failed files do not stop processing of other files.
- Changed content can be processed again. A failed rebuild leaves the previous complete passage generation available; partial new generations are never returned.
- Representative DOCX, TXT, MD, text-PDF, and XLSX examples exercise extraction and source-location behavior. Scanned or image-only files are explicitly reported as having no readable text.
- Group project annotations supply the default for files; a file override or exclusion takes precedence. Annotation changes require current group membership and file access and record the editor and time.
- Both MCP tools apply the same query-time access result. Tests with simulated users and denied files show that inaccessible files and passages are never returned. If live Graph enumeration is incomplete, use a smaller candidate set and direct checks, and record the limitation.
- The chat demonstration, Langfuse trace, setup instructions, and test results can be repeated by the project team.

## Outside this delivery

OCR and vision, automatic project metadata extraction, separately shared files, external-source integration, scheduled background processing, resumable runs, concurrent rebuild sharing, extensive priority/cost controls, embedding-model corpus cutover, verified-deletion purge, and production deployment are deferred. The existing UBW FRIS import remains available; a new UBW FRIS-to-TypeDB integration is not part of this delivery.
