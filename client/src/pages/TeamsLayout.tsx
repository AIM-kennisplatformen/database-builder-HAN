import { Outlet } from "react-router-dom";
import { listGroups } from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";

export function TeamsLayout() {
  const groups = useApiData(listGroups);
  if (groups.status === "loading") return <output>Loading teams…</output>;
  if (groups.status === "error") return <RequestError {...groups} />;
  return <Outlet context={groups.data} />;
}
