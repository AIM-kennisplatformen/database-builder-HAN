import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  deleteAnnotation,
  getAnnotation,
  saveAnnotation,
  searchAnnotationEntities,
  resolveAnnotationEntity,
  type AnnotationEntitySearch,
  type AnnotationPayload,
  type AnnotationResponse,
  type AnnotationTarget,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";
import { copyDefaults, copyFolderDefaults, type CopyMode } from "./copyDefaults";
import { getFileDocument, hasIncompleteRelation } from "./model";
import { includeFileDocument, type AnnotationFile, type FileDraft } from "./browserDrafts";
import { InheritedDefaults } from "./InheritedDefaults";
import { AnnotationEntities } from "./EditorLists";
import { AnnotationReferenceLabels, type ResolveEntityLabel } from "./ReferenceLabels";
import { ProjectLinkEditor } from "./ProjectLinkEditor";
import { actionClass } from "./styles";

const emptyAnnotation: AnnotationPayload = { entities: [], relations: [] };

export function AnnotationPanel({
  groupId,
  target,
  onClose,
  onOpenDocumentDefaults,
  closeDisabled,
  onDirtyChange,
  onBusyChange,
  fileDraft,
  onFileDraftChange,
  onFileSaveError,
  getFileDraft,
  onCacheFileDraft,
}: Readonly<{
  groupId: string;
  target: AnnotationTarget;
  onClose: () => void;
  onOpenDocumentDefaults?: () => void;
  closeDisabled: boolean;
  onDirtyChange: (dirty: boolean) => void;
  onBusyChange: (busy: boolean) => void;
  fileDraft?: FileDraft;
  onFileDraftChange: (draft: FileDraft | null) => void;
  onFileSaveError: (message: string) => void;
  getFileDraft: (file: AnnotationFile) => FileDraft | undefined;
  onCacheFileDraft: (file: AnnotationFile, draft: FileDraft) => void;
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
      <header className="sticky top-0 z-30 mb-4 flex items-start justify-between gap-3 border-b border-slate-200 bg-white py-2">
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
      {target.kind === "folder" && onOpenDocumentDefaults && (
        <button
          type="button"
          className={`${actionClass} mb-4`}
          disabled={closeDisabled}
          onClick={onOpenDocumentDefaults}
        >
          Edit document defaults
        </button>
      )}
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
          fileDraft={fileDraft}
          onFileDraftChange={onFileDraftChange}
          onFileSaveError={onFileSaveError}
          getFileDraft={getFileDraft}
          onCacheFileDraft={onCacheFileDraft}
          locked={closeDisabled}
        />
      )}
    </aside>
  );
}

type EditorOperation =
  | { kind: "saving" | "deleting" }
  | { kind: "copying"; message: string }
  | { kind: "notice" | "error"; message: string; failures?: { path: string; message: string }[] };

