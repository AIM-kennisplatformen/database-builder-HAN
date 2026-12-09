import { saveAnnotation, type AnnotationPayload, type AnnotationTarget } from "../api/client";
import { getFileDocument, hasIncompleteRelation } from "./model";

export type AnnotationFile = Extract<AnnotationTarget, { kind: "file" | "folder" }> & {
  kind: "file";
};

export type FileDraft = {
  target: AnnotationFile;
  payload: AnnotationPayload;
  editedAt: string | null;
};

export type StandaloneDraft = {
  id: string;
  name: string;
  payload: AnnotationPayload;
  editedAt: string | null;
};

type DraftStorage = Pick<Storage, "length" | "key" | "getItem">;

const standalonePrefix = "han:annotation:standalone:";

export function standaloneDraftKey(id: string) {
  return standalonePrefix + id;
}

export function readStandaloneDrafts(storage: DraftStorage) {
  return readDrafts<StandaloneDraft>(
    storage,
    standalonePrefix,
    (key, draft) =>
      typeof draft.id === "string" &&
      standaloneDraftKey(draft.id) === key &&
      typeof draft.name === "string",
  );
}

export function fileDraftKey(groupId: string, target: AnnotationFile) {
  return `han:annotation:file:${JSON.stringify([groupId, target.driveId, target.itemId])}`;
}

export function readFileDrafts(groupId: string, storage: DraftStorage) {
  const prefix = `han:annotation:file:[${JSON.stringify(groupId)},`;
  return readDrafts<FileDraft>(
    storage,
    prefix,
    (key, draft) => draft.target?.kind === "file" && fileDraftKey(groupId, draft.target) === key,
  );
}

function readDrafts<Draft extends { payload: AnnotationPayload; editedAt: string | null }>(
  storage: DraftStorage,
  prefix: string,
  matches: (key: string, draft: Draft) => boolean,
) {
  const drafts: Record<string, Draft> = {};
  for (let index = 0; index < storage.length; index += 1) {
    const key = storage.key(index);
    if (!key?.startsWith(prefix)) continue;
    const value = storage.getItem(key);
    if (!value) continue;
    try {
      const draft = JSON.parse(value) as Draft | null;
      if (
        Array.isArray(draft?.payload?.entities) &&
        Array.isArray(draft.payload?.relations) &&
        (draft.editedAt === null || typeof draft.editedAt === "string") &&
        matches(key, draft)
      ) {
        drafts[key] = draft;
      }
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
    }
  }
  return drafts;
}

export function useBrowserDrafts<Draft>(read: (storage: Storage) => Record<string, Draft>) {
  const [cache, setCache] = useState<{ drafts: Record<string, Draft>; error: boolean }>(() => {
    try {
      return { drafts: read(localStorage), error: false };
    } catch {
      return { drafts: {}, error: true };
    }
  });

  function write(key: string, draft: Draft | null) {
    let failed = false;
    try {
      if (draft) localStorage.setItem(key, JSON.stringify(draft));
      else localStorage.removeItem(key);
    } catch {
      failed = true;
    }
    setCache((previous) => {
      const drafts = { ...previous.drafts };
      if (draft) drafts[key] = draft;
      else delete drafts[key];
      return { drafts, error: previous.error || failed };
    });
  }

  return { ...cache, write };
}

export function includeFileDocument(payload: AnnotationPayload): AnnotationPayload {
  const document = getFileDocument(payload.entities);
  return payload.entities.includes(document)
    ? payload
    : { ...payload, entities: [...payload.entities, document] };
}

export async function saveFileDrafts(
  groupId: string,
  drafts: readonly FileDraft[],
  signal: AbortSignal,
  onSaved: (draft: FileDraft) => void,
) {
  let saved = 0;
  const errors: Record<string, string> = {};
  for (const draft of drafts) {
    signal.throwIfAborted();
    try {
      if (hasIncompleteRelation(draft.payload.relations, draft.payload.entities))
        throw new Error("Choose an entity for every relation role before saving.");
      await saveAnnotation(
        groupId,
        draft.target,
        includeFileDocument(draft.payload),
        signal,
        draft.editedAt,
      );
    } catch (error) {
      signal.throwIfAborted();
      errors[fileDraftKey(groupId, draft.target)] =
        error instanceof Error ? error.message : "The annotation could not be saved.";
      continue;
    }
    signal.throwIfAborted();
    onSaved(draft);
    saved += 1;
  }
  return { saved, errors };
}
import { useState } from "react";
