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

## Studio discovery interface

The MCP service provides user-scoped discovery context to Studio. [MCP design #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17) · [SharePoint search design](sharepoint-documents/search-design.md)

### Find expertise

`find_experts` takes the exact HAN topic name. HAN mounts FastMCP on its existing FastAPI server and shares the application's lifespan. Use Streamable HTTP at `http://localhost:8001/mcp/` locally or `http://han-backend:8001/mcp/` on the shared Docker network. [FastMCP integration](https://gofastmcp.com/docs/integrations/fastapi#lifespan-management)

`server/src/mcp/server.py` mounts the expertise tool module from `server/src/mcp/tools/`. The tool calls the `ExpertiseSearch` domain port, and FastAPI startup supplies its TypeDB implementation.

Studio builds a Streamable HTTP client for each chat turn using the signed-in session.
The client sends the Studio service key as an `Authorization: Bearer` credential and the encrypted identity token in `X-HAN-Identity-Token`.
HAN validates both headers before handling any MCP request and supplies the verified identity to the tool.
The identity token expires one hour after sign-in and requires a fresh sign-in at expiry.
The lookup uses a separate interactive Microsoft Graph reader credential and verifies its current identity against the token on each call.

```json
{
  "topic": "Water safety",
  "max_hops": 3,
  "limit": 10,
  "weights": {
    "direct": { "competency": 1, "interest": 0.6 },
    "transitive": {
      "topic_document": { "topic_assignment": 0.95 },
      "topic_project": { "topic_assignment": 0.65 },
      "document_person": { "authoring": 1 },
      "project_document": { "project_material": 0.8 }
    },
    "hop_decay": 0.6
  }
}
```

Only `topic` is required. Omitted weights retain their defaults. Weights range from 0 to 1, and zero disables the specified relationship. The hop names read in traversal order from the topic toward the person. For example, a project tagged with a topic can lead to someone who authored one of the project's documents.

| Weight group                           | Supported relationships and default weights                                         |
| -------------------------------------- | ----------------------------------------------------------------------------------- |
| `direct`                               | `competency` (1), `responsibility` and `topic_assignment` (0.8), `interest` (0.6)   |
| `topic_document`                       | Same topic relationships as `direct`, scaled by 0.95                                |
| `topic_project`                        | Same topic relationships as `direct`, scaled by 0.75                                |
| `document_person`                      | `authoring` (1), `document_contribution` (0.8)                                      |
| `project_person`                       | `project_management` (1), `project_participation` (0.8)                             |
| `document_project`, `project_document` | `project_material` (0.8 in each direction)                                          |
| `project_project`                      | `project_parent` and `project_child` (0.7 in each direction of `project_structure`) |

A direct path scores its relationship weight. A transitive path multiplies its relationship weights and applies `hop_decay` (default 0.6) once for each extra hop. With the example weights, topic → project → document → author scores `0.65 × 0.8 × 1 × 0.6² = 0.1872`. Defaults rank direct links above transitive links, and callers can change that ordering with weight overrides.

The result contains the topic and up to `limit` people (default 10, range 1–50).
Each match includes the person's available name and contact channels, a score, and the strongest evidence path.
Path entities carry the topic or project name, the person's details, and the document title and filename where available.
Contact channels may contain email addresses, phone numbers, and websites.
The response omits internal identifiers, and annotation details follow the same source access checks as evidence.
Scores are ranking signals.
The strongest path wins for each person, so duplicate facts and repeated paths cannot inflate a score.
Ties prefer fewer hops, then order people by graph ID.
A missing topic or a topic without eligible paths returns an empty list. Set `max_hops` to 1 for direct links only (default 3, range 1–8).

HAN checks access to the published annotation files by exact drive and item ID in Microsoft Graph. It uses PostgreSQL publication records to select facts from those files, standalone annotations, and UBW FRIS project hierarchy and management links. TypeDB supplies the current graph relationships, so a publication record alone cannot create a match. File authorization also applies to document-derived person or project topic assignments without a document node in the evidence path. Results report `document_coverage: partial` when Graph confirms only a subset of published annotation files. [Access-first search](sharepoint-documents/search-design.md#access-first-search)
