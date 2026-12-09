# Operation and Support

## Find an operation

Employee sync and document ingestion emit the operation ID in their SSE stream. Workbook uploads return it in the completed JSON response or ingestion-error response. Save that ID and query the operation endpoint using the identity that started it when investigating a failure or a closed connection.
An unknown operation and an operation owned by another identity both return HTTP 404. [Operation lookup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/operations.py) · [Document operation example](sharepoint-documents/selection-and-api.md#follow-an-operation)

## Interrupted ingestion

- **Employee sync.** Consult the durable outcome before starting another sync. Cancellation before publication discards unpublished staging and records the interruption. Publication is shielded from cancellation. Startup and later publication attempts replay pending publications, then startup marks other running syncs interrupted. [Sync cancellation](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/employee_sync.py) · [Publication recovery](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/typedb.py)
- **Workbook import.** Failure cleanup and startup reconcile a saved publication marker when TypeDB confirms that publication committed. Startup clears remaining interrupted snapshots. Inspect the outcome and, once the unsuccessful snapshot has been cleared, upload the workbook again. Uploading identical bytes for a completed snapshot returns HTTP 409. [Workbook recovery](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/ubwfris/store/typedb.py) · [Workbook recovery test](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/ubwfris/snapshots/test_ingest.py)
- **SharePoint discovery or processing.** Identify the failed drive or file stage, then start another ingestion request with the intended selectors. A failed drive refresh retains the previous checkpoint and skips file processing for that drive in the current run. A failed rebuild leaves an earlier complete generation available. Startup records interrupted operations. A later request refreshes discovery and reapplies selection against the PostgreSQL processing state. [Selection and API behavior](sharepoint-documents/selection-and-api.md) · [Interruption and cleanup](sharepoint-documents/processing-and-storage.md#freshness-and-interruption-boundaries)
- **SharePoint passage appears missing.** Check the operation outcome, active PostgreSQL generation, and matching Qdrant points. For the planned Studio path, reader access is a separate check. An indexed passage can be outside the reader's verified access. [Data lookup](09-data.md#where-to-look) · [Reader access design](sharepoint-documents/search-design.md#access-first-search)

If an annotation save is interrupted, reopen its browser draft and retry Save.
The next save recovers any pending TypeDB write and PostgreSQL receipt. An identical retry can return the committed result without publishing again. [Annotation publication](09-data.md#annotation-publication)

The employee and workbook delete endpoints clear shared data when enabled. Check the README for their scope and guards before using them to reset a local environment. [Delete endpoint behavior](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/README.md#delete-endpoints)

### Repeat an employee sync

The Microsoft Graph ID identifies the account across syncs, even when profile details change.
Employee publication compares staged profiles with the published graph and applies changes in batches within one TypeDB transaction.
An identical sync keeps the existing person and account identities and reports those profiles as unchanged.
After the graph commits, PostgreSQL records source ownership and the final counts.
If publication stops between those two steps, recovery replays the staged profiles against the same graph identities and retains the original publication counts. [Profile publication](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/profile_publication.py) · [Publication recovery](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/typedb.py)

### Measure employee sync performance

Employee sync sends one Microsoft Graph JSON batch at a time and stages profiles in group membership order.
By default the API spaces employee profile batch starts at least one second apart across sync runs in the same process, or up to 10 lookups per second with full batches.
Set these variables before starting the API to tune the sync.

| Environment variable                                    | Default | Effect                                                                                                                                            |
| ------------------------------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GRAPH__EMPLOYEE_GROUP__PROFILE_BATCH_SIZE`             | `10`    | Maximum profile lookups per batch, from 1 to 20.                                                                                                  |
| `GRAPH__EMPLOYEE_GROUP__PROFILE_RETRIES`                | `3`     | Additional attempts for individual throttled or temporarily unavailable lookups. The sync honors `Retry-After`. Set `0` to disable these retries. |
| `GRAPH__EMPLOYEE_GROUP__PROFILE_BATCH_INTERVAL_SECONDS` | `1.0`   | Minimum time between profile batch starts.                                                                                                        |

If the HTTP peer closes a connection during a batch, the sync can replay that batch once because it contains only reads. [Graph batching](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/msgraph_batch.py)

Enable INFO logging for `domain.use_cases.employee_sync` to see timing summaries for completed runs by operation ID.
Source wait measures time spent waiting for the next profile, including pagination and any retries on that path.
Staging time includes the per-profile TypeDB read, and publication time covers the final write and bookkeeping. [Sync timing](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/domain/use_cases/employee_sync.py) · [Staging](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/typedb.py)

### Diagnose a slow employee sync

When `POST /api/v1/employees/sync` goes 10 seconds without sending an event, it sends a `waiting` event with the current `phase` and number of employees staged so far.
Progress resets the timer. During a longer pause, `waiting` repeats every 10 seconds until work resumes or the stream ends.

| Phase               | What the sync is doing                                                                                                                                                                  |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `starting`          | Creating the operation record.                                                                                                                                                          |
| `listing_members`   | Waiting for the next Microsoft Graph membership page.                                                                                                                                   |
| `fetching_profiles` | Waiting to send a profile batch or receive its Microsoft Graph response.                                                                                                                |
| `retrying_profiles` | Retrying affected lookups. `retry_in_seconds` counts down to the next attempt, `retry_delay_seconds` gives the original backoff, and `http_statuses` or `reason` describes the failure. |
| `staging`           | Writing the current profiles to PostgreSQL and comparing them with published TypeDB data.                                                                                               |
| `publishing`        | Publishing the staged employees and finalizing the operation.                                                                                                                           |
| `profile_failed`    | Reporting an HTTP failure from the batch envelope or a profile lookup. The next `error` event carries the terminal outcome.                                                             |

If the run fails, `context.phase` in the `error` event identifies the last reported phase. [Employee sync stream](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/employees/sync.py)

## TypeDB schema replacement

The renamed graph schema replaces the earlier revisions `006`–`013` and requires an empty graph database.
Recreate the graph database and migration ledger, then re-ingest source data with the corresponding PostgreSQL publication state reset.
Retained completed workbook snapshots can otherwise prevent an identical workbook from being uploaded again.
[Schema history and source evidence](09-data.typedb.md#schema-replacement) · [Delete endpoint behavior](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/README.md#delete-endpoints)
