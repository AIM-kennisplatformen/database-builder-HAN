import { listFolderChildren, type DocumentIngestRequest } from "../api/client";

type DriveEntry = {
  driveId: string;
  path: string;
  kind: "folder" | "file";
};

export type SelectionRule = DriveEntry & { selected: boolean };
export type SelectedDriveFiles = { driveId: string; paths: string[] };

export function isSupportedIngestionFile(name: string) {
  return /.+\.(docx|md|pdf|txt|xlsx)$/i.test(name);
}

function isWithinFolder(path: string, folder: string) {
  return path !== folder && (folder === "" || path.startsWith(`${folder}/`));
}

export function getSelection(rules: SelectionRule[], entry: DriveEntry) {
  let closest: SelectionRule | undefined;
  for (const rule of rules) {
    if (rule.driveId !== entry.driveId) continue;
    const matches =
      rule.path === entry.path || (rule.kind === "folder" && isWithinFolder(entry.path, rule.path));
    if (matches && (!closest || rule.path.length > closest.path.length)) closest = rule;
  }
  const selected = closest?.selected ?? false;
  const mixed =
    entry.kind === "folder" &&
    rules.some(
      (rule) =>
        rule.driveId === entry.driveId &&
        rule.selected !== selected &&
        isWithinFolder(rule.path, entry.path),
    );
  return { selected, mixed };
}

export function updateSelection(rules: SelectionRule[], change: SelectionRule) {
  const remaining = rules.filter(
    (rule) =>
      rule.driveId !== change.driveId ||
      (rule.path !== change.path &&
        (change.kind !== "folder" || !isWithinFolder(rule.path, change.path))),
  );
  return getSelection(remaining, change).selected === change.selected
    ? remaining
    : [...remaining, change];
}

export async function resolveSelection(
  groupId: string,
  rules: SelectionRule[],
  signal: AbortSignal,
): Promise<SelectedDriveFiles[]> {
  const filesByDrive = new Map<string, Set<string>>();

  async function collect(entry: DriveEntry): Promise<void> {
    signal.throwIfAborted();
    if (entry.kind === "file") {
      if (isSupportedIngestionFile(entry.path.split("/").at(-1) ?? "")) {
        const files = filesByDrive.get(entry.driveId) ?? new Set<string>();
        files.add(entry.path);
        filesByDrive.set(entry.driveId, files);
      }
      return;
    }

    const items = await listFolderChildren(groupId, entry.driveId, entry.path, signal);
    for (const item of items) {
      const child: DriveEntry = {
        driveId: entry.driveId,
        path: entry.path ? `${entry.path}/${item.name}` : item.name,
        kind: item.kind,
      };
      if (getSelection(rules, child).selected) await collect(child);
    }
  }

  for (const rule of rules) {
    if (!rule.selected) continue;
    const parentPath = rule.path.slice(0, Math.max(0, rule.path.lastIndexOf("/")));
    const inheritsSelection =
      rule.path !== "" &&
      getSelection(rules, { driveId: rule.driveId, path: parentPath, kind: "folder" }).selected;
    if (!inheritsSelection) await collect(rule);
  }

  return Array.from(filesByDrive, ([driveId, paths]) => ({ driveId, paths: [...paths] }));
}

export function buildIngestionRequest(drives: SelectedDriveFiles[]): DocumentIngestRequest {
  if (drives.length === 0 || drives.some(({ paths }) => paths.length === 0)) {
    throw new Error("Select at least one supported file to ingest.");
  }
  return { include: drives.map(({ driveId, paths }) => ({ drive_id: driveId, paths, depth: 1 })) };
}
