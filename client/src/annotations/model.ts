import type { AnnotationEntityKind, AnnotationPayload } from "../api/client";

export type AnnotationEntity = AnnotationPayload["entities"][number];
export type AnnotationRelation = AnnotationPayload["relations"][number];
export type EntityKind = AnnotationEntity["kind"];
export type RelationKind = AnnotationRelation["kind"];
export type AnnotationReference<Kind extends AnnotationEntityKind = AnnotationEntityKind> = Pick<
  AnnotationEntity,
  "id" | "source"
> & { kind: Kind };

export const entityLabels: Record<AnnotationEntityKind, string> = {
  person: "Person",
  contact_card: "Contact card",
  project: "Project",
  document: "Document",
  topic: "Topic",
  organization: "Organization",
};

export function createEntity<Kind extends EntityKind>(
  kind: Kind,
  id: string,
  source: AnnotationReference["source"],
): AnnotationEntity {
  if (kind === "contact_card") return { kind, id, source };
  return { kind, id, source, metadata: [] };
}

export function getEntityLabel(entity: AnnotationEntity) {
  switch (entity.kind) {
    case "person":
      return [entity.given_name, entity.surname].filter(Boolean).join(" ");
    case "contact_card":
      return entity.mail || entity.phone || entity.website;
    case "project":
      return entity.project_name || entity.project_id_manual;
    case "document":
      return entity.title;
    case "topic":
      return entity.topic_name;
  }
}

type RoleName =
  | "information"
  | "contactable"
  | "employee"
  | "employer"
  | "parent"
  | "child"
  | "project"
  | "document"
  | "person"
  | "topic"
  | "subject";

export type RelationRole = {
  name: RoleName;
  label: string;
  kinds: readonly AnnotationEntityKind[];
  ownsEntity?: EntityKind;
};

const projectRole = { name: "project", label: "Project", kinds: ["project"] } as const;
const documentRole = { name: "document", label: "Document", kinds: ["document"] } as const;
const personRole = { name: "person", label: "Person", kinds: ["person"] } as const;
const topicRoles: RelationRole[] = [
  { name: "topic", label: "Topic", kinds: ["topic"] },
  { name: "subject", label: "Subject", kinds: ["person", "project", "document"] },
];

export const relationFields: Record<RelationKind, { label: string; roles: RelationRole[] }> = {
  contact_channel: {
    label: "Contact channel",
    roles: [
      { name: "contactable", label: "Contact owner", kinds: ["person", "project", "organization"] },
      {
        name: "information",
        label: "Contact card",
        kinds: ["contact_card"],
        ownsEntity: "contact_card",
      },
    ],
  },
  employment: {
    label: "Employment",
    roles: [
      { name: "employee", label: "Employee", kinds: ["person"] },
      { name: "employer", label: "Employer", kinds: ["organization"] },
    ],
  },
  project_structure: {
    label: "Project structure",
    roles: [
      { name: "parent", label: "Parent project", kinds: ["project"] },
      { name: "child", label: "Child project", kinds: ["project"] },
    ],
  },
  project_material: { label: "Project material", roles: [projectRole, documentRole] },
  document_contribution: { label: "Document contribution", roles: [documentRole, personRole] },
  authoring: { label: "Authoring", roles: [documentRole, personRole] },
  project_participation: { label: "Project participation", roles: [projectRole, personRole] },
  project_management: { label: "Project management", roles: [projectRole, personRole] },
  topic_assignment: { label: "Topic assignment", roles: topicRoles },
  competency: { label: "Competency", roles: topicRoles },
  interest: { label: "Interest", roles: topicRoles },
  responsibility: { label: "Responsibility", roles: topicRoles },
};

const relationOwnedKinds = new Set(
  Object.values(relationFields).flatMap(({ roles }) =>
    roles.flatMap((role) => (role.ownsEntity ? [role.ownsEntity] : [])),
  ),
);
const editableEntityKinds: EntityKind[] = [
  "person",
  "contact_card",
  "project",
  "document",
  "topic",
];
export const entityKinds = editableEntityKinds.filter((kind) => !relationOwnedKinds.has(kind));

export function isRelationOwnedEntity(entity: AnnotationEntity) {
  return relationOwnedKinds.has(entity.kind);
}

function emptyReference<Kind extends AnnotationEntityKind>(kind: Kind): AnnotationReference<Kind> {
  return { kind, source: "local", id: "" };
}

