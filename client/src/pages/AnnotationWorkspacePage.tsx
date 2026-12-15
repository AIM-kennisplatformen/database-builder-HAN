import { useEffect, useRef, useState } from "react";
import { useBlocker } from "react-router-dom";
import { StandaloneAnnotationEditor } from "../annotations/StandaloneAnnotationEditor";
import {
  readStandaloneDrafts,
  standaloneDraftKey,
  useBrowserDrafts,
} from "../annotations/browserDrafts";
import { actionClass } from "../annotations/styles";
import { listStandaloneAnnotations, type StandaloneAnnotation } from "../api/client";
import { useApiData } from "../api/useApiData";
import { IngestionDialog } from "../components/IngestionDialog";
import { RequestError } from "../components/RequestStatus";

export default function AnnotationWorkspacePage() {
  const result = useApiData(listStandaloneAnnotations);
  const [selected, setSelected] = useState<{ id: string; isNew: boolean }>();
  const cache = useBrowserDrafts(readStandaloneDrafts);
  const drafts = Object.values(cache.drafts);
  const [busy, setBusy] = useState(false);
  const newAnnotationButton = useRef<HTMLButtonElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const blockNavigation = busy || (cache.error && drafts.length > 0);
  const blocker = useBlocker(blockNavigation);

  useEffect(() => {
    if (!blockNavigation) return;
    function warnBeforeLeaving(event: BeforeUnloadEvent) {
      event.preventDefault();
    }
    window.addEventListener("beforeunload", warnBeforeLeaving);
    return () => window.removeEventListener("beforeunload", warnBeforeLeaving);
  }, [blockNavigation]);

  function openEditor(next?: typeof selected, button?: HTMLButtonElement) {
    if (busy || next?.id === selected?.id) return;
    if (next && button) trigger.current = button;
    if (!next) trigger.current?.focus();
    setSelected(next);
  }

  function refreshWorkspace(saved: StandaloneAnnotation) {
    setSelected({ id: saved.id, isNew: false });
    result.retry();
  }

  return (
    <>
      <header className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Standalone annotations</h1>
        <button
          type="button"
          ref={newAnnotationButton}
          className={actionClass}
          disabled={busy}
          onClick={(event) =>
            openEditor({ id: crypto.randomUUID(), isNew: true }, event.currentTarget)
          }
        >
          New annotation
        </button>
      </header>
      <div
        className={
          selected ? "grid items-start gap-5 lg:grid-cols-[minmax(0,4fr)_minmax(0,5fr)]" : undefined
        }
      >
        <section aria-label="Saved standalone annotations" className="min-w-0 space-y-4">
          {cache.error && (
            <p role="alert" className="text-sm text-red-800">
              Browser storage is unavailable or full. Keep this page open until you save your
              drafts.
            </p>
          )}
          {drafts.length > 0 && (
            <section
              aria-label="Browser drafts"
              className="rounded-xl border border-slate-200 bg-white p-3"
            >
              <h2 className="mb-2 text-sm font-semibold">Browser drafts</h2>
              <ul className="space-y-2">
                {drafts.map((draft) => (
                  <li key={draft.id}>
                    <button
                      type="button"
                      className="wrap-anywhere text-left text-sm text-sky-800 underline disabled:opacity-50"
                      disabled={busy}
                      onClick={(event) =>
                        openEditor(
                          { id: draft.id, isNew: draft.editedAt === null },
                          event.currentTarget,
                        )
                      }
                    >
                      {draft.name.trim() || "Untitled annotation"}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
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
                        aria-pressed={selected?.id === record.id}
                        disabled={busy}
                        onClick={(event) =>
                          openEditor({ id: record.id, isNew: false }, event.currentTarget)
                        }
                      >
                        <span className="min-w-0 wrap-anywhere text-sm font-medium text-sky-900">
                          {record.name}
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
            key={selected.id}
            id={selected.id}
            isNew={selected.isNew}
            cached={cache.drafts[standaloneDraftKey(selected.id)]}
            busy={busy}
            onClose={() => openEditor()}
            onSaved={refreshWorkspace}
            onDeleted={() => {
              setSelected(undefined);
              result.retry();
              requestAnimationFrame(() => newAnnotationButton.current?.focus());
            }}
            onDraftChange={(draft) => cache.write(standaloneDraftKey(selected.id), draft)}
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
          <p>Leaving may interrupt a save or discard drafts that browser storage could not keep.</p>
        </IngestionDialog>
      )}
    </>
  );
}
