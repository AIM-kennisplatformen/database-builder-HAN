# External Interfaces

## Ingestion API

Use the running FastAPI server's `/docs` for current request shapes and response schemas. The checked-in requests show how to start a sync, upload an IB or RHA workbook, or select files for ingestion. [API examples](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/examples/api/v1)

Employee sync and document ingestion report progress through server-sent events. Workbook uploads return one JSON response after ingestion. Save the operation ID from the stream or workbook success or ingestion-error response to retrieve the durable outcome under the same Microsoft Graph identity. [Operation lookup and recovery](12-operation-support.md#find-an-operation) · [Document operation example](sharepoint-documents/selection-and-api.md#follow-an-operation)

Employee sync sends a `waiting` event after 10 seconds without an event and every 10 seconds while the stream stays quiet.
A `waiting` event identifies the current phase and includes the operation ID once allocated.
Read `started` for the ID, `progress` for staged counts, and `complete` or `error` for the outcome. [Diagnose a slow sync](12-operation-support.md#diagnose-a-slow-employee-sync)

## Annotation browsing API

The interface uses the server's signed-in Microsoft Graph operator to list groups and their accessible drives.
Each folder request rechecks group membership and drive access before listing the immediate children in Graph.
Folder paths are relative to the discovered location, which is the drive root for a group library or the channel folder for a private or shared channel.
Browsing reads live file and folder names without running ingestion. [Document routes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/documents/drives.py) · [Microsoft Graph folder listing](https://learn.microsoft.com/en-us/graph/api/driveitem-list-children?view=graph-rest-1.0)

The interface submits confirmed file selections to the ingestion endpoint and displays its server-sent events on the team page. [Selection and progress](sharepoint-documents/selection-and-api.md#start-ingestion-from-the-annotation-interface)

## Annotation editing API

| Methods      | Path relative to `/api/v1/documents`                                      | Purpose                                                     |
| ------------ | ------------------------------------------------------------------------- | ----------------------------------------------------------- |
| `GET`, `PUT` | `/groups/{group_id}/annotation-defaults`                                  | Read or replace a team's defaults.                          |
| `GET`, `PUT` | `/groups/{group_id}/drives/{drive_id}/items/{item_id}/annotation`         | Read or replace the annotation of a folder or file.         |
| `POST`       | `/groups/{group_id}/drives/{drive_id}/items/{item_id}/annotation/publish` | Publish a saved file annotation by `edited_at`.             |
| `GET`        | `/groups/{group_id}/annotation-entities`                                  | Find graph references by entity `kind` and search term `q`. |

A read returns `null` when the caller can access the target and it has no saved annotation.
A save takes the typed annotation payload and returns the saved payload, current Graph operator ID, and edit time.
An empty payload saves an empty annotation. [Saved annotations](09-data.md#saved-annotations) · [OpenAPI contract](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/openapi.json)

The operator must still belong to the group for both reads and saves.
Item routes also verify the drive's current association with the group and the operator's access to the item by ID.
For private and shared channels, the API follows parent IDs to verify that the item is inside the discovered channel folder.
Inaccessible groups, drives, and items return `404`. [Annotation routes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/documents/annotations.py) · [Microsoft Graph drive item lookup](https://learn.microsoft.com/en-us/graph/api/driveitem-get?view=graph-rest-1.0)

Publication rechecks access to the selected file and any referenced SharePoint documents.
It returns the publisher, publication time, and saved revision time.
A stale revision or a conflict with existing graph data returns `409`. [Publication and provenance](09-data.md#annotation-publication)

Search returns an ID, kind, graph source, and label for each result.
Contact cards match the associated person, project, or organization name and use that name as the label.
Documents match their title or filename and appear only after a live SharePoint check using the same group and channel restrictions as the item routes. [TypeDB search](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/annotations/entity_search.py)

## Standalone Annotation API

The `/api/v1/annotations` endpoints list, create, and update named workspace drafts independently of the drive browser.
`GET /api/v1/annotations/entities` searches people, projects, topics, and organizations in TypeDB.
Lists, draft reads, and entity searches use PostgreSQL or TypeDB directly.
Creating, saving, or publishing a draft records the signed-in Microsoft Graph operator. [Workspace routes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/standalone_annotations.py)

A create request sends a `name` and typed `payload`.
Update and `POST /api/v1/annotations/{annotation_id}/publish` require the saved `edited_at` value and return `409` if the revision has changed.
Publication uses the same fact ownership and recovery as file annotation publication. [Annotation publication](09-data.md#annotation-publication)

## Inputs

| Interface                | Where to find the contract                                                                                                                                                                                                                                                                                                         |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Microsoft Graph          | [Employee calls and fields](../data-sources/msgraph/employees.md) and [Teams and SharePoint calls and fields](../data-sources/msgraph/documents.md). Both use the server's interactive delegated Microsoft Graph client. [Client setup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py) |
| UBW FRIS workbook upload | [IB and RHA headers and semantics](../data-sources/ubwfris.md). Import uses uploaded exports.                                                                                                                                                                                                                                      |
| Embedding service        | The ingestion pipeline passes prepared SharePoint passages to the configured OpenAI-compatible endpoint. Check the configuration for where content is sent and which model and vector dimensions the index uses. [Settings](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/config.py)           |

## Planned Studio interface

The MCP service will provide user-scoped discovery context to Studio. Use the architecture issue for the open graph tool contract and the SharePoint design for reader identity checks, file-key matching, and passage trace handling. [MCP design #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17) · [SharePoint search design](sharepoint-documents/search-design.md)
