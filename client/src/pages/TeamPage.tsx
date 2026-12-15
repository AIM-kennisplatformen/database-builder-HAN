import { useEffect, useRef, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import { DocumentDefaultsEditor } from "../annotations/DocumentDefaultsEditor";
import { AnnotationPanel } from "../annotations/AnnotationPanel";
import {
  fileDraftKey,
  readFileDrafts,
  saveFileDrafts,
  useBrowserDrafts,
  type AnnotationFile,
  type FileDraft,
} from "../annotations/browserDrafts";
import { actionClass } from "../annotations/styles";
import type { AnnotationTarget, GroupDrives } from "../api/client";
import type { DriveTreeEntry } from "../components/DriveTree";
import { TeamIngestion } from "../ingestion/TeamIngestion";

export default function TeamPage() {
  const groups = useOutletContext<GroupDrives[]>();
  const { groupId } = useParams();
  const group = groups.find((candidate) => candidate.group_id === groupId);

  return (
    <>
      <Link className="mb-4 inline-block text-sm text-sky-800 hover:underline" to="/">
        Back to teams
      </Link>
      {group ? (
        <TeamWorkspace key={group.group_id} group={group} />
      ) : (
        <p>This team is unavailable.</p>
      )}
    </>
  );
}

type WorkspaceTarget =
  | AnnotationTarget
  | {
      kind: "document-defaults";
      driveId: string;
      itemId?: string;
      name: string;
    };

function getTargetKey(target: WorkspaceTarget) {
  if (target.kind === "team") return "team";
  return JSON.stringify([target.kind, target.driveId, target.itemId]);
}

function TeamWorkspace({ group }: Readonly<{ group: GroupDrives }>) {
  const groupId = group.group_id;
  const cache = useBrowserDrafts((storage) => readFileDrafts(groupId, storage));
  const [target, setTarget] = useState<WorkspaceTarget>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [panelVersion, setPanelVersion] = useState(0);
  const [batch, setBatch] = useState<{
    saved: number;
    total: number;
    running: boolean;
  }>();
  const [excludedDraftKeys, setExcludedDraftKeys] = useState<Set<string>>(() => new Set());
  const [draftErrors, setDraftErrors] = useState<Record<string, string>>({});
  const activeBatch = useRef<AbortController>(null);
  const trigger = useRef<HTMLElement>(null);
  const locked = busy || batch?.running === true;
  const cachedFiles = Object.entries(cache.drafts);
  const selectedDrafts = cachedFiles.filter(([key]) => !excludedDraftKeys.has(key));
  const batchSaveLabel =
    selectedDrafts.length === cachedFiles.length
      ? "Save all document drafts"
      : `Save selected drafts (${selectedDrafts.length})`;
  const drives = group.drives.flatMap(({ drive_id, name }) =>
    name === null ? [] : [{ drive_id, name }],
  );

  function changeTarget(next?: WorkspaceTarget, element?: HTMLElement) {
    if (next && target && getTargetKey(next) === getTargetKey(target)) return true;
    if (locked || (dirty && !window.confirm("Discard unsaved template changes?"))) return false;
    if (next && element) trigger.current = element;
    if (!next) trigger.current?.focus();
    setDirty(false);
    setTarget(next);
    return true;
  }

  useEffect(() => () => activeBatch.current?.abort(), []);

  function getDraft(file: AnnotationFile) {
    return cache.drafts[fileDraftKey(groupId, file)];
  }

  function cacheDraft(file: AnnotationFile, draft: FileDraft | null) {
    const key = fileDraftKey(groupId, file);
    cache.write(key, draft);
    if (!draft) {
      setExcludedDraftKeys((previous) => {
        const next = new Set(previous);
        next.delete(key);
        return next;
      });
      setDraftErrors((previous) => {
        const next = { ...previous };
        delete next[key];
        return next;
      });
    }
  }

  async function saveDrafts() {
    if (locked || activeBatch.current || selectedDrafts.length === 0) return;
    const controller = new AbortController();
    activeBatch.current = controller;
    const drafts = selectedDrafts.map(([, draft]) => draft);
    setBatch({ saved: 0, total: drafts.length, running: true });
    try {
      const result = await saveFileDrafts(groupId, drafts, controller.signal, (draft) => {
        cacheDraft(draft.target, null);
        if (target && getTargetKey(draft.target) === getTargetKey(target)) {
          setPanelVersion((version) => version + 1);
        }
      });
      setDraftErrors((previous) => ({ ...previous, ...result.errors }));
      setBatch({ saved: result.saved, total: drafts.length, running: false });
    } catch (error) {
      if (!controller.signal.aborted) throw error;
    } finally {
      activeBatch.current = null;
    }
  }

  function openSelectedFile(entry: DriveTreeEntry, input: HTMLInputElement) {
    if (entry.kind !== "file" || !entry.itemId) return true;
    return changeTarget({ ...entry, itemId: entry.itemId }, input);
  }

  function renderEditorAction({ driveId, itemId, kind, name, path }: DriveTreeEntry) {
    if (!itemId) {
      const defaults = { kind: "document-defaults", driveId, name } as const;
      return (
        <button
          type="button"
          className="cursor-pointer rounded border border-slate-300 px-2 py-0.5 text-xs font-medium text-sky-900 hover:bg-sky-50 disabled:opacity-50"
          disabled={locked}
          aria-label={`Edit document defaults for ${name}`}
          aria-pressed={
            target?.kind === "document-defaults" && getTargetKey(target) === getTargetKey(defaults)
          }
          onClick={(event) => changeTarget(defaults, event.currentTarget)}
        >
          Defaults
        </button>
      );
    }
    const item = { driveId, itemId, kind, name, path };
    const selected = target !== undefined && getTargetKey(target) === getTargetKey(item);
    const key = fileDraftKey(groupId, { ...item, kind: "file" });
    const draft = kind === "file" && key in cache.drafts;
    const failure = draftErrors[key];
    return (
      <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
        {draft && (
          <span className={failure ? "text-xs text-red-800" : "text-xs text-slate-600"}>
            {failure ? "Save failed" : "Draft"}
          </span>
        )}
        <button
          type="button"
          className="cursor-pointer rounded border border-slate-300 px-2 py-0.5 text-xs font-medium text-sky-900 hover:bg-sky-50 aria-pressed:border-sky-700 aria-pressed:bg-sky-100 disabled:cursor-default disabled:opacity-50"
          aria-label={`Edit annotation for ${path}`}
          aria-pressed={selected}
          disabled={locked}
          onClick={(event) => changeTarget(item, event.currentTarget)}
        >
          Edit
        </button>
      </div>
    );
  }

  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{group.group_name ?? group.group_id}</h1>
        <button
          type="button"
          className={actionClass}
          disabled={locked}
          aria-pressed={target?.kind === "team"}
          onClick={(event) => changeTarget({ kind: "team" }, event.currentTarget)}
        >
          Edit team defaults
        </button>
      </div>
      {(cachedFiles.length > 0 || batch || cache.error) && (
        <section
          aria-label="Browser drafts"
          className="mb-5 space-y-3 rounded-lg border border-slate-200 bg-white p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-sm font-semibold">Browser drafts · {cachedFiles.length}</h2>
            <button
              type="button"
              className={actionClass}
              disabled={locked || selectedDrafts.length === 0}
              onClick={() => void saveDrafts()}
            >
              {batch?.running ? "Saving annotations…" : batchSaveLabel}
            </button>
          </div>
          {cache.error && (
            <p role="alert" className="text-sm text-red-800">
              Browser storage is unavailable or full. Keep this page open until you save your
              drafts.
            </p>
          )}
          {batch && !batch.running && (
            <output className="block text-sm">
              {batch.saved} of {batch.total} annotations saved to TypeDB.
            </output>
          )}
          {cachedFiles.length > 0 && (
            <ul className="space-y-1">
              {cachedFiles.map(([key, { target: file }]) => (
                <li
                  key={key}
                  className="grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-2 text-sm"
                >
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4 accent-sky-800"
                    aria-label={`Include ${file.path} in batch save`}
                    checked={!excludedDraftKeys.has(key)}
                    disabled={locked}
                    onChange={(event) => {
                      const included = event.currentTarget.checked;
                      setExcludedDraftKeys((previous) => {
                        const next = new Set(previous);
                        if (included) next.delete(key);
                        else next.add(key);
                        return next;
                      });
                    }}
                  />
                  <button
                    type="button"
                    className="wrap-anywhere text-left text-sky-800 underline disabled:opacity-50"
                    disabled={locked}
                    onClick={(event) => changeTarget(file, event.currentTarget)}
                  >
                    {file.path}
                  </button>
                  {draftErrors[key] && (
                    <div className="col-start-2 text-red-800">{draftErrors[key]}</div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
      <div
        className={
          target ? "grid items-start gap-5 lg:grid-cols-[minmax(0,4fr)_minmax(0,5fr)]" : undefined
        }
      >
        <div className="min-w-0">
          <TeamIngestion
            groupId={group.group_id}
            drives={drives}
            renderAnnotationAction={renderEditorAction}
            onFileSelected={openSelectedFile}
            hasUnsavedAnnotation={dirty || locked || (cache.error && cachedFiles.length > 0)}
          />
        </div>
        {target?.kind === "document-defaults" && (
          <DocumentDefaultsEditor
            key={getTargetKey(target)}
            groupId={groupId}
            target={target}
            onClose={() => changeTarget()}
            busy={locked}
            onBusyChange={setBusy}
            onDirtyChange={setDirty}
          />
        )}
        {target && target.kind !== "document-defaults" && (
          <AnnotationPanel
            key={JSON.stringify([getTargetKey(target), panelVersion])}
            groupId={group.group_id}
            target={target}
            onClose={() => changeTarget()}
            onOpenDocumentDefaults={
              target.kind === "folder"
                ? () =>
                    changeTarget({
                      kind: "document-defaults",
                      driveId: target.driveId,
                      itemId: target.itemId,
                      name: target.path,
                    })
                : undefined
            }
            closeDisabled={locked}
            onDirtyChange={setDirty}
            onBusyChange={setBusy}
            fileDraft={target.kind === "file" ? getDraft({ ...target, kind: "file" }) : undefined}
            getFileDraft={getDraft}
            onCacheFileDraft={cacheDraft}
            onFileSaveError={(message) => {
              if (target.kind !== "file") return;
              const key = fileDraftKey(groupId, { ...target, kind: "file" });
              setDraftErrors((previous) => ({ ...previous, [key]: message }));
            }}
            onFileDraftChange={(draft) => {
              if (target.kind === "file") cacheDraft({ ...target, kind: "file" }, draft);
            }}
          />
        )}
      </div>
    </>
  );
}
