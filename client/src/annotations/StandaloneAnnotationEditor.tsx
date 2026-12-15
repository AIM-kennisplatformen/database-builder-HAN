import { useCallback, useEffect, useRef, useState } from "react";
import {
  deleteStandaloneAnnotation,
  getStandaloneAnnotation,
  saveStandaloneAnnotation,
  searchStandaloneEntities,
  resolveStandaloneEntity,
  type AnnotationPayload,
  type StandaloneAnnotation,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";
import type { StandaloneDraft } from "./browserDrafts";
import { AnnotationEntities } from "./EditorLists";
import { TextField } from "./Fields";
import { hasIncompleteRelation, type EntityKind, type RelationKind } from "./model";
import { AnnotationReferenceLabels } from "./ReferenceLabels";
import { actionClass } from "./styles";

const entityKinds: readonly EntityKind[] = ["project", "person", "topic"];
const relationKinds: readonly RelationKind[] = [
  "topic_assignment",
  "competency",
  "interest",
  "responsibility",
  "contact_channel",
  "project_participation",
  "project_management",
  "employment",
];
const emptyDraft: AnnotationPayload = { entities: [], relations: [] };

type EditorEvents = {
  onSaved: (record: StandaloneAnnotation) => void;
  onDeleted: () => void;
  onDraftChange: (draft: StandaloneDraft | null) => void;
  onBusyChange: (busy: boolean) => void;
};

export function StandaloneAnnotationEditor({
  id,
  onClose,
  busy,
  cached,
  isNew,
  ...events
}: Readonly<
  EditorEvents & {
    id: string;
    cached?: StandaloneDraft;
    isNew: boolean;
    onClose: () => void;
    busy: boolean;
  }
>) {
  const load = useCallback(
    (signal: AbortSignal) => (isNew ? Promise.resolve(null) : getStandaloneAnnotation(id, signal)),
    [id, isNew],
  );
  const result = useApiData(load);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, []);

  return (
    <aside
      aria-labelledby="workspace-editor"
      className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 sm:p-5"
    >
      <header className="sticky top-0 z-30 mb-4 flex items-start justify-between gap-3 border-b border-slate-200 bg-white py-2">
        <h2 id="workspace-editor" ref={heading} tabIndex={-1} className="text-lg font-semibold">
          {isNew ? "New annotation" : "Edit annotation"}
        </h2>
        <button type="button" className={actionClass} onClick={onClose} disabled={busy}>
          Close editor
        </button>
      </header>
      {result.status === "loading" && <output>Loading annotation…</output>}
      {result.status === "error" && <RequestError {...result} />}
      {result.status === "ready" && (
        <StandaloneAnnotationForm id={id} cached={cached} initial={result.data} {...events} />
      )}
    </aside>
  );
}

