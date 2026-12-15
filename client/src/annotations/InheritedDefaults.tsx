import { useCallback } from "react";
import { getInheritedDocumentDefaults, type AnnotationPayload } from "../api/client";
import { useApiData } from "../api/useApiData";
import { RequestError } from "../components/RequestStatus";
import { copyDocumentDefaults, type DocumentDefaultSuggestion } from "./documentDefaults";
import {
  entityLabels,
  getEntityLabel,
  getRelationReference,
  matchesReference,
  relationFields,
} from "./model";
import {
  AnnotationReferenceLabels,
  useReferenceLabels,
  type ResolveEntityLabel,
} from "./ReferenceLabels";
import { actionClass } from "./styles";

export function InheritedDefaults({
  groupId,
  driveId,
  itemId,
  payload,
  resolveEntity,
  onCopy,
}: Readonly<{
  groupId: string;
  driveId: string;
  itemId: string;
  payload: AnnotationPayload;
  resolveEntity: ResolveEntityLabel;
  onCopy: (updated: AnnotationPayload) => void;
}>) {
  const load = useCallback(
    (signal: AbortSignal) => getInheritedDocumentDefaults(groupId, driveId, itemId, signal),
    [groupId, driveId, itemId],
  );
  const result = useApiData(load);
  if (result.status === "loading")
    return <output className="block text-sm">Loading document defaults…</output>;
  if (result.status === "error") return <RequestError {...result} />;
  if (result.data.length === 0) return null;

  const sources = result.data;
  const suggestions = sources.flatMap((source) =>
    source.payload.relations.map((relation) => ({ source, relation })),
  );
  const allCopied = copyDocumentDefaults(payload, suggestions);
  return (
    <section
      aria-label="Inherited document defaults"
      className="space-y-2 rounded-lg border border-sky-200 bg-sky-50 p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">Inherited document defaults</h3>
        <button
          type="button"
          className={actionClass}
          disabled={allCopied === payload}
          onClick={() => onCopy(allCopied)}
        >
          Copy all
        </button>
      </div>
      <p className="text-sm text-slate-700">
        Copy suggestions into this draft, then save the annotation to apply them.
      </p>
      <AnnotationReferenceLabels
        payload={{ entities: [], relations: suggestions.map(({ relation }) => relation) }}
        resolve={resolveEntity}
      >
        <ul className="divide-y divide-sky-200">
          {suggestions.map((suggestion, index) => {
            const updated = copyDocumentDefaults(payload, [suggestion]);
            return (
              <InheritedRelation
                key={`${suggestion.source.folder_id}:${index}`}
                suggestion={suggestion}
                copied={updated === payload}
                onCopy={() => onCopy(updated)}
              />
            );
          })}
        </ul>
      </AnnotationReferenceLabels>
    </section>
  );
}

function InheritedRelation({
  suggestion: { source, relation },
  copied,
  onCopy,
}: Readonly<{
  suggestion: DocumentDefaultSuggestion;
  copied: boolean;
  onCopy: () => void;
}>) {
  const { labelFor } = useReferenceLabels();
  const field = relationFields[relation.kind];
  const target = field.roles
    .map((role) => getRelationReference(relation, role))
    .find((reference) => reference?.kind !== "document");
  let label = field.label;
  if (target?.source === "graph") label = labelFor(target);
  if (target?.source === "local") {
    const entity = source.payload.entities.find((entry) => matchesReference(entry, target));
    label = (entity && getEntityLabel(entity)) || `New ${entityLabels[target.kind].toLowerCase()}`;
  }
  return (
    <li className="flex items-start justify-between gap-2 py-2 text-sm">
      <div className="min-w-0 wrap-anywhere">
        <p className="font-medium">{label}</p>
        <p className="text-xs text-slate-600">
          {field.label} · {source.folder_name}
        </p>
      </div>
      <button
        type="button"
        className={actionClass}
        disabled={copied}
        onClick={onCopy}
        aria-label={copied ? undefined : `Copy ${field.label.toLowerCase()} for ${label}`}
      >
        {copied ? "Added" : "Copy"}
      </button>
    </li>
  );
}
