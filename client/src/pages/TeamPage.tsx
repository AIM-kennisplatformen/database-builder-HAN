import { useEffect, useRef, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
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

function getTargetKey(target: AnnotationTarget) {
  return target.kind === "team" ? "team" : JSON.stringify([target.driveId, target.itemId]);
}

function TeamWorkspace({ group }: Readonly<{ group: GroupDrives }>) {
  const groupId = group.group_id;
  const cache = useBrowserDrafts((storage) => readFileDrafts(groupId, storage));
  const [target, setTarget] = useState<AnnotationTarget>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [panelVersion, setPanelVersion] = useState(0);
  const [batch, setBatch] = useState<{
    saved: number;
    total: number;
    errors: Record<string, string>;
    running: boolean;
  }>();
  const activeBatch = useRef<AbortController>(null);
  const trigger = useRef<HTMLElement>(null);
  const locked = busy || batch?.running === true;
  const cachedFiles = Object.entries(cache.drafts);
  const drives = group.drives.flatMap(({ drive_id, name }) =>
    name === null ? [] : [{ drive_id, name }],
  );

  function changeTarget(next?: AnnotationTarget, element?: HTMLElement) {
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
    cache.write(fileDraftKey(groupId, file), draft);
  }

  async function saveDrafts() {
    if (locked || activeBatch.current || cachedFiles.length === 0) return;
    const controller = new AbortController();
    activeBatch.current = controller;
    const drafts = cachedFiles.map(([, draft]) => draft);
    setBatch({ saved: 0, total: drafts.length, errors: {}, running: true });
    try {
      const result = await saveFileDrafts(groupId, drafts, controller.signal, (draft) => {
        cacheDraft(draft.target, null);
        if (target && getTargetKey(draft.target) === getTargetKey(target)) {
          setPanelVersion((version) => version + 1);
        }
      });
      setBatch({ ...result, total: drafts.length, running: false });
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
    if (!itemId) return null;
    const item = { driveId, itemId, kind, name, path };
    const selected = target !== undefined && getTargetKey(target) === getTargetKey(item);
    return (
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
              disabled={locked || cachedFiles.length === 0}
              onClick={() => void saveDrafts()}
            >
              {batch?.running ? "Saving annotations…" : "Save all document drafts"}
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
                <li key={key} className="text-sm">
                  <button
                    type="button"
                    className="wrap-anywhere text-left text-sky-800 underline disabled:opacity-50"
                    disabled={locked}
                    onClick={(event) => changeTarget(file, event.currentTarget)}
                  >
                    {file.path}
                  </button>
                  {batch?.errors[key] && <div className="text-red-800">{batch.errors[key]}</div>}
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
        {target && (
          <AnnotationPanel
            key={JSON.stringify([getTargetKey(target), panelVersion])}
            groupId={group.group_id}
            target={target}
            onClose={() => changeTarget()}
            closeDisabled={locked}
            onDirtyChange={setDirty}
            onBusyChange={setBusy}
            fileDraft={target.kind === "file" ? getDraft({ ...target, kind: "file" }) : undefined}
            getFileDraft={getDraft}
            onCacheFileDraft={cacheDraft}
            onFileDraftChange={(draft) => {
              if (target.kind === "file") cacheDraft({ ...target, kind: "file" }, draft);
            }}
          />
        )}
      </div>
    </>
  );
}
