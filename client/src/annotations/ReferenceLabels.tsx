import { createContext, use, useEffect, useMemo, useState, type ReactNode } from "react";
import type { AnnotationEntityMatch, AnnotationPayload } from "../api/client";
import {
  entityLabels,
  getReferenceKey,
  getRelationReference,
  relationFields,
  type AnnotationReference,
} from "./model";

export type ResolveEntityLabel = (
  kind: AnnotationReference["kind"],
  id: string,
  signal: AbortSignal,
) => Promise<AnnotationEntityMatch | null>;

const ReferenceLabels = createContext<{
  labels: Record<string, string | null>;
  remember: (match: AnnotationEntityMatch) => void;
}>({ labels: {}, remember: () => undefined });

export function useReferenceLabels() {
  const { labels, remember } = use(ReferenceLabels);
  return {
    labelFor: (reference: AnnotationReference) =>
      labels[getReferenceKey(reference)] ??
      `Existing ${entityLabels[reference.kind].toLowerCase()}`,
    remember,
  };
}

export function AnnotationReferenceLabels({
  payload,
  resolve,
  children,
}: Readonly<{ payload: AnnotationPayload; resolve: ResolveEntityLabel; children: ReactNode }>) {
  const [resolved, setResolved] = useState<Record<string, string | null>>({});
  const graphReferences = new Map<string, Pick<AnnotationReference, "kind" | "id">>();
  for (const reference of [
    ...payload.entities,
    ...payload.relations.flatMap((relation) =>
      relationFields[relation.kind].roles.map((role) => getRelationReference(relation, role)),
    ),
  ]) {
    if (reference?.source === "graph" && reference.id) {
      graphReferences.set(getReferenceKey(reference), { kind: reference.kind, id: reference.id });
    }
  }
  const requests = JSON.stringify([...graphReferences.entries()]);
  useEffect(() => {
    const controller = new AbortController();
    const entries = JSON.parse(requests) as [string, Pick<AnnotationReference, "kind" | "id">][];
    for (const [key, { kind, id }] of entries) {
      void resolve(kind, id, controller.signal).then(
        (match) => {
          if (controller.signal.aborted) return;
          setResolved((previous) => ({ ...previous, [key]: match?.label ?? null }));
        },
        () => {
          // A picker label can still be displayed if this refresh fails.
        },
      );
    }
    return () => controller.abort();
  }, [requests, resolve]);

  const value = useMemo(
    () => ({
      labels: resolved,
      remember: (match: AnnotationEntityMatch) => {
        const key = getReferenceKey(match);
        setResolved((previous) => ({ ...previous, [key]: match.label }));
      },
    }),
    [resolved],
  );
  return <ReferenceLabels value={value}>{children}</ReferenceLabels>;
}
