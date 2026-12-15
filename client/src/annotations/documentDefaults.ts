import type { AnnotationPayload, InheritedDocumentDefaults } from "../api/client";
import {
  getFileDocument,
  getRelationReference,
  matchesReference,
  relationFields,
  setRelationReference,
  type AnnotationEntity,
  type AnnotationRelation,
  type RelationKind,
} from "./model";

export const documentDefaultRelationKinds: readonly RelationKind[] = [
  "project_material",
  "document_contribution",
  "authoring",
  "topic_assignment",
];

export type DocumentDefaultSuggestion = {
  source: InheritedDocumentDefaults;
  relation: AnnotationRelation;
};

export function copyDocumentDefaults(
  current: AnnotationPayload,
  suggestions: readonly DocumentDefaultSuggestion[],
): AnnotationPayload {
  const document = getFileDocument(current.entities);
  const entities = [...current.entities];
  const relations = [...current.relations];

  for (const suggestion of suggestions) {
    const { relation: copied, entities: requiredEntities } = bindDefaultToDocument(
      suggestion,
      document,
    );
    if (relations.some((existing) => sameRelation(existing, copied))) continue;
    relations.push(copied);
    for (const entity of requiredEntities) {
      if (!entities.some((entry) => matchesReference(entry, entity))) entities.push(entity);
    }
  }

  if (relations.length === current.relations.length) return current;
  if (!entities.includes(document)) entities.push(document);
  return { entities, relations };
}

function bindDefaultToDocument(
  { source, relation }: DocumentDefaultSuggestion,
  document: AnnotationEntity,
) {
  let copied = relation;
  const entities: AnnotationEntity[] = [];
  for (const role of relationFields[relation.kind].roles) {
    const reference = getRelationReference(relation, role);
    if (reference?.kind === "document") {
      copied = setRelationReference(copied, role, document);
      continue;
    }
    if (reference?.source !== "local") continue;
    const entity = source.payload.entities.find((entry) => matchesReference(entry, reference));
    if (!entity) continue;
    const identity = "default_entity_id" in entity && entity.default_entity_id;
    const id = `default/${identity || JSON.stringify([source.folder_id, entity.id])}`;
    entities.push({ ...entity, id });
    copied = setRelationReference(copied, role, { ...reference, id });
  }
  return { relation: copied, entities };
}

function sameRelation(left: AnnotationRelation, right: AnnotationRelation) {
  return (
    left.kind === right.kind &&
    relationFields[left.kind].roles.every((role) => {
      const first = getRelationReference(left, role);
      const second = getRelationReference(right, role);
      return first && second && matchesReference(first, second);
    })
  );
}
