import { useCallback, useEffect, useRef, useState } from "react";
import {
  getAnnotation,
  publishAnnotation,
  saveAnnotation,
  searchAnnotationEntities,
  type AnnotationEntitySearch,
  type AnnotationPayload,
  type AnnotationResponse,
  type AnnotationTarget,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";
import { copyDefaults, copyFolderDefaults, type CopyMode } from "./copyDefaults";
import { EntityList, RelationList } from "./EditorLists";
import { hasIncompleteRelation } from "./model";
import { actionClass } from "./styles";

const emptyAnnotation: AnnotationPayload = { entities: [], relations: [] };

export function AnnotationPanel({
  groupId,
  target,
  onClose,
  closeDisabled,
  onDirtyChange,
  onBusyChange,
}: Readonly<{
  groupId: string;
  target: AnnotationTarget;
  onClose: () => void;
  closeDisabled: boolean;
  onDirtyChange: (dirty: boolean) => void;
  onBusyChange: (busy: boolean) => void;
}>) {
  const load = useCallback(
    (signal: AbortSignal) => getAnnotation(groupId, target, signal),
    [groupId, target],
  );
  const result = useApiData(load);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, []);

  return (
    <aside
      aria-labelledby="annotation-heading"
      className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 sm:p-5"
    >
      <header className="mb-4 flex items-start justify-between gap-3 border-b border-slate-200 pb-4">
        <div className="min-w-0">
          <h2
            className="wrap-anywhere text-lg font-semibold"
            id="annotation-heading"
            ref={heading}
            tabIndex={-1}
          >
            {target.kind === "team" ? "Team defaults" : target.name}
          </h2>
          {target.kind !== "team" && (
            <p className="mt-1 wrap-anywhere text-sm text-slate-600">{target.path}</p>
          )}
        </div>
        <button type="button" className={actionClass} disabled={closeDisabled} onClick={onClose}>
          Close editor
        </button>
      </header>
      {result.status === "loading" && (
        <output className="block text-sm">Loading annotation…</output>
      )}
      {result.status === "error" && <RequestError {...result} />}
      {result.status === "ready" && (
        <AnnotationForm
          groupId={groupId}
          target={target}
          initial={result.data}
          onDirtyChange={onDirtyChange}
          onBusyChange={onBusyChange}
        />
      )}
    </aside>
  );
}

type EditorOperation =
  | { kind: "saving" }
  | { kind: "publishing" }
  | { kind: "copying"; message: string }
  | { kind: "notice" | "error"; message: string; failures?: { path: string; message: string }[] };

