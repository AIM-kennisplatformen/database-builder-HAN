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

| Methods                | Path relative to `/api/v1/documents`                              | Purpose                                                          |
| ---------------------- | ----------------------------------------------------------------- | ---------------------------------------------------------------- |
| `GET`, `PUT`, `DELETE` | `/groups/{group_id}/annotation-defaults`                          | Read, replace, or delete a team's defaults.                      |
| `GET`, `PUT`, `DELETE` | `/groups/{group_id}/drives/{drive_id}/items/{item_id}/annotation` | Read, replace, or delete the annotation of a folder or file.     |
| `GET`                  | `/groups/{group_id}/annotation-entities`                          | Find graph references by entity `kind` and search term `q`.      |
| `GET`                  | `/groups/{group_id}/annotation-entities/resolve`                  | Resolve the current label by entity `kind` and exact graph `id`. |

A read returns `null` if an accessible file has no committed annotation or a folder has no template.
A team save takes the typed annotation payload directly. A folder or file save takes `{payload, edited_at}`.
For files, pass `null` for the first save or the `edited_at` returned by the last read.
A successful save returns the saved payload, current Graph operator ID, and revision time. [Saved annotations](09-data.md#saved-annotations) · [OpenAPI contract](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/openapi.json)

The operator must still belong to the group for both reads and saves.
Item routes also verify the drive's current association with the group and the operator's access to the item by ID.
For private and shared channels, the API follows parent IDs to verify that the item is inside the discovered channel folder.
Inaccessible groups, drives, and items return `404`. [Annotation routes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/annotations/documents.py) · [Microsoft Graph drive item lookup](https://learn.microsoft.com/en-us/graph/api/driveitem-get?view=graph-rest-1.0)

A file save writes to TypeDB and records the committed snapshot and provenance in PostgreSQL.
A stale revision or a conflict with existing graph data returns `409`.
The team interface makes a separate request per file in a batch. [Publication and provenance](09-data.md#annotation-publication)

Search returns an ID, kind, graph source, and label for each result.
Contact cards match the associated person, project, or organization name and use that name as the label.
Documents match their title or filename and appear only after a live SharePoint check using the same group and channel restrictions as the item routes. Exact lookup returns one picker result or `null` if the reference is missing or its document is inaccessible. [TypeDB search](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/annotations/entity_search.py)

### Project annotation API

Paths are relative to `/api/v1/documents`.

| Methods      | Path                                                                      | Purpose                               |
| ------------ | ------------------------------------------------------------------------- | ------------------------------------- |
| `GET`, `PUT` | `/groups/{group_id}/project-annotation`                                   | Read or change the group's default.   |
| `GET`, `PUT` | `/groups/{group_id}/drives/{drive_id}/items/{item_id}/project-annotation` | Read or change a file-level decision. |

A group save takes `{project_id, edited_at}`. Pass a null project ID to clear the default.
A file save takes `{mode, project_id, edited_at}` with `inherit`, `override`, or `exclude` as the mode. Supply a project ID for `override`.
The response contains the saved mode, project ID if applicable, and revision time. A missing group default or file decision returns `null`.
On a file read, `?effective=true` falls back to the group default when the file has no decision.
Pass the last revision when saving, or `null` for a new decision. A stale revision returns `409`.
The routes check current group membership and live access to the selected file. [Project annotation routes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/annotations/project.py) · [Project annotations](09-data.md#project-annotations)

### Document defaults API

Paths below are relative to `/api/v1/documents`.

| Methods                | Path                                                                               | Purpose                                                                     |
| ---------------------- | ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `GET`, `PUT`, `DELETE` | `/groups/{group_id}/drives/{drive_id}/document-defaults`                           | Edit defaults for the accessible drive root.                                |
| `GET`, `PUT`, `DELETE` | `/groups/{group_id}/drives/{drive_id}/items/{item_id}/document-defaults`           | Edit defaults for a folder.                                                 |
| `GET`                  | `/groups/{group_id}/drives/{drive_id}/items/{item_id}/inherited-document-defaults` | Preview the nearest defaults for each relation type for an accessible file. |

A default save takes `{payload, edited_at}`. Send a null revision to create it. The typed payload uses one local document placeholder for the supported relations and can include local or graph targets. An inherited result groups suggestions by the source folder. The lookup checks live SharePoint access to the file and its ancestors. [Document defaults routes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/annotations/document_defaults.py)

All annotation and defaults DELETE endpoints require the last saved `edited_at` as a query parameter. A successful deletion or a repeated deletion of an absent record returns `204`, and a stale revision returns `409`. [Publication and provenance](09-data.md#annotation-publication)

## Standalone Annotation API

The `/api/v1/annotations` endpoints list and read committed workspace annotations independently of the drive browser.
`GET /api/v1/annotations/entities` searches people, projects, topics, and organizations in TypeDB. `GET /api/v1/annotations/entities/resolve` resolves the same entity kinds by exact graph ID and returns `null` if there is no match.
Reads and searches use PostgreSQL or TypeDB directly.

`PUT /api/v1/annotations/{annotation_id}` takes `{name, payload, edited_at}`. For a new annotation, the caller supplies a UUID and a `null` revision.
A save records the signed-in Microsoft Graph operator and returns `409` for a stale revision or graph conflict.
Workspace payloads support project participation and management and exclude document references.
`DELETE /api/v1/annotations/{annotation_id}` removes the record and withdraws its published contribution. The workspace uses the same fact ownership and recovery as a file save. [Workspace routes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/annotations/standalone.py) · [Annotation publication](09-data.md#annotation-publication)

## Inputs

| Interface                | Where to find the contract                                                                                                                                                                                                                                                                                                         |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Microsoft Graph          | [Employee calls and fields](../data-sources/msgraph/employees.md) and [Teams and SharePoint calls and fields](../data-sources/msgraph/documents.md). Both use the server's interactive delegated Microsoft Graph client. [Client setup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py) |
| UBW FRIS workbook upload | [IB and RHA headers and semantics](../data-sources/ubwfris.md). Import uses uploaded exports.                                                                                                                                                                                                                                      |
| Embedding service        | The ingestion pipeline passes prepared SharePoint passages to the configured OpenAI-compatible endpoint. Check the configuration for where content is sent and which model and vector dimensions the index uses. [Settings](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/config.py)           |

## Studio authentication API

Studio calls `POST /api/v1/studio/auth/token` to start interactive sign-in on the HAN workstation and receive a one-hour encrypted identity token.
Its backend sends the token in the body of `POST /api/v1/studio/auth/resolve` to recover the verified Graph user ID.
Both endpoints require the Studio service key as a bearer credential.
HAN rejects expired or modified tokens and returns `409` when another Studio sign-in is in progress. [Route implementation](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/studio_auth.py) · [Identity boundaries](sharepoint-documents/search-design.md#local-identity-and-token-handling)

## Planned Studio discovery interface

The MCP service will provide user-scoped discovery context to Studio. Use the architecture issue for the open graph tool contract and the SharePoint design for reader identity checks, file-key matching, and passage trace handling. [MCP design #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17) · [SharePoint search design](sharepoint-documents/search-design.md)