function AnnotationForm({
  groupId,
  target,
  initial,
  onDirtyChange,
  onBusyChange,
  fileDraft,
  onFileDraftChange,
  onFileSaveError,
  getFileDraft,
  onCacheFileDraft,
  locked,
}: Readonly<{
  groupId: string;
  target: AnnotationTarget;
  initial: AnnotationResponse | null;
  onDirtyChange: (dirty: boolean) => void;
  onBusyChange: (busy: boolean) => void;
  fileDraft?: FileDraft;
  onFileDraftChange: (draft: FileDraft | null) => void;
  onFileSaveError: (message: string) => void;
  getFileDraft: (file: AnnotationFile) => FileDraft | undefined;
  onCacheFileDraft: (file: AnnotationFile, draft: FileDraft) => void;
  locked: boolean;
}>) {
  const projectTarget = useMemo(
    () => (target.kind === "team" ? target : { ...target, kind: "file" as const }),
    [target],
  );
  const [projectDirty, setProjectDirty] = useState(false);
  const [projectBusy, setProjectBusy] = useState(false);
  const [saved, setSaved] = useState(initial);
  const [draft, setDraft] = useState(fileDraft?.payload ?? initial?.payload ?? emptyAnnotation);
  const [cachedRevision, setCachedRevision] = useState(fileDraft?.editedAt ?? null);
  const [operation, setOperation] = useState<EditorOperation>();
  const [revision, setRevision] = useState(0);
  const active = useRef<AbortController | null>(null);
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved?.payload ?? emptyAnnotation);
  const document = target.kind === "file" ? getFileDocument(draft.entities) : undefined;
  const needsDocument = document !== undefined && !draft.entities.includes(document);
  const searchEntities = useCallback<AnnotationEntitySearch>(
    (kind, term, signal) => searchAnnotationEntities(groupId, kind, term, signal),
    [groupId],
  );
  const resolveEntity = useCallback<ResolveEntityLabel>(
    (kind, id, signal) => resolveAnnotationEntity(groupId, kind, id, signal),
    [groupId],
  );
  const incompleteRelation = hasIncompleteRelation(draft.relations, draft.entities);
  const busy =
    locked ||
    projectBusy ||
    operation?.kind === "saving" ||
    operation?.kind === "deleting" ||
    operation?.kind === "copying";
  const folderCopyBlocked = target.kind === "folder" && dirty;
  const saveLabel = target.kind === "file" ? "Save annotation" : "Save template";
  const copyScope =
    target.kind === "folder"
      ? "Updates folder templates and stages descendant file drafts after confirmation."
      : "Applies to this file’s draft.";

  useEffect(() => {
    onDirtyChange(projectDirty || (target.kind !== "file" && dirty));
  }, [dirty, projectDirty, onDirtyChange, target.kind]);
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
    if ((!dirty && !needsDocument) || incompleteRelation || busy) return;
    const controller = startOperation({ kind: "saving" });
    const payload = target.kind === "file" ? includeFileDocument(draft) : draft;
    const editedAt = fileDraft ? cachedRevision : (saved?.edited_at ?? null);
    try {
      const updated = await saveAnnotation(groupId, target, payload, controller.signal, editedAt);
      if (controller.signal.aborted) return;
      setSaved(updated);
      setDraft(updated.payload);
      if (target.kind === "file") onFileDraftChange(null);
      setOperation({
        kind: "notice",
        message: target.kind === "file" ? "Annotation saved to TypeDB." : "Template saved.",
      });
    } catch (error) {
      if (!controller.signal.aborted) {
        const message = getErrorMessage(error, "Could not save this annotation.");
        if (target.kind === "file") {
          onFileDraftChange({ target: { ...target, kind: "file" }, payload, editedAt });
          onFileSaveError(message);
        }
        setOperation({ kind: "error", message });
      }
    } finally {
      finishOperation(controller);
    }
  }

  async function remove() {
    if (!saved || busy) return;
    const message =
      target.kind === "file"
        ? "Delete this annotation and withdraw its contribution from TypeDB? This browser draft will also be cleared."
        : "Delete this saved template?";
    if (!window.confirm(message)) return;
    const controller = startOperation({ kind: "deleting" });
    try {
      await deleteAnnotation(groupId, target, saved.edited_at, controller.signal);
      if (controller.signal.aborted) return;
      setSaved(null);
      setDraft(emptyAnnotation);
      setCachedRevision(null);
      setRevision((value) => value + 1);
      if (target.kind === "file") onFileDraftChange(null);
      setOperation({
        kind: "notice",
        message: target.kind === "file" ? "Annotation deleted." : "Template deleted.",
      });
    } catch (error) {
      if (!controller.signal.aborted) {
        setOperation({
          kind: "error",
          message: getErrorMessage(error, "Could not delete this annotation."),
        });
      }
    } finally {
      finishOperation(controller);
    }
  }

  async function applyDefaults(mode: CopyMode) {
    if (target.kind === "team" || busy || folderCopyBlocked) return;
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
        updateDraft(copied);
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
        { get: getFileDraft, stage: onCacheFileDraft },
      );
      if (controller.signal.aborted) return;
      if (result.folderAnnotation !== undefined) {
        setSaved(result.folderAnnotation);
        setDraft(result.folderAnnotation?.payload ?? emptyAnnotation);
        setRevision((value) => value + 1);
      }
      setOperation({
        kind: result.failures.length > 0 ? "error" : "notice",
        message: `${result.updated} folder templates updated, ${result.staged} file drafts staged, ${result.unchanged} unchanged, ${result.failures.length} failed.`,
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
    if (target.kind !== "file") return;
    if (JSON.stringify(payload) === JSON.stringify(saved?.payload ?? emptyAnnotation)) {
      onFileDraftChange(null);
      return;
    }
    const editedAt = fileDraft ? cachedRevision : (saved?.edited_at ?? null);
    setCachedRevision(editedAt);
    onFileDraftChange({ target: { ...target, kind: "file" }, payload, editedAt });
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      {target.kind !== "folder" && (
        <ProjectLinkEditor
          groupId={groupId}
          target={projectTarget}
          locked={busy}
          onDirtyChange={setProjectDirty}
          onBusyChange={(value) => {
            setProjectBusy(value);
            onBusyChange(value);
          }}
        />
      )}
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
        <AnnotationReferenceLabels payload={draft} resolve={resolveEntity}>
          <AnnotationEntities
            key={revision}
            searchEntities={searchEntities}
            payload={draft}
            file={target.kind === "file"}
            beforeRelations={
              target.kind === "file" && (
                <InheritedDefaults
                  groupId={groupId}
                  driveId={target.driveId}
                  itemId={target.itemId}
                  payload={draft}
                  resolveEntity={resolveEntity}
                  onCopy={(updated) => {
                    updateDraft(updated);
                  }}
                />
              )
            }
            onChange={updateDraft}
          />
        </AnnotationReferenceLabels>
      </fieldset>
      <footer className="sticky bottom-0 z-20 space-y-2 border-t border-slate-200 bg-white py-2">
        {incompleteRelation && (
          <output className="block text-sm text-red-800">
            Choose an entity for every relation role before saving.
          </output>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={busy || (!dirty && !needsDocument) || incompleteRelation}
            className="cursor-pointer rounded-lg bg-sky-800 px-3 py-2 text-sm font-semibold text-white hover:bg-sky-900 disabled:cursor-default disabled:bg-slate-400"
          >
            {operation?.kind === "saving" ? "Saving…" : saveLabel}
          </button>
          {saved && (
            <button
              type="button"
              className={actionClass}
              disabled={busy}
              onClick={() => void remove()}
            >
              {target.kind === "file" ? "Delete annotation" : "Delete template"}
            </button>
          )}
          {target.kind === "file" && fileDraft && (
            <button
              type="button"
              className={actionClass}
              disabled={busy}
              onClick={() => {
                if (!window.confirm("Discard this browser draft?")) return;
                updateDraft(saved?.payload ?? emptyAnnotation);
                setRevision((value) => value + 1);
              }}
            >
              Discard draft
            </button>
          )}
          {dirty && (
            <span className="text-sm text-slate-700">
              {target.kind === "file" ? "Browser draft" : "Unsaved changes"}
            </span>
          )}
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
    return `${question} Folder templates are saved and file changes become browser drafts.`;
  }
  return dirty && mode === "replace"
    ? "Replace the unsaved values in this file’s draft?"
    : undefined;
}
