import { useId, type ReactNode } from "react";

export function IngestionDialog({
  title,
  children,
  confirmLabel,
  confirmDisabled = false,
  cancelLabel,
  onConfirm,
  onCancel,
}: {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  confirmDisabled?: boolean;
  cancelLabel: string;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const titleId = useId();
  return (
    <dialog
      ref={(dialog) => {
        if (dialog && !dialog.open) dialog.showModal();
      }}
      aria-labelledby={titleId}
      className="m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-lg rounded-xl border border-slate-200 bg-white p-6 text-slate-900 shadow-xl backdrop:bg-slate-950/45"
      onCancel={(event) => {
        event.preventDefault();
        onCancel();
      }}
    >
      <h2 className="mb-3 text-lg font-semibold" id={titleId}>
        {title}
      </h2>
      {children}
      <div className="mt-5 flex flex-wrap justify-end gap-2">
        <button
          autoFocus
          className="cursor-pointer rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-100"
          onClick={onCancel}
          data-back-to-selection
          type="button"
        >
          {cancelLabel}
        </button>
        <button
          className="cursor-pointer rounded-lg bg-sky-800 px-3 py-2 text-sm font-semibold text-white hover:bg-sky-900 disabled:cursor-default disabled:bg-slate-400"
          disabled={confirmDisabled}
          onClick={onConfirm}
          type="button"
        >
          {confirmLabel}
        </button>
      </div>
    </dialog>
  );
}
