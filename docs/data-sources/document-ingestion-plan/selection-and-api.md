# Selection and API behavior

## Combined operation

The document-ingestion operation uses `POST /api/v1/documents/groups/{group_id}/ingestion` to refresh group drives internally, then processes files selected from the refreshed catalog. Its sequence is:

1. Validate the full group, drive, path, and extension selection before metadata writes begin.
2. Refresh metadata for selected drives, regardless of whether the catalog already has records.
3. After a drive's refresh completes and publishes, select eligible files from that snapshot.
4. Process selected files independently and report outcomes under a run identifier.

Metadata refresh is the freshness boundary. If a drive refresh fails, do not process files from that drive in this run. Other successfully refreshed drives may proceed. Standalone metadata ingestion and reset endpoints have been removed.

## Content preview

`POST /api/v1/documents/groups/{group_id}/preview` accepts the `include` and `exclude` drive selector body. The required `path` query parameter is the full file path relative to the selected drive or channel scan root. The endpoint refreshes selected drives with path capture enabled, then matches that path in the exact published snapshots, including unchanged files. If the path matches files on multiple selected drives, the request returns 409; an absent match returns 404. Empty paths and traversal segments return 422. `output=json` returns normalized Markdown, token-budgeted chunks, source locations, and a `ready`, `no_readable_text`, `unsupported`, or `failed` status. `output=markdown` returns a UTF-8 `text/markdown` attachment with an RFC 5987 filename when readable text is available. This endpoint does not publish embeddings or change vector storage.

Set the preview folder's `file_path` variable to the full file path relative to its drive or channel scan root. Then use the OpenCollection [JSON preview request](../../../server/examples/api/v1/documents/preview/preview-document.yml) to inspect chunks, or the [Markdown download request](../../../server/examples/api/v1/documents/preview/download-markdown.yml) to save the normalized document directly as a `.md` file.

## Selection

Document ingestion accepts the existing include and exclude selector shape, with a drive ID and optional relative paths and extensions. Each ingestion selector accepts its own `depth`, defaulting to `1`. Depth counts files below that selector's folder: `1` includes files directly in that folder, while `2` also includes files one subfolder down. Exact file paths are unaffected by depth.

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

An empty include selects every drive discovered for the group. Empty paths mean the drive root; empty extensions mean all extensions. Exclusions narrow the selected set. Drive discovery and the current delegated Graph access determine which drives are eligible; a caller-supplied drive ID does not grant access. For channel drives, paths are relative to the folder returned by `filesFolder`; for other drives, they are relative to the drive root.

Normalize paths by treating `/` and `\\` as separators, trimming leading and trailing separators, and case-folding before matching. Normalize extensions by trimming whitespace, removing leading dots, and lowercasing. A filename with no extension matches only wildcard rules. A leading-dot filename such as `.env` has extension `env`.

More-specific paths override only the extension decisions they explicitly name. For example, if `/A` includes `.pdf` and `.md` and excludes `.xlsx`, while `/A/B` includes `.docx` and excludes `.pdf`, files under `/A/B` with `.md` or `.docx` remain selected; `.pdf` and `.xlsx` are excluded. At equal path specificity, conflicting include and exclude selectors that overlap in path and extension are invalid and must fail before writes begin. Disjoint selectors are allowed. This precedence is the target behavior for the internal metadata refresh and document ingestion.

## Per-file outcomes

Report a distinct outcome for every selected file. At minimum distinguish:

| Outcome            | Meaning                                                                                                               |
| ------------------ | --------------------------------------------------------------------------------------------------------------------- |
| `processed`        | Text was extracted, passages were formed and embedded, and a complete generation was published.                       |
| `unchanged`        | Source content and relevant processing policy match the active successful result; no rebuild was needed.              |
| `no_readable_text` | The file is supported or inspected but contains no extractable text, such as a scanned PDF.                           |
| `unsupported`      | The file format is outside the supported set.                                                                         |
| `failed`           | A processing stage failed after its bounded retry attempts. The previous complete generation, if any, remains active. |
| `outdated`         | The source changed during processing or the result needs rebuilding under the current processing policy.              |

The exact event field names can follow the API conventions. The run response or event stream must identify the drive and file for each outcome, identify the failed stage when applicable, and summarize per-drive refresh and processing results. Keep run reporting within the request and event-stream operation; a durable background job and reconnect endpoint are outside this delivery. Metadata refresh keeps its current request-bound cancellation behavior.

Use bounded retries for transient download, extraction, embedding, or Qdrant failures. A source version change between metadata refresh/download and publication discards that attempt and reports `outdated` for later processing. Record the source content version and relevant processor/policy version with the outcome so changes can be detected.

## Access boundary

Metadata observations describe what the ingesting operator could see; they do not prove a future reader can access a file. The MCP/search path must check access for the requesting user at query time. Test that path with the available HAN account and simulated Graph responses for a second user and a denied file.

Validate whether delegated Graph calls can produce a sufficiently accurate and timely set of accessible files on the selected group drives. If enumeration is incomplete, the demonstration may use a smaller candidate set and directly check selected files before returning their project links or passages. Record any remaining limitation clearly. Do not present stored observations as current access evidence.

A retry reconciles a matching active TypeDB generation with PostgreSQL when its source content version and processing policy match, avoiding another download or embedding request after a publication succeeded but outcome persistence failed. Discovery uses full path-capturing baseline scans for scoped or channel roots. An unscoped drive-root scan may reuse its checkpoint when Graph reports no changes; changed or expired deltas fall back to a baseline.
