import { useCallback, useEffect, useRef, useState } from "react";
import {
  getProjectAnnotation,
  saveProjectAnnotation,
  searchAnnotationEntities,
  resolveAnnotationEntity,
  type ProjectAnnotation,
  type ProjectAnnotationTarget,
  type ProjectFileMode,
  type AnnotationEntitySearch,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";
import { EntityPicker } from "./EntityPicker";
import { AnnotationReferenceLabels, useReferenceLabels } from "./ReferenceLabels";
import { actionClass, fieldClass } from "./styles";

type EditorProps = Readonly<{
  groupId: string;
  target: ProjectAnnotationTarget;
  locked: boolean;
  onDirtyChange: (dirty: boolean) => void;
  onBusyChange: (busy: boolean) => void;
}>;
export function ProjectLinkEditor(props: EditorProps) {
  const { groupId, target } = props;
  const load = useCallback(
    (signal: AbortSignal) => getProjectAnnotation(groupId, target, signal),
    [groupId, target],
  );
  const result = useApiData(load);
  return (
    <section aria-label="Project link" className="space-y-3 rounded-lg border border-slate-200 p-3">
      <h3 className="text-sm font-semibold">
        {target.kind === "team" ? "Default project" : "Project link"}
      </h3>
      {result.status === "loading" && (
        <output className="block text-sm">Loading project link…</output>
      )}
      {result.status === "error" && <RequestError {...result} />}
      {result.status === "ready" && <ProjectLinkForm {...props} initial={result.data} />}
    </section>
  );
}
function ProjectLinkForm({
  groupId,
  target,
  locked,
  onDirtyChange,
  onBusyChange,
  initial,
}: EditorProps & { initial: ProjectAnnotation | null }) {
  const [saved, setSaved] = useState(initial);
  const [mode, setMode] = useState<ProjectFileMode>(getMode(initial));
  const [projectId, setProjectId] = useState(initial?.project_id ?? null);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const active = useRef<AbortController | null>(null);
  const selectedProjectId = target.kind === "team" || mode === "override" ? projectId : null;
  const dirty =
    selectedProjectId !== (saved?.project_id ?? null) ||
    (target.kind === "file" && mode !== getMode(saved));
  const search = useCallback<AnnotationEntitySearch>(
    (kind, term, signal) => searchAnnotationEntities(groupId, kind, term, signal),
    [groupId],
  );
  const resolve = useCallback(
    (kind: Parameters<typeof resolveAnnotationEntity>[1], id: string, signal: AbortSignal) =>
      resolveAnnotationEntity(groupId, kind, id, signal),
    [groupId],
  );
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);
  useEffect(() => () => active.current?.abort(), []);
  async function save() {
    if (
      locked ||
      pending ||
      !dirty ||
      (target.kind === "file" && mode === "override" && !projectId)
    )
      return;
    const controller = new AbortController();
    active.current = controller;
    setPending(true);
    onBusyChange(true);
    setError("");
    setNotice("");
    try {
      const updated = await saveProjectAnnotation(
        groupId,
        target,
        mode,
        selectedProjectId,
        saved?.edited_at ?? null,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setSaved(updated);
      setProjectId(updated?.project_id ?? null);
      setMode(getMode(updated));
      setNotice("Project link saved.");
    } catch (reason) {
      if (!controller.signal.aborted)
        setError(reason instanceof Error ? reason.message : "Could not save the project link.");
    } finally {
      active.current = null;
      if (!controller.signal.aborted) {
        setPending(false);
        onBusyChange(false);
      }
    }
  }
  return (
    <div className="space-y-3">
      <fieldset
        disabled={locked || pending}
        className="min-w-0 space-y-3"
        onChange={() => setNotice("")}
      >
        {target.kind === "file" ? (
          <label className="block text-sm font-medium">
            <span>Project linking</span>
            <select
              className={fieldClass}
              value={mode}
              onChange={(event) => {
                const value = event.currentTarget.value;
                if (value === "inherit" || value === "override" || value === "exclude")
                  setMode(value);
              }}
            >
              <option value="inherit">Use team default</option>
              <option value="override">Choose another project</option>
              <option value="exclude">Exclude from project linking</option>
            </select>
          </label>
        ) : (
          <p className="text-sm text-slate-600">
            Link this team’s files to a project. Files can override or exclude this default.
          </p>
        )}
        {(target.kind === "team" || mode === "override") && (
          <AnnotationReferenceLabels
            payload={{
              entities: projectId
                ? [{ source: "graph", kind: "project", id: projectId, metadata: [] }]
                : [],
              relations: [],
            }}
            resolve={resolve}
          >
            {projectId && <ProjectSelection id={projectId} />}
            <EntityPicker
              kinds={["project"]}
              searchEntities={search}
              onPick={(choice) => {
                setProjectId(choice.id);
                setNotice("");
              }}
            />
            {target.kind === "team" && projectId && (
              <button type="button" className={actionClass} onClick={() => setProjectId(null)}>
                Clear default project
              </button>
            )}
          </AnnotationReferenceLabels>
        )}
        <button
          type="button"
          className={actionClass}
          disabled={!dirty || (target.kind === "file" && mode === "override" && !projectId)}
          onClick={() => void save()}
        >
          {pending ? "Saving project link…" : "Save project link"}
        </button>
      </fieldset>
      {dirty && <p className="text-sm text-slate-700">Unsaved project link changes</p>}
      {saved && (
        <p className="text-xs text-slate-600">
          Project link saved {new Date(saved.edited_at).toLocaleString()}
        </p>
      )}
      {notice && <output className="block text-sm">{notice}</output>}
      {error && (
        <p role="alert" className="text-sm text-red-800">
          {error}
        </p>
      )}
    </div>
  );
}
function getMode(saved: ProjectAnnotation | null): ProjectFileMode {
  return saved?.mode === "override" || saved?.mode === "exclude" ? saved.mode : "inherit";
}
function ProjectSelection({ id }: Readonly<{ id: string }>) {
  const { labelFor } = useReferenceLabels();
  return (
    <p className="wrap-anywhere text-sm">
      Selected project: {labelFor({ source: "graph", kind: "project", id })}{" "}
      <span className="text-xs text-slate-600">({id})</span>
    </p>
  );
}