function AnnotationForm({
  groupId,
  target,
  initial,
  onDirtyChange,
  onBusyChange,
}: Readonly<{
  groupId: string;
  target: AnnotationTarget;
  initial: AnnotationResponse | null;
  onDirtyChange: (dirty: boolean) => void;
  onBusyChange: (busy: boolean) => void;
}>) {
  const [saved, setSaved] = useState(initial);
  const [draft, setDraft] = useState(initial?.payload ?? emptyAnnotation);
  const [operation, setOperation] = useState<EditorOperation>();
  const [revision, setRevision] = useState(0);
  const active = useRef<AbortController | null>(null);
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved?.payload ?? emptyAnnotation);
  const searchEntities = useCallback<AnnotationEntitySearch>(
    (kind, term, signal) => searchAnnotationEntities(groupId, kind, term, signal),
    [groupId],
  );
  const incompleteRelation = hasIncompleteRelation(draft.relations, draft.entities);
  const busy =
    operation?.kind === "saving" ||
    operation?.kind === "copying" ||
    operation?.kind === "publishing";
  const folderCopyBlocked = target.kind === "folder" && dirty;
  const copyScope =
    target.kind === "folder"
      ? "Applies to this folder and all descendants after confirmation."
      : "Applies to this file’s draft.";

  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);
  useEffect(() => () => active.current?.abort(), []);

  function startOperation(state: EditorOperation) {
    const controller = new AbortController();
    active.current = controller;
    setOperation(state);
    onBusyChange(true);
    return controller;
  }

  function finishOperation(controller: AbortController) {
    if (active.current !== controller) return;
    active.current = null;
    if (!controller.signal.aborted) onBusyChange(false);
  }

  async function save() {
    if (!dirty || incompleteRelation || active.current) return;
    const controller = startOperation({ kind: "saving" });
    try {
      const updated = await saveAnnotation(groupId, target, draft, controller.signal);
      if (controller.signal.aborted) return;
      setSaved(updated);
      setDraft(updated.payload);
      setOperation({ kind: "notice", message: "Annotation saved." });
    } catch (error) {
      if (!controller.signal.aborted)
        setOperation({
          kind: "error",
          message: getErrorMessage(error, "Could not save this annotation."),
        });
    } finally {
      finishOperation(controller);
    }
  }

  async function publish() {
    if (target.kind !== "file" || !saved || dirty || active.current) return;
    const controller = startOperation({ kind: "publishing" });
    try {
      await publishAnnotation(groupId, target, saved.edited_at, controller.signal);
      if (!controller.signal.aborted)
        setOperation({ kind: "notice", message: "Published to TypeDB." });
    } catch (error) {
      if (!controller.signal.aborted)
        setOperation({
          kind: "error",
          message: getErrorMessage(error, "Could not publish this annotation."),
        });
    } finally {
      finishOperation(controller);
    }
  }

  async function applyDefaults(mode: CopyMode) {
    if (target.kind === "team" || active.current || folderCopyBlocked) return;
    const confirmation = getCopyConfirmation(target, mode, dirty);
    if (confirmation && !window.confirm(confirmation)) return;

    const controller = startOperation({ kind: "copying", message: "Loading team defaults…" });
    try {
      const defaults = await getAnnotation(groupId, { kind: "team" }, controller.signal);
      if (controller.signal.aborted) return;
      if (!defaults) {
        setOperation({ kind: "notice", message: "This team has no saved defaults." });
        return;
      }
      if (target.kind === "file") {
        const copied = copyDefaults(draft, defaults.payload, mode);
        setDraft(copied);
        setRevision((value) => value + 1);
        const changed = JSON.stringify(copied) !== JSON.stringify(draft);
        setOperation({
          kind: "notice",
          message: changed
            ? "Defaults copied into the draft. Save to apply them."
            : "The defaults made no changes.",
        });
        return;
      }

      setOperation({ kind: "copying", message: "Finding descendants…" });
      const result = await copyFolderDefaults(
        groupId,
        target,
        defaults.payload,
        mode,
        controller.signal,
        ({ processed, total }) => {
          setOperation({
            kind: "copying",
            message: `Applying defaults · ${processed} of ${total} items checked`,
          });
        },
      );
      if (controller.signal.aborted) return;
      if (result.folderAnnotation !== undefined) {
        setSaved(result.folderAnnotation);
        setDraft(result.folderAnnotation?.payload ?? emptyAnnotation);
        setRevision((value) => value + 1);
      }
      setOperation({
        kind: result.failures.length > 0 ? "error" : "notice",
        message: `${result.updated} updated, ${result.unchanged} unchanged, ${result.failures.length} failed.`,
        failures: result.failures,
      });
    } catch (error) {
      if (!controller.signal.aborted)
        setOperation({
          kind: "error",
          message: getErrorMessage(error, "Could not copy team defaults."),
        });
    } finally {
      finishOperation(controller);
    }
  }

  function updateDraft(payload: AnnotationPayload) {
    setDraft(payload);
    setOperation(undefined);
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      {target.kind !== "team" && (
        <section aria-label="Copy team defaults" className="rounded-lg bg-slate-50 p-3">
          <h3 className="mb-2 text-sm font-semibold">Copy team defaults</h3>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className={actionClass}
              disabled={busy || folderCopyBlocked}
              onClick={() => void applyDefaults("fill")}
            >
              Fill empty sections
            </button>
            <button
              type="button"
              className={actionClass}
              disabled={busy || folderCopyBlocked}
              onClick={() => void applyDefaults("replace")}
            >
              Replace all values
            </button>
          </div>
          <p className="mt-2 text-xs text-slate-600">
            {folderCopyBlocked
              ? "Save your edits before copying to this folder and its descendants."
              : copyScope}
          </p>
          {operation?.kind === "copying" && (
            <output className="block mt-2 text-sm text-slate-700">{operation.message}</output>
          )}
        </section>
      )}
      <fieldset disabled={busy} className="min-w-0 space-y-4">
        <EntityList
          key={`entities-${revision}`}
          searchEntities={searchEntities}
          entities={draft.entities}
          singleLocalDocument={target.kind === "file"}
          onChange={(entities) => updateDraft({ ...draft, entities })}
        />
        <RelationList
          key={`relations-${revision}`}
          searchEntities={searchEntities}
          payload={draft}
          onChange={updateDraft}
        />
      </fieldset>
      <footer className="space-y-2 border-t border-slate-200 pt-4">
        {incompleteRelation && (
          <output className="block text-sm text-red-800">
            Choose an entity for every relation role before saving.
          </output>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={busy || !dirty || incompleteRelation}
            className="cursor-pointer rounded-lg bg-sky-800 px-3 py-2 text-sm font-semibold text-white hover:bg-sky-900 disabled:cursor-default disabled:bg-slate-400"
          >
            {operation?.kind === "saving" ? "Saving…" : "Save annotation"}
          </button>
          {target.kind === "file" && (
            <button
              type="button"
              className={actionClass}
              disabled={busy || dirty || !saved}
              onClick={() => void publish()}
            >
              {operation?.kind === "publishing" ? "Publishing…" : "Publish to TypeDB"}
            </button>
          )}
          {dirty && <span className="text-sm text-slate-700">Unsaved changes</span>}
          {saved && (
            <span className="text-xs text-slate-600">
              Saved {new Date(saved.edited_at).toLocaleString()}
            </span>
          )}
        </div>
        {operation &&
          operation.kind !== "copying" &&
          "message" in operation &&
          (operation.kind === "error" ? (
            <p className="text-sm text-red-800" role="alert">
              {operation.message}
            </p>
          ) : (
            <output className="block text-sm text-slate-700">{operation.message}</output>
          ))}
        {operation &&
          "failures" in operation &&
          operation.failures &&
          operation.failures.length > 0 && (
            <details className="text-sm">
              <summary className="cursor-pointer font-medium">
                Items that could not be updated
              </summary>
              <ul className="list-disc space-y-1 pl-5">
                {operation.failures.map(({ path, message }) => (
                  <li key={path} className="wrap-anywhere">
                    {path} · {message}
                  </li>
                ))}
              </ul>
            </details>
          )}
      </footer>
    </form>
  );
}

function getErrorMessage(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback;
}

function getCopyConfirmation(
  target: Exclude<AnnotationTarget, { kind: "team" }>,
  mode: CopyMode,
  dirty: boolean,
) {
  if (target.kind === "folder") {
    const destination = `${target.name} and all its descendants`;
    const question =
      mode === "fill"
        ? `Fill empty annotation sections on ${destination}?`
        : `Replace annotations on ${destination} with the team defaults?`;
    return `${question} Changes are saved as each item is updated.`;
  }
  return dirty && mode === "replace"
    ? "Replace the unsaved values in this file’s draft?"
    : undefined;
}
