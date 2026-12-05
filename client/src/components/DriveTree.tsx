import { useCallback, useState } from "react";
import { listFolderChildren } from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "./RequestStatus";

type FolderProps = { groupId: string; driveId: string; folderPath: string };

export function DriveTree({
  groupId,
  driveId,
  name,
}: {
  groupId: string;
  driveId: string;
  name: string;
}) {
  return <Folder groupId={groupId} driveId={driveId} folderPath="" name={name} />;
}

function Folder({ groupId, driveId, folderPath, name }: FolderProps & { name: string }) {
  const [opened, setOpened] = useState(false);

  return (
    <details
      onToggle={(event) => {
        if (event.currentTarget.open) setOpened(true);
      }}
    >
      <summary className="cursor-pointer rounded px-2 py-2 font-medium hover:bg-slate-100">
        {name}
      </summary>
      {opened && (
        <div className="ml-4 border-l border-slate-200 pl-3">
          <FolderChildren
            key={folderPath}
            groupId={groupId}
            driveId={driveId}
            folderPath={folderPath}
          />
        </div>
      )}
    </details>
  );
}

function FolderChildren({ groupId, driveId, folderPath }: FolderProps) {
  const load = useCallback(
    (signal: AbortSignal) => listFolderChildren(groupId, driveId, folderPath, signal),
    [groupId, driveId, folderPath],
  );
  const result = useApiData(load);

  if (result.status === "loading") return <p role="status">Loading folder…</p>;
  if (result.status === "error") return <RequestError {...result} />;
  if (result.data.length === 0) return <p className="py-2 text-sm text-slate-600">Empty folder.</p>;

  return (
    <ul className="pb-2">
      {result.data.map((item) => (
        <li key={item.item_id}>
          {item.kind === "folder" ? (
            <Folder
              groupId={groupId}
              driveId={driveId}
              folderPath={folderPath ? `${folderPath}/${item.name}` : item.name}
              name={item.name}
            />
          ) : (
            <span className="block px-2 py-2 wrap-anywhere">{item.name}</span>
          )}
        </li>
      ))}
    </ul>
  );
}