function StandaloneAnnotationForm({
  id,
  cached,
  initial,
  onSaved,
  onDeleted,
  onDraftChange,
  onBusyChange,
}: Readonly<
  EditorEvents & {
    id: string;
    cached?: StandaloneDraft;
    initial: StandaloneAnnotation | null;
  }
>) {
  const [saved, setSaved] = useState(initial);
  const [name, setName] = useState(cached?.name ?? initial?.name ?? "");
  const [draft, setDraft] = useState(cached?.payload ?? initial?.payload ?? emptyDraft);
  const [operation, setOperation] = useState<"saving" | "deleting">();
  const busy = operation !== undefined;
  const [editorVersion, setEditorVersion] = useState(0);
  const [message, setMessage] = useState<{ text: string; error: boolean }>();
  const active = useRef<AbortController | null>(null);
  const dirty =
    name !== (saved?.name ?? "") ||
    JSON.stringify(draft) !== JSON.stringify(saved?.payload ?? emptyDraft);
  const incomplete = hasIncompleteRelation(draft.relations, draft.entities);
  const canSave = dirty && name.trim() !== "" && !incomplete;

  useEffect(() => () => active.current?.abort(), []);

  function updateDraft(nextName: string, nextPayload: AnnotationPayload) {
    setName(nextName);
    setDraft(nextPayload);
    setMessage(undefined);
    const changed =
      nextName !== (saved?.name ?? "") ||
      JSON.stringify(nextPayload) !== JSON.stringify(saved?.payload ?? emptyDraft);
    onDraftChange(
      changed
        ? {
            id,
            name: nextName,
            payload: nextPayload,
            editedAt: cached ? cached.editedAt : (saved?.edited_at ?? null),
          }
        : null,
    );
  }

  function save() {
    if (!canSave) return;
    void write("saving", async (signal) => {
      const updated = await saveStandaloneAnnotation(
        id,
        name.trim(),
        draft,
        cached ? cached.editedAt : (saved?.edited_at ?? null),
        signal,
      );
      if (signal.aborted) return;
      setSaved(updated);
      setDraft(updated.payload);
      setName(updated.name);
      setMessage({ error: false, text: "Annotation saved to TypeDB." });
      onDraftChange(null);
      onSaved(updated);
    });
  }

  function remove() {
    if (
      !saved ||
      !window.confirm(
        "Delete this annotation and withdraw its contribution from TypeDB? This browser draft will also be cleared.",
      )
    )
      return;
    void write("deleting", async (signal) => {
      await deleteStandaloneAnnotation(id, saved.edited_at, signal);
      if (signal.aborted) return;
      onDraftChange(null);
      onDeleted();
    });
  }

  async function write(
    kind: "saving" | "deleting",
    request: (signal: AbortSignal) => Promise<void>,
  ) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setOperation(kind);
    onBusyChange(true);
    setMessage(undefined);
    try {
      await request(controller.signal);
    } catch (error) {
      if (!controller.signal.aborted)
        setMessage({
          error: true,
          text: error instanceof Error ? error.message : "The request failed.",
        });
    } finally {
      active.current = null;
      if (!controller.signal.aborted) {
        setOperation(undefined);
        onBusyChange(false);
      }
    }
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      <fieldset disabled={busy} className="min-w-0 space-y-4">
        <TextField
          label="Draft name"
          value={name}
          onChange={(value) => updateDraft(value, draft)}
        />
        <AnnotationReferenceLabels payload={draft} resolve={resolveStandaloneEntity}>
          <AnnotationEntities
            key={editorVersion}
            searchEntities={searchStandaloneEntities}
            payload={draft}
            availableKinds={entityKinds}
            availableRelations={relationKinds}
            onChange={(payload) => updateDraft(name, payload)}
          />
        </AnnotationReferenceLabels>
      </fieldset>
      <footer className="sticky bottom-0 z-20 space-y-2 border-t border-slate-200 bg-white py-2">
        {incomplete && (
          <output className="block text-sm text-red-800">
            Choose an entity for every relation role before saving.
          </output>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="submit"
            disabled={!canSave || busy}
            className="cursor-pointer rounded-lg bg-sky-800 px-3 py-2 text-sm font-semibold text-white hover:bg-sky-900 disabled:cursor-default disabled:bg-slate-400"
          >
            {operation === "saving" ? "Saving…" : "Save annotation"}
          </button>
          {saved && (
            <button type="button" className={actionClass} disabled={busy} onClick={remove}>
              {operation === "deleting" ? "Deleting…" : "Delete annotation"}
            </button>
          )}
          {cached && (
            <button
              type="button"
              className={actionClass}
              disabled={busy}
              onClick={() => {
                if (window.confirm("Discard this browser draft?")) {
                  updateDraft(saved?.name ?? "", saved?.payload ?? emptyDraft);
                  setEditorVersion((version) => version + 1);
                }
              }}
            >
              Discard draft
            </button>
          )}
          {dirty && <span className="text-sm text-slate-700">Browser draft</span>}
        </div>
        {saved?.published_at && (
          <p className="text-xs text-slate-600">
            Last saved {new Date(saved.published_at).toLocaleString()}
          </p>
        )}
        {message?.error && (
          <p role="alert" className="text-sm text-red-800">
            {message.text}
          </p>
        )}
        {message && !message.error && (
          <output className="block text-sm text-slate-700">{message.text}</output>
        )}
      </footer>
    </form>
  );
}
