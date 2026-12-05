import { Link, Outlet } from "react-router-dom";
import { listGroups } from "./api/client";
import { useApiData } from "./api/useApiData";
import { RequestError } from "./components/RequestStatus";

export default function App() {
  const groups = useApiData(listGroups);

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <nav className="mx-auto max-w-5xl px-6 py-4">
          <Link className="font-semibold" to="/">
            HAN Annotations
          </Link>
        </nav>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-8">
        {groups.status === "loading" && <p role="status">Loading teams…</p>}
        {groups.status === "error" && <RequestError {...groups} />}
        {groups.status === "ready" && <Outlet context={groups.data} />}
      </main>
    </div>
  );
}
