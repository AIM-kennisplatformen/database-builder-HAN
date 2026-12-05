import { Link, useOutletContext, useParams } from "react-router-dom";
import type { GroupDrives } from "../api/client";
import { TeamIngestion } from "../ingestion/TeamIngestion";

export default function TeamPage() {
  const groups = useOutletContext<GroupDrives[]>();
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
            <TeamIngestion key={group.group_id} groupId={group.group_id} drives={drives} />
          )}
        </>
      ) : (
        <p>This team is unavailable.</p>
      )}
    </>
  );
}
