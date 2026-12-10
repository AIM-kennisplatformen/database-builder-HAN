import { IngestionDialog } from "../components/IngestionDialog";
import type { SelectedDriveFiles, SelectionRule } from "./selection";

export function IngestionReview({
  selection,
  excluded,
  driveName,
  onRemove,
  onConfirm,
  onCancel,
}: Readonly<{
  selection: SelectedDriveFiles[];
  excluded: SelectionRule[];
  driveName: (id: string) => string;
  onRemove: (id: string, path: string) => void;
  onConfirm: () => void;
  onCancel: () => void;
}>) {
  const count = selection.reduce((total, drive) => total + drive.paths.length, 0);

  const fileLabel = count === 1 ? "file" : "files";
  return (
    <IngestionDialog
      title="Confirm ingestion"
      confirmLabel="Start ingestion"
      confirmDisabled={count === 0}
      cancelLabel="Back to selection"
      onConfirm={onConfirm}
      onCancel={onCancel}
    >
      <p aria-live="polite">
        {count === 0
          ? "Select at least one file to start ingestion."
          : `Submit ${count} ${fileLabel} for ingestion. Unchanged files are included.`}
      </p>
      <div className="mt-3 max-h-[45dvh] space-y-3 overflow-y-auto rounded-lg bg-slate-50 p-3 text-sm">
        {selection.map(({ driveId, paths }) => (
          <section className="space-y-2" key={driveId}>
            <h3 className="wrap-anywhere font-semibold">{driveName(driveId)}</h3>
            {[...groupFilesByFolder(paths)].map(([folder, files]) => (
              <div className="pl-2" key={folder}>
                <h4 className="wrap-anywhere font-medium text-slate-700">
                  {folder || "Drive root"}
                </h4>
                <ul className="divide-y divide-slate-200">
                  {files.map(({ path, name }) => (
                    <li className="flex items-center justify-between gap-2 py-1" key={path}>
                      <span className="min-w-0 wrap-anywhere">{name}</span>
                      <button
                        type="button"
                        className="shrink-0 cursor-pointer rounded px-2 py-1 text-sky-900 hover:bg-sky-100"
                        aria-label={`Remove ${path} from ingestion`}
                        onClick={(event) => {
                          const items = [
                            ...event.currentTarget
                              .closest("dialog")!
                              .querySelectorAll<HTMLButtonElement>(
                                "[data-remove-file], [data-back-to-selection]",
                              ),
                          ];
                          const index = items.indexOf(event.currentTarget);
                          (items[index + 1] ?? items[index - 1])?.focus();
                          onRemove(driveId, path);
                        }}
                        data-remove-file
                      >
                        Remove
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </section>
        ))}
        {excluded.length > 0 && (
          <section aria-label="Excluded from ingestion">
            <h3 className="font-semibold">Excluded from ingestion</h3>
            <ul className="list-disc pl-4">
              {excluded.map(({ driveId, path, kind }) => (
                <li className="wrap-anywhere" key={JSON.stringify([driveId, path])}>
                  {driveName(driveId)}
                  {path && ` / ${path}`}
                  {kind === "folder" && " (folder)"}
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </IngestionDialog>
  );
}

function groupFilesByFolder(paths: string[]) {
  const groups = new Map<string, { path: string; name: string }[]>();
  for (const path of paths) {
    const slash = path.lastIndexOf("/");
    const folder = slash === -1 ? "" : path.slice(0, slash);
    const files = groups.get(folder) ?? [];
    files.push({ path, name: path.slice(slash + 1) });
    groups.set(folder, files);
  }
  return groups;
}
