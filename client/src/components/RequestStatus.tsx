export function RequestError({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <p className="text-sm text-red-800" role="alert">
        {message}
      </p>
      <button
        className="cursor-pointer rounded border border-slate-300 px-2 py-1 text-sm hover:bg-slate-100"
        onClick={retry}
        type="button"
      >
        Retry
      </button>
    </div>
  );
}
