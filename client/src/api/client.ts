import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type GroupDrives = components["schemas"]["GroupDrivesResponse"];
export type DocumentIngestRequest = components["schemas"]["DocumentIngestRequestBody"];
export type AnnotationPayload = components["schemas"]["AnnotationPayload"];
export type AnnotationResponse = components["schemas"]["AnnotationResponse"];
export type AnnotationEntityMatch = components["schemas"]["AnnotationEntityMatchResponse"];
export type AnnotationEntityKind = components["schemas"]["AnnotationEntitySearchKind"];

export type AnnotationTarget =
  | { kind: "team" }
  | { kind: "folder" | "file"; driveId: string; itemId: string; name: string; path: string };

const client = createClient<paths>();

const teamDefaultsPath = "/api/v1/documents/groups/{group_id}/annotation-defaults";
const itemAnnotationPath =
  "/api/v1/documents/groups/{group_id}/drives/{drive_id}/items/{item_id}/annotation";

export async function getAnnotation(
  groupId: string,
  target: AnnotationTarget,
  signal: AbortSignal,
) {
  const { data, response } =
    target.kind === "team"
      ? await client.GET(teamDefaultsPath, { params: { path: { group_id: groupId } }, signal })
      : await client.GET(itemAnnotationPath, {
          params: { path: { group_id: groupId, drive_id: target.driveId, item_id: target.itemId } },
          signal,
        });
  if (!response.ok || data === undefined) {
    throw new Error(`Could not load this annotation (HTTP ${response.status}).`);
  }
  return data;
}

export async function saveAnnotation(
  groupId: string,
  target: AnnotationTarget,
  body: AnnotationPayload,
  signal: AbortSignal,
) {
  const { data, error, response } =
    target.kind === "team"
      ? await client.PUT(teamDefaultsPath, {
          params: { path: { group_id: groupId } },
          body,
          signal,
        })
      : await client.PUT(itemAnnotationPath, {
          params: { path: { group_id: groupId, drive_id: target.driveId, item_id: target.itemId } },
          body,
          signal,
        });
  if (!data) {
    let detail: string | undefined;
    if (error && typeof error === "object") {
      if ("error" in error) detail = error.error.detail;
      else if (Array.isArray(error.detail)) detail = error.detail[0]?.msg;
    }
    throw new Error(detail ?? `Could not save this annotation (HTTP ${response.status}).`);
  }
  return data;
}

export async function searchAnnotationEntities(
  groupId: string,
  kind: AnnotationEntityKind,
  q: string,
  signal: AbortSignal,
) {
  const { data, response } = await client.GET(
    "/api/v1/documents/groups/{group_id}/annotation-entities",
    {
      params: { path: { group_id: groupId }, query: { kind, q } },
      signal,
    },
  );
  if (!data) throw new Error(`Could not search existing entities (HTTP ${response.status}).`);
  return data;
}

export async function listGroups(signal: AbortSignal) {
  const { data, response } = await client.GET("/api/v1/documents/groups/drives", {
    signal,
  });
  if (!data) throw new Error(`Could not load teams (HTTP ${response.status}).`);
  return data;
}

export async function listFolderChildren(
  groupId: string,
  driveId: string,
  folderPath: string,
  signal: AbortSignal,
) {
  const { data, response } = await client.GET(
    "/api/v1/documents/groups/{group_id}/drives/{drive_id}/children",
    {
      params: {
        path: { group_id: groupId, drive_id: driveId },
        query: { folder_path: folderPath },
      },
      signal,
    },
  );
  if (!data) throw new Error(`Could not load this folder (HTTP ${response.status}).`);
  return data;
}

export async function openIngestionStream(
  groupId: string,
  body: DocumentIngestRequest,
  signal: AbortSignal,
) {
  const { data, response } = await client.POST("/api/v1/documents/groups/{group_id}/ingestion", {
    params: { path: { group_id: groupId } },
    headers: { Accept: "text/event-stream" },
    parseAs: "stream",
    body,
    signal,
  });
  if (!response.ok) throw new Error(`Could not start ingestion (HTTP ${response.status}).`);
  if (!data || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    throw new Error("The server did not return an ingestion progress stream.");
  }
  return data;
}
