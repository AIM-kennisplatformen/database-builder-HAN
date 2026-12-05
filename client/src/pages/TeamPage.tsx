import { Link, useParams } from "react-router-dom";
import type { GroupDrives } from "../api/client";
import { DriveTree } from "../components/DriveTree";

export default function TeamPage({ groups }: { groups: GroupDrives[] }) {
  const { groupId } = useParams();
  const group = groups.find((candidate) => candidate.group_id === groupId);
  const drives =
    group?.drives.flatMap(({ drive_id, name }) => (name === null ? [] : [{ drive_id, name }])) ??
    [];

  return (
    <>
      <Link className="mb-4 inline-block text-sm text-sky-800 hover:underline" to="/">
        Back to teams
      </Link>
      {group ? (
        <>
          <h1 className="mb-5 text-2xl font-semibold">{group.group_name ?? group.group_id}</h1>
          {drives.length === 0 ? (
            <p>No named drives are available for this team.</p>
          ) : (
            <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white px-2">
              {drives.map((drive) => (
                <li key={`${group.group_id}/${drive.drive_id}`}>
                  <DriveTree groupId={group.group_id} driveId={drive.drive_id} name={drive.name} />
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <p>This team is unavailable.</p>
      )}
    </>
  );
}
