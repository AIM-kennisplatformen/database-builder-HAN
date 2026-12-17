# Selection and API behavior

## Select drives and files

Use `GET /api/v1/documents/groups/drives` to find group and drive IDs for the signed-in operator. Pass a group ID from that response to `POST /api/v1/documents/groups/{group_id}/ingestion`. Drive IDs must belong to that group's discovered drives.

```json
{
  "include": [
    {
      "drive_id": "drive-id",
      "paths": ["/A"],
      "extensions": [".pdf", ".md"],
      "depth": 2
    }
  ],
  "exclude": [
    {
      "drive_id": "drive-id",
      "paths": ["/A/private"],
      "extensions": [],
      "depth": 1
    }
  ]
}
```

- An empty `include` refreshes every discovered drive and selects eligible files directly under each scan root. If `include` names drives, exclusions must apply to those drives.
- Empty `paths` refer to the scan root. Empty `extensions` match all extensions. Match paths case-insensitively with either slash convention. Extensions are case-insensitive and accept an optional leading dot.
- Folder selectors apply to files directly in the folder at the default `depth` of `1`. A depth of `2` also reaches one subfolder down. Paths on channel drives are relative to the channel's `filesFolder`.
- For folder rules, the most specific matching path wins per file after depth and extension filters apply. Conflicting include and exclude rules for the same path and overlapping extensions are rejected.
- A path ending in a supported file extension can select that exact file regardless of depth, subject to matching exclusions. Folder includes normally select new, deferred, outdated, or failed files. Exact file includes can explicitly reprocess an unchanged file.

The [document ingestion requests](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/examples/api/v1/documents/ingestion) show all-drive, folder, and exact-file selection.

## Start ingestion from the annotation interface

Select files and folders from a team's named drives.
A folder selection includes supported files in its descendants, including folders that are still collapsed.
Uncheck a file or folder to exclude it from the parent selection.

The selection toolbar shows the chosen folders, individual files, and exclusions before the browser resolves the full set of files.
**Review ingestion** resolves exact file paths, groups them by drive and folder, and shows exclusions.
Removing a file in review updates the tree selection.
Confirm to send one request for the team with the remaining files, including unchanged files.
The team page reports progress, file failures, and the operation ID.
Cancel closes the request, and the page warns before navigation during a run. Published results remain available. [Team ingestion interface](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/client/src/ingestion/TeamIngestion.tsx) · [Operation outcomes](#follow-an-operation)

## Refresh metadata

The operation validates drive selection before refreshing metadata.
Each drive publishes its observations and checkpoint independently, with the checkpoint scoped to the delegated operator and drive scan.
Selection uses the snapshot published by the current run.
If a drive refresh fails, HAN keeps that drive's previous snapshot and skips file processing for that drive in the current run.
Other drives can continue.

Channel roots and path-scoped requests use baseline scans to capture paths. An unscoped drive-root scan can reuse the previous checkpoint if Microsoft Graph reports no changes. A changed or expired delta triggers a new baseline so the scanner can rebuild folder ancestry.

## Follow an operation

| SSE event    | Meaning                                                                                           |
| ------------ | ------------------------------------------------------------------------------------------------- |
| `started`    | Returns the `operation_id` for the run.                                                           |
| `processing` | Reports current file and progress.                                                                |
| `processed`  | Reports a successful file outcome and its chunk count. A successful no-op can report zero chunks. |
| `failed`     | Reports a file failure and its stage. Other files can continue.                                   |
| `complete`   | Reports selected, succeeded, and failed file counts and any skipped drive IDs.                    |
| `error`      | Reports an operation-level failure.                                                               |

Use `GET /api/v1/operations/{operation_id}` as the same Microsoft Graph principal to inspect the persisted status and summary. The operation runs within the SSE request. A disconnect can interrupt remaining work. Published drive checkpoints and file generations remain available, as described in [Processing and storage](09-data.sharepoint-documents.md).
