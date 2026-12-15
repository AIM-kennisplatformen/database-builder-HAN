import { useCallback, useEffect, useRef, useState } from "react";
import {
  deleteDocumentDefaults,
  getDocumentDefaults,
  resolveAnnotationEntity,
  saveDocumentDefaults,
  searchAnnotationEntities,
  type AnnotationEntitySearch,
  type AnnotationPayload,
  type DocumentDefaults,
  type DocumentDefaultsTarget,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";
import { documentDefaultRelationKinds } from "./documentDefaults";
import { AnnotationEntities } from "./EditorLists";
import { hasIncompleteRelation } from "./model";
import { AnnotationReferenceLabels, type ResolveEntityLabel } from "./ReferenceLabels";
import { actionClass } from "./styles";

const emptyDefaults: AnnotationPayload = { entities: [], relations: [] };
const targetKinds = ["person", "project", "topic"] as const;

type EditorProps = Readonly<{
  groupId: string;
  target: DocumentDefaultsTarget & { name: string };
  onClose: () => void;
  busy: boolean;
  onBusyChange: (busy: boolean) => void;
  onDirtyChange: (dirty: boolean) => void;
}>;

export function DocumentDefaultsEditor(props: EditorProps) {
  const { groupId, target, onClose, busy } = props;
  const heading = useRef<HTMLHeadingElement>(null);
  const load = useCallback(
    (signal: AbortSignal) => getDocumentDefaults(groupId, target, signal),
    [groupId, target],
  );
  const result = useApiData(load);
  useEffect(() => heading.current?.focus(), []);

  return (
    <aside
      aria-labelledby="document-defaults-heading"
      className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 sm:p-5"
    >
      <header className="sticky top-0 z-30 mb-4 flex items-start justify-between gap-3 border-b border-slate-200 bg-white py-2">
        <div className="min-w-0 wrap-anywhere">
          <h2
            id="document-defaults-heading"
            ref={heading}
            tabIndex={-1}
            className="text-lg font-semibold"
          >
            Document defaults
          </h2>
          <p className="text-sm text-slate-600">{target.name}</p>
        </div>
        <button type="button" className={actionClass} disabled={busy} onClick={onClose}>
          Close editor
        </button>
      </header>
      <p className="mb-4 text-sm text-slate-700">
        Set suggested relations for documents in this {target.itemId ? "folder" : "drive"} and its
        subfolders. An editor chooses which suggestions to copy.
      </p>
      {result.status === "loading" && (
        <output className="block text-sm">Loading document defaults…</output>
      )}
      {result.status === "error" && <RequestError {...result} />}
      {result.status === "ready" && <DocumentDefaultsForm {...props} initial={result.data} />}
    </aside>
  );
}

function DocumentDefaultsForm({
  groupId,
  target,
  busy,
  onBusyChange,
  onDirtyChange,
  initial,
}: EditorProps & { initial: DocumentDefaults | null }) {
  const [saved, setSaved] = useState(initial);
  const [draft, setDraft] = useState<AnnotationPayload>(initial?.payload ?? emptyDefaults);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const active = useRef<AbortController>(null);
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved?.payload ?? emptyDefaults);
  const incomplete = hasIncompleteRelation(draft.relations, draft.entities);
  const resolveEntity = useCallback<ResolveEntityLabel>(
    (kind, id, signal) => resolveAnnotationEntity(groupId, kind, id, signal),
    [groupId],
  );
  const searchEntities = useCallback<AnnotationEntitySearch>(
    (kind, term, signal) => searchAnnotationEntities(groupId, kind, term, signal),
    [groupId],
  );

  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);
  useEffect(() => () => active.current?.abort(), []);

  function save() {
    if (!dirty || incomplete) return;
    void write((signal) =>
      saveDocumentDefaults(groupId, target, draft, saved?.edited_at ?? null, signal),
    );
  }

  function remove() {
    if (
      !saved ||
      !window.confirm(
        "Delete these document defaults? Annotations already saved on documents will be kept.",
      )
    )
      return;
    void write(async (signal) => {
      await deleteDocumentDefaults(groupId, target, saved.edited_at, signal);
      return null;
    });
  }

  async function write(request: (signal: AbortSignal) => Promise<DocumentDefaults | null>) {
    if (busy || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    onBusyChange(true);
    setError("");
    setNotice("");
    try {
      const updated = await request(controller.signal);
      if (controller.signal.aborted) return;
      setSaved(updated);
      setDraft(updated?.payload ?? emptyDefaults);
      setVersion((previous) => previous + 1);
      setNotice(updated ? "Document defaults saved." : "Document defaults deleted.");
    } catch (reason) {
      if (!controller.signal.aborted)
        setError(reason instanceof Error ? reason.message : "The request failed.");
    } finally {
      active.current = null;
      if (!controller.signal.aborted) onBusyChange(false);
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
      <fieldset disabled={busy} className="min-w-0">
        <AnnotationReferenceLabels payload={draft} resolve={resolveEntity}>
          <AnnotationEntities
            key={version}
            payload={draft}
            searchEntities={searchEntities}
            documentTemplate
            availableKinds={targetKinds}
            availableRelations={documentDefaultRelationKinds}
            onChange={(updated) => {
              setDraft(updated);
              setNotice("");
            }}
          />
        </AnnotationReferenceLabels>
      </fieldset>
      <footer className="sticky bottom-0 z-20 space-y-2 border-t border-slate-200 bg-white py-2">
        <div className="flex flex-wrap gap-2">
          <button type="submit" className={actionClass} disabled={busy || !dirty || incomplete}>
            Save document defaults
          </button>
          {saved && (
            <button type="button" className={actionClass} disabled={busy} onClick={remove}>
              Delete document defaults
            </button>
          )}
        </div>
        {notice && <output className="block text-sm">{notice}</output>}
        {error && (
          <p className="text-sm text-red-800" role="alert">
            {error}
          </p>
        )}
      </footer>
    </form>
  );
}
