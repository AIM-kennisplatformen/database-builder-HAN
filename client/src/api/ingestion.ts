import { openIngestionStream, type DocumentIngestRequest } from "./client";

type IngestionEvent =
  | { type: "started"; operationId: string }
  | {
      type: "processing" | "processed" | "failed";
      file: string;
      driveId: string;
      processed: number;
      total: number;
    }
  | {
      type: "complete";
      operationId: string;
      succeeded: number;
      failed: number;
      skippedDriveIds: string[];
    };

function decodeIngestionEvent(frame: string): IngestionEvent | undefined {
  let event = "";
  const data: string[] = [];
  for (const line of frame.split(/\r?\n/)) {
    if (line.startsWith("event:")) event = line.slice(6).replace(/^ /, "");
    if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (data.length === 0) return;

  const payload: unknown = JSON.parse(data.join("\n"));
  if (!payload || typeof payload !== "object") {
    throw new Error("The server sent an invalid ingestion update.");
  }
  const fields = payload as Record<string, unknown>;

  switch (event) {
    case "error":
      throw new Error(
        typeof fields.error === "string" ? fields.error : "The ingestion operation failed.",
      );
    case "started":
      if (typeof fields.operation_id === "string") {
        return { type: event, operationId: fields.operation_id };
      }
      break;
    case "processing":
    case "processed":
    case "failed":
      if (
        typeof fields.title === "string" &&
        typeof fields.drive_id === "string" &&
        typeof fields.processed_count === "number" &&
        typeof fields.total_count === "number"
      ) {
        return {
          type: event,
          file: typeof fields.path === "string" ? fields.path : fields.title,
          driveId: fields.drive_id,
          processed: fields.processed_count,
          total: fields.total_count,
        };
      }
      break;
    case "complete":
      if (
        typeof fields.operation_id === "string" &&
        typeof fields.succeeded_count === "number" &&
        typeof fields.failed_count === "number" &&
        Array.isArray(fields.skipped_drive_ids) &&
        fields.skipped_drive_ids.every((id: unknown) => typeof id === "string")
      ) {
        return {
          type: event,
          operationId: fields.operation_id,
          succeeded: fields.succeeded_count,
          failed: fields.failed_count,
          skippedDriveIds: fields.skipped_drive_ids,
        };
      }
      break;
    default:
      return;
  }
  throw new Error("The server sent an incomplete ingestion update.");
}

export async function* ingestDocuments(
  groupId: string,
  body: DocumentIngestRequest,
  signal: AbortSignal,
): AsyncGenerator<IngestionEvent> {
  const stream = await openIngestionStream(groupId, body, signal);
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  let completed = false;
  try {
    for (let chunk = await reader.read(); !chunk.done; chunk = await reader.read()) {
      const frames = (pending + chunk.value).split(/\r?\n\r?\n/);
      pending = frames.pop() ?? "";
      for (const frame of frames) {
        const event = decodeIngestionEvent(frame);
        if (event) {
          completed ||= event.type === "complete";
          yield event;
        }
      }
    }
    if (!completed) throw new Error("The ingestion stream ended before reporting an outcome.");
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
