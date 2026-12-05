import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type GroupDrives = components["schemas"]["GroupDrivesResponse"];
export type DocumentIngestRequest = components["schemas"]["DocumentIngestRequestBody"];

const client = createClient<paths>();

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
