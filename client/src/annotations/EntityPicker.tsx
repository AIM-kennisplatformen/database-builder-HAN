import { useCallback, useState } from "react";
import {
  type AnnotationEntitySearch,
  type AnnotationEntityKind,
  type AnnotationEntityMatch,
} from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";
import { entityLabels } from "./model";
import { useReferenceLabels } from "./ReferenceLabels";
import { actionClass, fieldClass } from "./styles";

type SearchRequest = { kind: AnnotationEntityKind; term: string };

export function EntityPicker({
  searchEntities,
  kinds,
  onPick,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
  kinds: readonly AnnotationEntityKind[];
  onPick: (entity: AnnotationEntityMatch) => void;
}>) {
  const { remember } = useReferenceLabels();
  const [kind, setKind] = useState(kinds[0]);
  const [term, setTerm] = useState("");
  const [search, setSearch] = useState<SearchRequest>();

  function startSearch() {
    if (term.trim()) setSearch({ kind, term: term.trim() });
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-end gap-2">
        {kinds.length > 1 && (
          <label className="text-sm font-medium">
            <span>Entity type</span>
            <select
              className={fieldClass}
              value={kind}
              onChange={(event) => {
                const next = kinds.find((candidate) => candidate === event.currentTarget.value);
                if (next) setKind(next);
                setSearch(undefined);
              }}
            >
              {kinds.map((option) => (
                <option key={option} value={option}>
                  {entityLabels[option]}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="min-w-36 flex-1 text-sm font-medium">
          Search {entityLabels[kind].toLowerCase()}
          <input
            className={fieldClass}
            maxLength={120}
            value={term}
            onChange={(event) => {
              setTerm(event.currentTarget.value);
              setSearch(undefined);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                startSearch();
              }
            }}
          />
        </label>
        <button type="button" className={actionClass} disabled={!term.trim()} onClick={startSearch}>
          Search
        </button>
      </div>
      {search && (
        <SearchResults
          key={JSON.stringify(search)}
          searchEntities={searchEntities}
          search={search}
          onPick={(choice) => {
            remember(choice);
            onPick(choice);
            setSearch(undefined);
            setTerm("");
          }}
        />
      )}
    </div>
  );
}

function SearchResults({
  searchEntities,
  search,
  onPick,
}: Readonly<{
  searchEntities: AnnotationEntitySearch;
  search: SearchRequest;
  onPick: (entity: AnnotationEntityMatch) => void;
}>) {
  const load = useCallback(
    (signal: AbortSignal) => searchEntities(search.kind, search.term, signal),
    [searchEntities, search],
  );
  const result = useApiData(load);
  if (result.status === "loading")
    return <output className="block text-sm text-slate-600">Searching…</output>;
  if (result.status === "error") return <RequestError {...result} />;
  if (result.data.length === 0)
    return <output className="block text-sm text-slate-600">No matches.</output>;
  return (
    <ul className="max-h-44 divide-y divide-slate-200 overflow-auto rounded-md border border-slate-200">
      {result.data.map((match) => (
        <li key={match.id}>
          <button
            type="button"
            className="block w-full cursor-pointer px-3 py-2 text-left text-sm hover:bg-sky-50"
            onClick={() => onPick(match)}
          >
            <span className="block wrap-anywhere font-medium">{match.label}</span>
            <span className="block wrap-anywhere text-xs text-slate-600">{match.id}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}
