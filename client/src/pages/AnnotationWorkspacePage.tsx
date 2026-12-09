import { useEffect, useRef, useState } from "react";
import { useBlocker } from "react-router-dom";
import { StandaloneAnnotationEditor } from "../annotations/StandaloneAnnotationEditor";
import { actionClass } from "../annotations/styles";
import { listStandaloneAnnotations, type StandaloneAnnotation } from "../api/client";
import { useApiData } from "../api/useApiData";
import { IngestionDialog } from "../components/IngestionDialog";
import { RequestError } from "../components/RequestStatus";

export default function AnnotationWorkspacePage() {
  const result = useApiData(listStandaloneAnnotations);
  const [selected, setSelected] = useState<string>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const blockNavigation = dirty || busy;
  const blocker = useBlocker(blockNavigation);

  useEffect(() => {
    if (!blockNavigation) return;
    function warnBeforeLeaving(event: BeforeUnloadEvent) {
      event.preventDefault();
    }
    window.addEventListener("beforeunload", warnBeforeLeaving);
    return () => window.removeEventListener("beforeunload", warnBeforeLeaving);
  }, [blockNavigation]);

  function openEditor(next?: string, button?: HTMLButtonElement) {
    if (busy || next === selected) return;
    if (dirty && !window.confirm("Discard unsaved annotation changes?")) return;
    if (next && button) trigger.current = button;
    if (!next) trigger.current?.focus();
    setDirty(false);
    setSelected(next);
  }

  function refreshWorkspace(saved: StandaloneAnnotation) {
    setDirty(false);
    if (selected === "new") setSelected(saved.id);
    result.retry();
  }

  return (
    <>
      <header className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Standalone annotations</h1>
        <button
          type="button"
          className={actionClass}
          disabled={busy || result.status !== "ready"}
          onClick={(event) => openEditor("new", event.currentTarget)}
        >
          New annotation
        </button>
      </header>
      <div
        className={
          selected ? "grid items-start gap-5 lg:grid-cols-[minmax(0,4fr)_minmax(0,5fr)]" : undefined
        }
      >
        <section aria-label="Saved standalone annotations" className="min-w-0">
          {result.status === "loading" && <output>Loading annotations…</output>}
          {result.status === "error" && <RequestError {...result} />}
          {result.status === "ready" && (
            <>
              {result.data.length === 0 && (
                <p className="text-sm text-slate-600">No annotations have been created.</p>
              )}
              {result.data.length > 0 && (
                <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white">
                  {result.data.map((record) => (
                    <li key={record.id}>
                      <button
                        type="button"
                        className="flex w-full cursor-pointer items-start justify-between gap-3 rounded px-4 py-3 text-left hover:bg-sky-50 aria-pressed:bg-sky-100 disabled:cursor-default"
                        aria-pressed={selected === record.id}
                        disabled={busy}
                        onClick={(event) => openEditor(record.id, event.currentTarget)}
                      >
                        <span className="min-w-0 wrap-anywhere text-sm font-medium text-sky-900">
                          {record.name}
                        </span>
                        <span className="shrink-0 text-xs text-slate-600">
                          {record.published_revision_at === record.edited_at
                            ? "Published"
                            : "Draft"}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </section>
        {selected && (
          <StandaloneAnnotationEditor
            key={selected}
            id={selected === "new" ? null : selected}
            busy={busy}
            onClose={() => openEditor()}
            onSaved={refreshWorkspace}
            onDirtyChange={setDirty}
            onBusyChange={setBusy}
          />
        )}
      </div>
      {blocker.state === "blocked" && (
        <IngestionDialog
          title="Leave the annotation workspace?"
          confirmLabel="Leave page"
          cancelLabel="Stay on page"
          onConfirm={blocker.proceed}
          onCancel={blocker.reset}
        >
          <p>Leaving may discard unsaved changes or interrupt an annotation request.</p>
        </IngestionDialog>
      )}
    </>
  );
}
