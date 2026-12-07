import {
  getAnnotation,
  listFolderChildren,
  saveAnnotation,
  type AnnotationPayload,
  type AnnotationResponse,
  type AnnotationTarget,
} from "../api/client";
import {
  getNextLocalId,
  getRelationReference,
  relationFields,
  setRelationReference,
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
  if (current.entities.length === 0) return { ...current, entities: defaults.entities };
  if (current.relations.length > 0) return current;

  const entities = [...current.entities];
  const usedIds = new Set(
    entities.filter((entity) => entity.source === "local").map((entity) => entity.id),
  );
  const copiedIds = new Map<string, string>();
  const defaultsById = new Map(
    defaults.entities
      .filter((entity) => entity.source === "local")
      .map((entity) => [entity.id, entity]),
  );
  const relations = defaults.relations.map((relation) => {
    let updated = relation;
    for (const role of relationFields[relation.kind].roles) {
      const reference = getRelationReference(relation, role);
      if (reference?.source !== "local") continue;
      const entity = defaultsById.get(reference.id);
      if (!entity) throw new Error("A team default relation is missing its local entity.");
      let id = copiedIds.get(reference.id);
      if (id === undefined) {
        id = usedIds.has(reference.id) ? getNextLocalId(entity.kind, entities) : reference.id;
        copiedIds.set(reference.id, id);
        usedIds.add(id);
        entities.push({ ...entity, id });
      }
      updated = setRelationReference(updated, role, { ...reference, id });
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

export async function copyFolderDefaults(
  groupId: string,
  target: DriveItem,
  defaults: AnnotationPayload,
  mode: CopyMode,
  signal: AbortSignal,
  onProgress: (progress: CopyProgress) => void,
) {
  const items = await listFolderTargets(groupId, target, signal);
  const failures: { path: string; message: string }[] = [];
  let updated = 0;
  let unchanged = 0;
  let folderAnnotation: AnnotationResponse | null | undefined;
  onProgress({ processed: 0, total: items.length });
  for (const item of items) {
    signal.throwIfAborted();
    try {
      const current = await getAnnotation(groupId, item, signal);
      const payload = copyDefaults(current?.payload ?? emptyAnnotation, defaults, mode);
      const unchangedPayload =
        JSON.stringify(payload) === JSON.stringify(current?.payload ?? emptyAnnotation);
      const stored = unchangedPayload
        ? current
        : await saveAnnotation(groupId, item, payload, signal);
      if (unchangedPayload) unchanged += 1;
      else updated += 1;
      if (item === target) folderAnnotation = stored;
    } catch (error) {
      signal.throwIfAborted();
      failures.push({
        path: item.path,
        message: error instanceof Error ? error.message : "Copy failed.",
      });
    }
    onProgress({ processed: updated + unchanged + failures.length, total: items.length });
  }
  return { updated, unchanged, failures, folderAnnotation };
}
