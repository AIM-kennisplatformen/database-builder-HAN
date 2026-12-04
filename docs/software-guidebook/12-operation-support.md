# Operation and Support

## Find an operation

Save the operation ID emitted in the progress stream. If the connection closes or a failure needs investigation, query the operation endpoint using the identity that started it.
An unknown operation and an operation owned by another identity both return HTTP 404. [Operation lookup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/operations.py) · [Document operation example](sharepoint-documents/selection-and-api.md#follow-an-operation)

## Interrupted ingestion

- **Employee sync or workbook import.** Consult the durable outcome before retrying. Startup marks interrupted work and reconciles publications. The workbook recovery test shows how an import can recover after graph publication but before PostgreSQL completion. [Startup wiring](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py) · [Workbook recovery test](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/test_ubwfris.py)
- **SharePoint discovery or processing.** Identify the failed drive or file stage. A failed drive refresh retains the previous checkpoint and skips file processing for that drive in the current run. A failed rebuild leaves an earlier complete generation available. The recovery table explains when a retry can reconcile a successful TypeDB activation. [Selection and API behavior](sharepoint-documents/selection-and-api.md) · [Interruption and cleanup](sharepoint-documents/processing-and-storage.md#freshness-and-interruption-boundaries)
- **SharePoint passage appears missing.** Check the operation outcome, live TypeDB generation, and matching Qdrant points. For the planned Studio path, reader access is a separate check. An indexed passage can be outside the reader's verified access. [Data lookup](09-data.md#where-to-look) · [Reader access design](sharepoint-documents/search-design.md#access-first-search)

The employee and workbook delete endpoints clear shared data when enabled. Check the README for their scope and guards before using them to reset a local environment. [Delete endpoint behavior](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/README.md#delete-endpoints)
