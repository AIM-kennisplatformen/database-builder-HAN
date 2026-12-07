import { useCallback, useState, type ReactNode } from "react";
import { listFolderChildren } from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "./RequestStatus";

export type DriveTreeEntry = {
  driveId: string;
  path: string;
  kind: "folder" | "file";
  name: string;
  itemId?: string;
};

type FolderProps = {
  groupId: string;
  driveId: string;
  folderPath: string;
  renderAction?: (entry: DriveTreeEntry) => ReactNode;
  renderEndAction?: (entry: DriveTreeEntry) => ReactNode;
};

export function DriveTree({
  groupId,
  driveId,
  name,
  renderAction,
  renderEndAction,
}: Readonly<Omit<FolderProps, "folderPath"> & { name: string }>) {
  return (
    <Folder
      groupId={groupId}
      driveId={driveId}
      folderPath=""
      name={name}
      renderAction={renderAction}
      renderEndAction={renderEndAction}
    />
  );
}

function Folder({
  groupId,
  driveId,
  folderPath,
  name,
  itemId,
  renderAction,
  renderEndAction,
}: Readonly<FolderProps & { name: string; itemId?: string }>) {
  const [opened, setOpened] = useState(false);
  const entry: DriveTreeEntry = { driveId, path: folderPath, kind: "folder", name, itemId };
  const action = renderAction?.(entry);
  const endAction = renderEndAction?.(entry);

  return (
    <div className="relative">
      {action && <div className="absolute left-2 top-2.5">{action}</div>}
      {endAction && <div className="absolute right-2 top-1.5">{endAction}</div>}
      <details
        onToggle={(event) => {
          if (event.currentTarget.open) setOpened(true);
        }}
      >
        <summary
          className={`cursor-pointer wrap-anywhere rounded py-2 font-medium hover:bg-slate-100 ${action ? "pl-9" : "pl-2"} ${endAction ? "pr-20" : "pr-2"}`}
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
              renderEndAction={renderEndAction}
            />
          </div>
        )}
      </details>
    </div>
  );
}

function FolderChildren({
  groupId,
  driveId,
  folderPath,
  renderAction,
  renderEndAction,
}: Readonly<FolderProps>) {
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
        const entry = { driveId, path, kind: item.kind, name: item.name, itemId: item.item_id };
        return (
          <li key={item.item_id}>
            {item.kind === "folder" ? (
              <Folder
                groupId={groupId}
                driveId={driveId}
                folderPath={path}
                name={item.name}
                itemId={item.item_id}
                renderAction={renderAction}
                renderEndAction={renderEndAction}
              />
            ) : (
              <div className="flex items-start gap-3 px-2 py-2">
                {renderAction?.(entry)}
                <span className="min-w-0 flex-1 wrap-anywhere">{item.name}</span>
                {renderEndAction?.(entry)}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
