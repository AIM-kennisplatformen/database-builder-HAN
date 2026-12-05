import { Link, useOutletContext } from "react-router-dom";
import type { GroupDrives } from "../api/client";

export default function TeamsPage() {
  const groups = useOutletContext<GroupDrives[]>();
  return (
    <>
      <h1 className="mb-5 text-2xl font-semibold">Teams</h1>
      {groups.length === 0 ? (
        <p>No teams with accessible drives were found.</p>
      ) : (
        <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white">
          {groups.map((group) => (
            <li key={group.group_id}>
              <Link
                className="block rounded-lg px-4 py-3 font-medium text-sky-800 hover:bg-sky-50"
                to={`/teams/${encodeURIComponent(group.group_id)}`}
              >
                {group.group_name ?? group.group_id}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
