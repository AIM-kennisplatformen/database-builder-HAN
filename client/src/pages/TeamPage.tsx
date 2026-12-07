import { useRef, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";
import { AnnotationPanel } from "../annotations/AnnotationPanel";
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
  const [target, setTarget] = useState<AnnotationTarget>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const drives = group.drives.flatMap(({ drive_id, name }) =>
    name === null ? [] : [{ drive_id, name }],
  );

  function changeTarget(next?: AnnotationTarget, button?: HTMLButtonElement) {
    if (busy || (next && target && getTargetKey(next) === getTargetKey(target))) return;
    if (dirty && !window.confirm("Discard unsaved annotation changes?")) return;
    if (next && button) trigger.current = button;
    if (!next) trigger.current?.focus();
    setDirty(false);
    setTarget(next);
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
        disabled={busy}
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
          disabled={busy}
          aria-pressed={target?.kind === "team"}
          onClick={(event) => changeTarget({ kind: "team" }, event.currentTarget)}
        >
          Edit team defaults
        </button>
      </div>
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
            hasUnsavedAnnotation={dirty || busy}
          />
        </div>
        {target && (
          <AnnotationPanel
            key={getTargetKey(target)}
            groupId={group.group_id}
            target={target}
            onClose={() => changeTarget()}
            closeDisabled={busy}
            onDirtyChange={setDirty}
            onBusyChange={setBusy}
          />
        )}
      </div>
    </>
  );
}
