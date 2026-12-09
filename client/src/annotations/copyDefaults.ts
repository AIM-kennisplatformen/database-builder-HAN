import {
  getAnnotation,
  listFolderChildren,
  saveAnnotation,
  type AnnotationPayload,
  type AnnotationResponse,
  type AnnotationTarget,
} from "../api/client";
import type { AnnotationFile, FileDraft } from "./browserDrafts";
import {
  getNextLocalId,
  getRelationReference,
  isRelationOwnedEntity,
  matchesReference,
  relationFields,
  setRelationReference,
  type AnnotationEntity,
} from "./model";

export type CopyMode = "fill" | "replace";
type DriveItem = Exclude<AnnotationTarget, { kind: "team" }>;

export function copyDefaults(
  current: AnnotationPayload,
  defaults: AnnotationPayload,
  mode: CopyMode,
): AnnotationPayload {
  if (mode === "replace") return defaults;
  if (current.entities.length === 0 && current.relations.length === 0) return defaults;

  const entities = [...current.entities];
  const usedIds = new Set(
    entities.filter((entity) => entity.source === "local").map((entity) => entity.id),
  );
  const copiedIds = new Map<string, string>();
  function copyEntity(entity: AnnotationEntity) {
    if (entity.source === "graph") {
      if (!entities.some((entry) => matchesReference(entry, entity))) entities.push(entity);
      return entity.id;
    }
    const copied = copiedIds.get(entity.id);
    if (copied !== undefined) return copied;
    const id = usedIds.has(entity.id) ? getNextLocalId(entity.kind, entities) : entity.id;
    copiedIds.set(entity.id, id);
    usedIds.add(id);
    entities.push({ ...entity, id });
    return id;
  }

  if (current.entities.every(isRelationOwnedEntity)) {
    for (const entity of defaults.entities.filter((entry) => !isRelationOwnedEntity(entry))) {
      copyEntity(entity);
    }
  }
  if (current.relations.length > 0) return { entities, relations: current.relations };

  const relations = defaults.relations.map((relation) => {
    let updated = relation;
    for (const role of relationFields[relation.kind].roles) {
      const reference = getRelationReference(relation, role);
      if (!reference || (reference.source === "graph" && !role.ownsEntity)) continue;
      const entity = defaults.entities.find((entry) => matchesReference(entry, reference));
      if (!entity && reference.source === "local")
        throw new Error("A team default relation is missing its local entity.");
      if (entity)
        updated = setRelationReference(updated, role, { ...reference, id: copyEntity(entity) });
    }
    return updated;
  });
  return { entities, relations };
}

const emptyAnnotation: AnnotationPayload = { entities: [], relations: [] };

async function listFolderTargets(groupId: string, root: DriveItem, signal: AbortSignal) {
  const items = [root];
  const seen = new Set([root.itemId]);
  for (const item of items) {
    signal.throwIfAborted();
    if (item.kind !== "folder") continue;
    const children = await listFolderChildren(groupId, item.driveId, item.path, signal);
    for (const child of children) {
      if (seen.has(child.item_id)) continue;
      seen.add(child.item_id);
      items.push({
        kind: child.kind,
        driveId: item.driveId,
        itemId: child.item_id,
        name: child.name,
        path: `${item.path}/${child.name}`,
      });
    }
  }
  return items;
}

type CopyProgress = { processed: number; total: number };
type FileDraftTargets = {
  get: (file: AnnotationFile) => FileDraft | undefined;
  stage: (file: AnnotationFile, draft: FileDraft) => void;
};

async function copyDefaultsToTarget(
  groupId: string,
  item: DriveItem,
  defaults: AnnotationPayload,
  mode: CopyMode,
  signal: AbortSignal,
  fileDrafts: FileDraftTargets,
) {
  const current = await getAnnotation(groupId, item, signal);
  signal.throwIfAborted();
  const file = item.kind === "file" ? { ...item, kind: "file" as const } : undefined;
  const draft = file && fileDrafts.get(file);
  const before = draft?.payload ?? current?.payload ?? emptyAnnotation;
  const payload = copyDefaults(before, defaults, mode);
  if (JSON.stringify(payload) === JSON.stringify(before)) {
    return { outcome: "unchanged" as const, stored: current };
  }
  if (file) {
    fileDrafts.stage(file, {
      target: file,
      editedAt: draft ? draft.editedAt : (current?.edited_at ?? null),
      payload,
    });
    return { outcome: "staged" as const, stored: current };
  }
  const stored = await saveAnnotation(groupId, item, payload, signal);
  return { outcome: "updated" as const, stored };
}

export async function copyFolderDefaults(
  groupId: string,
  target: DriveItem,
  defaults: AnnotationPayload,
  mode: CopyMode,
  signal: AbortSignal,
  onProgress: (progress: CopyProgress) => void,
  fileDrafts: FileDraftTargets,
) {
  const items = await listFolderTargets(groupId, target, signal);
  const failures: { path: string; message: string }[] = [];
  const outcomes = { updated: 0, staged: 0, unchanged: 0 };
  let folderAnnotation: AnnotationResponse | null | undefined;
  onProgress({ processed: 0, total: items.length });
  for (const item of items) {
    signal.throwIfAborted();
    try {
      const { outcome, stored } = await copyDefaultsToTarget(
        groupId,
        item,
        defaults,
        mode,
        signal,
        fileDrafts,
      );
      outcomes[outcome] += 1;
      if (item === target) folderAnnotation = stored;
    } catch (error) {
      signal.throwIfAborted();
      failures.push({
        path: item.path,
        message: error instanceof Error ? error.message : "Copy failed.",
      });
    }
    onProgress({
      processed: outcomes.updated + outcomes.staged + outcomes.unchanged + failures.length,
      total: items.length,
    });
  }
  return { ...outcomes, failures, folderAnnotation };
}
