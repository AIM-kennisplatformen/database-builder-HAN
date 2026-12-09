import { useCallback, useEffect, useRef, useState } from "react";
import {
  getStandaloneAnnotation,
  publishStandaloneAnnotation,
  saveStandaloneAnnotation,
  searchStandaloneEntities,
  type AnnotationPayload,
  type StandaloneAnnotation,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";
import { EntityList, RelationList } from "./EditorLists";
import { TextField } from "./Fields";
import { hasIncompleteRelation, type EntityKind, type RelationKind } from "./model";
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
  onDirtyChange: (dirty: boolean) => void;
  onBusyChange: (busy: boolean) => void;
};

export function StandaloneAnnotationEditor({
  id,
  onClose,
  busy,
  ...events
}: Readonly<
  EditorEvents & {
    id: string | null;
    onClose: () => void;
    busy: boolean;
  }
>) {
  const load = useCallback(
    (signal: AbortSignal) => (id ? getStandaloneAnnotation(id, signal) : Promise.resolve(null)),
    [id],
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
      <header className="mb-4 flex items-start justify-between gap-3 border-b border-slate-200 pb-4">
        <h2 id="workspace-editor" ref={heading} tabIndex={-1} className="text-lg font-semibold">
          {id ? "Edit annotation" : "New annotation"}
        </h2>
        <button type="button" className={actionClass} onClick={onClose} disabled={busy}>
          Close editor
        </button>
      </header>
      {result.status === "loading" && <output>Loading annotation…</output>}
      {result.status === "error" && <RequestError {...result} />}
      {result.status === "ready" && <StandaloneAnnotationForm initial={result.data} {...events} />}
    </aside>
  );
}

function StandaloneAnnotationForm({
  initial,
  onSaved,
  onDirtyChange,
  onBusyChange,
}: Readonly<
  EditorEvents & {
    initial: StandaloneAnnotation | null;
  }
>) {
  const [saved, setSaved] = useState(initial);
  const [name, setName] = useState(initial?.name ?? "");
  const [draft, setDraft] = useState(initial?.payload ?? emptyDraft);
  const [busy, setBusy] = useState<"save" | "publish">();
  const [message, setMessage] = useState<{ text: string; error: boolean }>();
  const active = useRef<AbortController | null>(null);
  const dirty =
    name !== (saved?.name ?? "") ||
    JSON.stringify(draft) !== JSON.stringify(saved?.payload ?? emptyDraft);
  const incomplete = hasIncompleteRelation(draft.relations, draft.entities);
  const canSave = dirty && name.trim() !== "" && !incomplete;

  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);
  useEffect(() => () => active.current?.abort(), []);

  async function runWrite(
    kind: "save" | "publish",
    write: (signal: AbortSignal) => Promise<StandaloneAnnotation>,
  ) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(kind);
    onBusyChange(true);
    setMessage(undefined);
    try {
      const updated = await write(controller.signal);
      if (controller.signal.aborted) return;
      setSaved(updated);
      setDraft(updated.payload);
      setName(updated.name);
      setMessage({
        error: false,
        text: kind === "save" ? "Annotation saved." : "Published to TypeDB.",
      });
      onSaved(updated);
    } catch (error) {
      if (!controller.signal.aborted)
        setMessage({
          error: true,
          text: error instanceof Error ? error.message : "The request failed.",
        });
    } finally {
      active.current = null;
      if (!controller.signal.aborted) {
        setBusy(undefined);
        onBusyChange(false);
      }
    }
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        if (canSave)
          void runWrite("save", (signal) =>
            saveStandaloneAnnotation(name.trim(), draft, saved, signal),
          );
      }}
    >
      <fieldset disabled={busy !== undefined} className="min-w-0 space-y-4">
        <TextField label="Draft name" value={name} onChange={setName} />
        <EntityList
          searchEntities={searchStandaloneEntities}
          entities={draft.entities}
          availableKinds={entityKinds}
          onChange={(entities) => setDraft({ ...draft, entities })}
        />
        <RelationList
          searchEntities={searchStandaloneEntities}
          payload={draft}
          availableRelations={relationKinds}
          allowDocuments={false}
          onChange={setDraft}
        />
      </fieldset>
      <footer className="space-y-2 border-t border-slate-200 pt-4">
        {incomplete && (
          <output className="block text-sm text-red-800">
            Choose an entity for every relation role before saving.
          </output>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="submit"
            disabled={!canSave || busy !== undefined}
            className="cursor-pointer rounded-lg bg-sky-800 px-3 py-2 text-sm font-semibold text-white hover:bg-sky-900 disabled:cursor-default disabled:bg-slate-400"
          >
            {busy === "save" ? "Saving…" : "Save annotation"}
          </button>
          <button
            type="button"
            className={actionClass}
            disabled={!saved || dirty || busy !== undefined}
            onClick={() => {
              if (!saved || dirty) return;
              void runWrite("publish", async (signal) => {
                const receipt = await publishStandaloneAnnotation(saved, signal);
                return {
                  ...saved,
                  published_at: receipt.published_at,
                  published_revision_at: receipt.edited_at,
                };
              });
            }}
          >
            {busy === "publish" ? "Publishing…" : "Publish to TypeDB"}
          </button>
          {dirty && <span className="text-sm text-slate-700">Unsaved changes</span>}
        </div>
        {saved?.published_at && (
          <p className="text-xs text-slate-600">
            Last published {new Date(saved.published_at).toLocaleString()}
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
