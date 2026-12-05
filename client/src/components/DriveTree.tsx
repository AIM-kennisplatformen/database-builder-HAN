import { useCallback, useState, type ReactNode } from "react";
import { listFolderChildren } from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "./RequestStatus";

export type DriveTreeEntry = {
  driveId: string;
  path: string;
  kind: "folder" | "file";
  name: string;
};

type FolderProps = {
  groupId: string;
  driveId: string;
  folderPath: string;
  renderAction?: (entry: DriveTreeEntry) => ReactNode;
};

export function DriveTree({
  groupId,
  driveId,
  name,
  renderAction,
}: Omit<FolderProps, "folderPath"> & { name: string }) {
  return (
    <Folder
      groupId={groupId}
      driveId={driveId}
      folderPath=""
      name={name}
      renderAction={renderAction}
    />
  );
}

function Folder({
  groupId,
  driveId,
  folderPath,
  name,
  renderAction,
}: FolderProps & { name: string }) {
  const [opened, setOpened] = useState(false);
  const action = renderAction?.({ driveId, path: folderPath, kind: "folder", name });

  return (
    <div className="relative">
      {action && <div className="absolute left-2 top-2.5">{action}</div>}
      <details
        onToggle={(event) => {
          if (event.currentTarget.open) setOpened(true);
        }}
      >
        <summary
          className={`cursor-pointer rounded py-2 pr-2 font-medium hover:bg-slate-100 ${action ? "pl-9" : "pl-2"}`}
        >
          {name}
        </summary>
        {opened && (
          <div className="ml-4 border-l border-slate-200 pl-3">
            <FolderChildren
              key={folderPath}
              groupId={groupId}
              driveId={driveId}
              folderPath={folderPath}
              renderAction={renderAction}
            />
          </div>
        )}
      </details>
    </div>
  );
}

function FolderChildren({ groupId, driveId, folderPath, renderAction }: FolderProps) {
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
      {result.data.map((item) => {
        const path = folderPath ? `${folderPath}/${item.name}` : item.name;
        return (
          <li key={item.item_id}>
            {item.kind === "folder" ? (
              <Folder
                groupId={groupId}
                driveId={driveId}
                folderPath={path}
                name={item.name}
                renderAction={renderAction}
              />
            ) : (
              <div className="flex items-start gap-3 px-2 py-2">
                {renderAction?.({ driveId, path, kind: "file", name: item.name })}
                <span className="wrap-anywhere">{item.name}</span>
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
