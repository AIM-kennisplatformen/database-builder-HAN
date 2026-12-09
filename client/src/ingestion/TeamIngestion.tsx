import { useEffect, useRef, useState, type ReactNode } from "react";
import { useBlocker } from "react-router-dom";
import { ingestDocuments } from "../api/ingestion";
import { DriveTree, type DriveTreeEntry } from "../components/DriveTree";
import { IngestionDialog } from "../components/IngestionDialog";
import {
  buildIngestionRequest,
  getSelection,
  isSupportedIngestionFile,
  resolveSelection,
  updateSelection,
  type SelectedDriveFiles,
  type SelectionRule,
} from "./selection";

type Drive = { drive_id: string; name: string };
type FileFailure = { driveId: string; path: string };
type Progress = {
  operationId?: string;
  file?: string;
  processed: number;
  total: number;
  failures: FileFailure[];
};
type State =
  | { status: "idle" | "preparing" }
  | { status: "review"; selection: SelectedDriveFiles[] }
  | { status: "running"; progress: Progress }
  | {
      status: "complete";
      progress: Progress;
      succeeded: number;
      failed: number;
      skipped: string[];
    }
  | { status: "error" | "cancelled"; message: string; progress?: Progress };

export function TeamIngestion({
  groupId,
  drives,
  renderAnnotationAction,
  onFileSelected,
  hasUnsavedAnnotation = false,
}: {
  groupId: string;
  drives: Drive[];
  renderAnnotationAction?: (entry: DriveTreeEntry) => ReactNode;
  onFileSelected?: (entry: DriveTreeEntry, input: HTMLInputElement) => boolean;
  hasUnsavedAnnotation?: boolean;
}) {
  const [rules, setRules] = useState<SelectionRule[]>([]);
  const [state, setState] = useState<State>({ status: "idle" });
  const active = useRef<AbortController | null>(null);
  const running = state.status === "running";
  const shouldBlockNavigation = running || hasUnsavedAnnotation;
  const blocker = useBlocker(shouldBlockNavigation);
  const locked = running || state.status === "preparing" || state.status === "review";

  useEffect(() => () => active.current?.abort(), []);

  useEffect(() => {
    if (!shouldBlockNavigation) return;
    function warnBeforeLeaving(event: BeforeUnloadEvent) {
      event.preventDefault();
    }
    window.addEventListener("beforeunload", warnBeforeLeaving);
    return () => window.removeEventListener("beforeunload", warnBeforeLeaving);
  }, [shouldBlockNavigation]);

  async function reviewSelection() {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setState({ status: "preparing" });
    try {
      const selection = await resolveSelection(groupId, rules, controller.signal);
      controller.signal.throwIfAborted();
      if (selection.length === 0) {
        setState({ status: "error", message: "The selection contains no supported files." });
      } else {
        setState({ status: "review", selection });
      }
    } catch (error) {
      setState({
        status: controller.signal.aborted ? "cancelled" : "error",
        message: controller.signal.aborted
          ? "File selection was cancelled."
          : error instanceof Error
            ? error.message
            : "Could not resolve the selected folders.",
      });
    } finally {
      active.current = null;
    }
  }

  async function startIngestion(selection: SelectedDriveFiles[]) {
    if (active.current) return;
    const body = buildIngestionRequest(selection);
    const controller = new AbortController();
    active.current = controller;
    let progress: Progress = { processed: 0, total: 0, failures: [] };
    setState({ status: "running", progress });
    try {
      for await (const event of ingestDocuments(groupId, body, controller.signal)) {
        controller.signal.throwIfAborted();
        if (event.type === "complete") {
          setState({
            status: "complete",
            progress: { ...progress, operationId: event.operationId },
            succeeded: event.succeeded,
            failed: event.failed,
            skipped: event.skippedDriveIds,
          });
          return;
        }
        if (event.type === "started") {
          progress = { ...progress, operationId: event.operationId };
        } else {
          progress = {
            ...progress,
            file: event.file,
            processed: event.processed,
            total: event.total,
            failures:
              event.type === "failed"
                ? [...progress.failures, { driveId: event.driveId, path: event.file }]
                : progress.failures,
          };
        }
        setState({ status: "running", progress });
      }
    } catch (error) {
      setState({
        status: controller.signal.aborted ? "cancelled" : "error",
        progress,
        message: controller.signal.aborted
          ? "Ingestion was cancelled in this browser. Published results may still be available."
          : error instanceof Error
            ? error.message
            : "Ingestion failed.",
      });
    } finally {
      active.current = null;
    }
  }

  function renderSelection(entry: DriveTreeEntry) {
    const { selected, mixed } = getSelection(rules, entry);
    const supported = entry.kind === "folder" || isSupportedIngestionFile(entry.name);
    return (
      <input
        ref={(input) => {
          if (input) input.indeterminate = mixed;
        }}
        type="checkbox"
        aria-label={`Select ${entry.path || entry.name}`}
        checked={supported && selected}
        disabled={locked || !supported}
        title={supported ? undefined : "Unsupported file type"}
        className="size-4 shrink-0 align-middle accent-sky-800 enabled:cursor-pointer disabled:opacity-50"
        onChange={(event) => {
          const input = event.currentTarget;
          if (input.checked && entry.kind === "file" && onFileSelected?.(entry, input) === false)
            return;
          const change = { ...entry, selected: input.checked };
          setRules((previous) => updateSelection(previous, change));
        }}
      />
    );
  }

  function driveName(driveId: string) {
    return drives.find((drive) => drive.drive_id === driveId)?.name ?? driveId;
  }

  const progress = "progress" in state ? state.progress : undefined;

  return (
    <>
      <section aria-label="Document ingestion" className="mb-4" hidden={drives.length === 0}>
        <div className="flex flex-wrap gap-2">
          <button
            className="cursor-pointer rounded-lg bg-sky-800 px-3 py-2 text-sm font-semibold text-white hover:bg-sky-900 disabled:cursor-default disabled:bg-slate-400"
            disabled={locked || !rules.some((rule) => rule.selected)}
            onClick={() => void reviewSelection()}
            type="button"
          >
            Review ingestion
          </button>
          {(state.status === "preparing" || running) && (
            <button
              className="cursor-pointer rounded-lg border border-slate-300 px-3 py-2 text-sm hover:bg-white"
              onClick={() => active.current?.abort()}
              type="button"
            >
              Cancel
            </button>
          )}
        </div>
        <div aria-live="polite" className="mt-2 text-sm text-slate-700">
          {state.status === "preparing" && <p>Resolving selected files…</p>}
          {state.status === "running" && (
            <p>
              {state.progress.file
                ? `${state.progress.processed} of ${state.progress.total} processed · ${state.progress.file}`
                : "Waiting for ingestion progress…"}
            </p>
          )}
          {state.status === "complete" && (
            <p>
              Ingestion complete. {state.succeeded} succeeded, {state.failed} failed.
              {state.skipped.length > 0 &&
                ` Skipped drives: ${state.skipped.map(driveName).join(", ")}.`}
            </p>
          )}
          {(state.status === "error" || state.status === "cancelled") && <p>{state.message}</p>}
          {progress?.operationId && <p>Operation ID: {progress.operationId}</p>}
        </div>
        {progress && progress.failures.length > 0 && (
          <details className="mt-2 text-sm">
            <summary className="cursor-pointer">
              Files that failed ({progress.failures.length})
            </summary>
            <ul className="list-disc pl-6">
              {progress.failures.map(({ driveId, path }) => (
                <li key={JSON.stringify([driveId, path])}>
                  {driveName(driveId)} / {path}
                </li>
              ))}
            </ul>
          </details>
        )}
      </section>

      {drives.length === 0 ? (
        <p>No named drives are available for this team.</p>
      ) : (
        <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white px-2">
          {drives.map((drive) => (
            <li key={drive.drive_id}>
              <DriveTree
                groupId={groupId}
                driveId={drive.drive_id}
                name={drive.name}
                renderAction={renderSelection}
                renderEndAction={renderAnnotationAction}
              />
            </li>
          ))}
        </ul>
      )}

      {state.status === "review" && (
        <IngestionDialog
          title="Confirm ingestion"
          confirmLabel="Start ingestion"
          cancelLabel="Back to selection"
          onConfirm={() => void startIngestion(state.selection)}
          onCancel={() => setState({ status: "idle" })}
        >
          <p>
            Submit {state.selection.reduce((total, drive) => total + drive.paths.length, 0)} files
            for ingestion. Unchanged files are included.
          </p>
          <ul className="mt-3 max-h-60 space-y-3 overflow-y-auto rounded-lg bg-slate-50 p-3 text-sm">
            {state.selection.map(({ driveId, paths }) => (
              <li key={driveId}>
                <p className="font-semibold">{driveName(driveId)}</p>
                <ul className="list-disc pl-4">
                  {paths.map((path) => (
                    <li className="wrap-anywhere" key={path}>
                      {path}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </IngestionDialog>
      )}

      {blocker.state === "blocked" && (
        <IngestionDialog
          title="Leave this team?"
          confirmLabel="Leave page"
          cancelLabel="Stay on page"
          onConfirm={() => {
            active.current?.abort();
            blocker.proceed();
          }}
          onCancel={blocker.reset}
        >
          {running && (
            <p>
              Leaving this page can interrupt ingestion. Results already published remain available.
            </p>
          )}
          {hasUnsavedAnnotation && <p>Unsaved annotation changes may be lost.</p>}
        </IngestionDialog>
      )}
    </>
  );
}