export function createRelation(kind: RelationKind): AnnotationRelation {
  switch (kind) {
    case "contact_channel":
      return {
        kind,
        information: emptyReference("contact_card"),
        contactable: emptyReference("person"),
      };
    case "employment":
      return { kind, employee: emptyReference("person"), employer: emptyReference("organization") };
    case "project_structure":
      return { kind, parent: emptyReference("project"), child: emptyReference("project") };
    case "project_material":
      return {
        kind,
        project: emptyReference("project"),
        document: emptyReference("document"),
        metadata: [],
      };
    case "document_contribution":
    case "authoring":
      return {
        kind,
        document: emptyReference("document"),
        person: emptyReference("person"),
        metadata: [],
      };
    case "project_participation":
    case "project_management":
      return {
        kind,
        project: emptyReference("project"),
        person: emptyReference("person"),
        metadata: [],
      };
    default:
      return { kind, topic: emptyReference("topic"), subject: emptyReference("person") };
  }
}

export function getRelationReference(relation: AnnotationRelation, role: RelationRole) {
  const fields: Partial<Record<RoleName, AnnotationReference>> = relation;
  return fields[role.name];
}

export function setRelationReference(
  relation: AnnotationRelation,
  role: RelationRole,
  reference: AnnotationReference,
): AnnotationRelation {
  if (!role.kinds.includes(reference.kind)) return relation;
  const { kind, id, source } = reference;
  return { ...relation, [role.name]: { kind, id, source } };
}

export function hasIncompleteRelation(
  relations: AnnotationRelation[],
  entities: AnnotationEntity[],
) {
  return relations.some((relation) =>
    relationFields[relation.kind].roles.some((role) => {
      const reference = getRelationReference(relation, role);
      if (!reference?.id) return true;
      return (
        reference.source === "local" &&
        !entities.some((entity) => matchesReference(entity, reference))
      );
    }),
  );
}

export function matchesReference(left: AnnotationReference, right: AnnotationReference) {
  return left.kind === right.kind && left.id === right.id && left.source === right.source;
}

export function getReferenceKey(reference: AnnotationReference) {
  return JSON.stringify([reference.source, reference.kind, reference.id]);
}

export function getEntityRelationRoles(
  entity: AnnotationReference,
  kinds: readonly RelationKind[],
) {
  return kinds.flatMap((kind) =>
    relationFields[kind].roles
      .filter((role) => !role.ownsEntity && role.kinds.includes(entity.kind))
      .map((role) => ({ kind, role })),
  );
}

export function referencesEntity(relation: AnnotationRelation, entity: AnnotationReference) {
  return relationFields[relation.kind].roles.some((role) => {
    const reference = getRelationReference(relation, role);
    return reference && matchesReference(reference, entity);
  });
}

export function getFileDocument(entities: AnnotationEntity[]) {
  return (
    entities.find((entity) => entity.kind === "document" && entity.source === "local") ??
    createEntity("document", getNextLocalId("document", entities), "local")
  );
}

export function getNextLocalId(kind: EntityKind, entities: AnnotationEntity[]) {
  const ids = new Set(
    entities.filter((entity) => entity.source === "local").map((entity) => entity.id),
  );
  let suffix = 1;
  while (ids.has(`${kind}-${suffix}`)) suffix += 1;
  return `${kind}-${suffix}`;
}

export function addRelation(
  payload: AnnotationPayload,
  kind: RelationKind,
  anchor?: { role: RelationRole; entity: AnnotationReference },
): AnnotationPayload {
  const entities = [...payload.entities];
  let relation = createRelation(kind);
  if (anchor) relation = setRelationReference(relation, anchor.role, anchor.entity);
  for (const role of relationFields[kind].roles) {
    if (!role.ownsEntity) continue;
    const id = getNextLocalId(role.ownsEntity, entities);
    entities.push(createEntity(role.ownsEntity, id, "local"));
    relation = setRelationReference(relation, role, { kind: role.ownsEntity, id, source: "local" });
  }
  return { entities, relations: [...payload.relations, relation] };
}

export function removeRelation(payload: AnnotationPayload, index: number): AnnotationPayload {
  const removed = payload.relations[index];
  const relations = payload.relations.filter((_, row) => row !== index);
  const ownedReferences = relationFields[removed.kind].roles.flatMap((role) => {
    const reference = getRelationReference(removed, role);
    return role.ownsEntity && reference ? [reference] : [];
  });
  const entities = payload.entities.filter((entity) => {
    if (!ownedReferences.some((reference) => matchesReference(entity, reference))) return true;
    return relations.some((relation) =>
      relationFields[relation.kind].roles.some((role) => {
        const reference = getRelationReference(relation, role);
        return reference && matchesReference(entity, reference);
      }),
    );
  });
  return { entities, relations };
}
