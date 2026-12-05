import { Link, Route, Routes } from "react-router-dom";
import { listGroups } from "./api/client";
import { useApiData } from "./api/useApiData";
import { RequestError } from "./components/RequestStatus";
import TeamsPage from "./pages/TeamsPage";
import TeamPage from "./pages/TeamPage";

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
        {groups.status === "ready" && (
          <Routes>
            <Route path="/" element={<TeamsPage groups={groups.data} />} />
            <Route path="/teams/:groupId" element={<TeamPage groups={groups.data} />} />
            <Route path="*" element={<p>Page not found.</p>} />
          </Routes>
        )}
      </main>
    </div>
  );
}
