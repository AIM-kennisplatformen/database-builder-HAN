import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type GroupDrives = components["schemas"]["GroupDrivesResponse"];
export type DocumentIngestRequest = components["schemas"]["DocumentIngestRequestBody"];
export type AnnotationPayload = components["schemas"]["AnnotationPayload"];
export type AnnotationResponse = components["schemas"]["AnnotationResponse"];
export type AnnotationEntityMatch = components["schemas"]["AnnotationEntityMatchResponse"];
export type AnnotationEntityKind = components["schemas"]["AnnotationEntitySearchKind"];
export type AnnotationEntitySearch = (
  kind: AnnotationEntityKind,
  term: string,
  signal: AbortSignal,
) => Promise<AnnotationEntityMatch[]>;
export type StandaloneAnnotation = components["schemas"]["StandaloneAnnotationResponse"];

export type AnnotationTarget =
  | { kind: "team" }
  | { kind: "folder" | "file"; driveId: string; itemId: string; name: string; path: string };

const client = createClient<paths>();

const teamDefaultsPath = "/api/v1/documents/groups/{group_id}/annotation-defaults";
const itemAnnotationPath =
  "/api/v1/documents/groups/{group_id}/drives/{drive_id}/items/{item_id}/annotation";
const standalonePath = "/api/v1/annotations";
const standaloneItemPath = "/api/v1/annotations/{annotation_id}";

function workspaceError(message: string, error: unknown, status: number) {
  if (typeof error === "object" && error !== null && "error" in error) {
    const detail = error.error;
    if (
      typeof detail === "object" &&
      detail !== null &&
      "detail" in detail &&
      typeof detail.detail === "string"
    ) {
      return new Error(detail.detail);
    }
  }
  return new Error(`${message} (HTTP ${status}).`);
}

export async function listStandaloneAnnotations(signal: AbortSignal) {
  const { data, error, response } = await client.GET(standalonePath, { signal });
  if (!data)
    throw workspaceError("Could not load the annotation workspace", error, response.status);
  return data;
}

export async function getStandaloneAnnotation(id: string, signal: AbortSignal) {
  const { data, error, response } = await client.GET(standaloneItemPath, {
    params: { path: { annotation_id: id } },
    signal,
  });
  if (!data) throw workspaceError("Could not load this annotation", error, response.status);
  return data;
}

export async function saveStandaloneAnnotation(
  id: string,
  name: string,
  payload: AnnotationPayload,
  editedAt: string | null,
  signal: AbortSignal,
) {
  const { data, error, response } = await client.PUT(standaloneItemPath, {
    params: { path: { annotation_id: id } },
    body: { name, payload, edited_at: editedAt },
    signal,
  });
  if (!data) throw workspaceError("Could not save this annotation", error, response.status);
  return data;
}

export const searchStandaloneEntities: AnnotationEntitySearch = async (kind, q, signal) => {
  if (kind === "document" || kind === "contact_card") return [];
  const { data, error, response } = await client.GET(`${standalonePath}/entities`, {
    params: { query: { kind, q } },
    signal,
  });
  if (!data) throw workspaceError("Could not search existing entities", error, response.status);
  return data;
};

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
  editedAt: string | null = null,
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
          body: { payload: body, edited_at: editedAt },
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

export async function resolveAnnotationEntity(
  groupId: string,
  kind: AnnotationEntityKind,
  id: string,
  signal: AbortSignal,
) {
  const { data, response } = await client.GET(
    "/api/v1/documents/groups/{group_id}/annotation-entities/resolve",
    { params: { path: { group_id: groupId }, query: { kind, id } }, signal },
  );
  if (!response.ok) throw new Error(`Could not resolve this entity (HTTP ${response.status}).`);
  return data ?? null;
}

export async function resolveStandaloneEntity(
  kind: AnnotationEntityKind,
  id: string,
  signal: AbortSignal,
) {
  if (kind === "document" || kind === "contact_card") return null;
  const { data, error, response } = await client.GET(`${standalonePath}/entities/resolve`, {
    params: { query: { kind, id } },
    signal,
  });
  if (!response.ok) throw workspaceError("Could not resolve this entity", error, response.status);
  return data ?? null;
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
