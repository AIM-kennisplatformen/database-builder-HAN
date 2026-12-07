# Operation and Support

## Find an operation

Employee sync and document ingestion emit the operation ID in their SSE stream. Workbook uploads return it in the completed JSON response or ingestion-error response. Save that ID and query the operation endpoint using the identity that started it when investigating a failure or a closed connection.
An unknown operation and an operation owned by another identity both return HTTP 404. [Operation lookup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/operations.py) · [Document operation example](sharepoint-documents/selection-and-api.md#follow-an-operation)

## Interrupted ingestion

- **Employee sync.** Consult the durable outcome before starting another sync. Cancellation before publication discards unpublished staging and records the interruption. Publication is shielded from cancellation. Startup and later publication attempts replay pending publications, then startup marks other running syncs interrupted. [Sync cancellation](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/employee_sync.py) · [Publication recovery](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/typedb.py)
- **Workbook import.** Failure cleanup and startup reconcile a saved publication marker when TypeDB confirms that publication committed. Startup clears remaining interrupted snapshots. Inspect the outcome and, once the unsuccessful snapshot has been cleared, upload the workbook again. Uploading identical bytes for a completed snapshot returns HTTP 409. [Workbook recovery](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/ubwfris/store/typedb.py) · [Workbook recovery test](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/ubwfris/snapshots/test_ingest.py)
- **SharePoint discovery or processing.** Identify the failed drive or file stage, then start another ingestion request with the intended selectors. A failed drive refresh retains the previous checkpoint and skips file processing for that drive in the current run. A failed rebuild leaves an earlier complete generation available. Startup records interrupted operations. A later request refreshes discovery and reapplies selection against the PostgreSQL processing state. [Selection and API behavior](sharepoint-documents/selection-and-api.md) · [Interruption and cleanup](sharepoint-documents/processing-and-storage.md#freshness-and-interruption-boundaries)
- **SharePoint passage appears missing.** Check the operation outcome, active PostgreSQL generation, and matching Qdrant points. For the planned Studio path, reader access is a separate check. An indexed passage can be outside the reader's verified access. [Data lookup](09-data.md#where-to-look) · [Reader access design](sharepoint-documents/search-design.md#access-first-search)

The employee and workbook delete endpoints clear shared data when enabled. Check the README for their scope and guards before using them to reset a local environment. [Delete endpoint behavior](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/README.md#delete-endpoints)

### Repeat an employee sync

The Microsoft Graph ID identifies the account across syncs, even when profile details change.
Employee publication compares staged profiles with the published graph and applies changes in batches within one TypeDB transaction.
An identical sync keeps the existing person and account identities and reports those profiles as unchanged.
After the graph commits, PostgreSQL records source ownership and the final counts.
If publication stops between those two steps, recovery replays the staged profiles against the same graph identities and retains the original publication counts. [Profile publication](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/profile_publication.py) · [Publication recovery](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/typedb.py)

## TypeDB schema replacement

The renamed graph schema replaces the earlier revisions `006`–`013` and requires an empty graph database.
Recreate the graph database and migration ledger, then re-ingest source data with the corresponding PostgreSQL publication state reset.
Retained completed workbook snapshots can otherwise prevent an identical workbook from being uploaded again.
[Schema history and source evidence](09-data.typedb.md#schema-replacement) · [Delete endpoint behavior](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/README.md#delete-endpoints)
