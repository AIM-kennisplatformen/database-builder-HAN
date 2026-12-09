import { expect, test } from "vite-plus/test";
import type { AnnotationPayload } from "../../src/api/client";
import {
  addRelation,
  getEntityRelationRoles,
  getFileDocument,
  relationFields,
  removeRelation,
  setRelationReference,
  type RelationKind,
} from "../../src/annotations/model";

test("the file document reuses its saved local ID and skips IDs used by other local entities", () => {
  const other: AnnotationPayload["entities"][number] = {
    kind: "person",
    id: "document-1",
    source: "local",
    metadata: [],
  };
  const existing: AnnotationPayload["entities"][number] = {
    kind: "document",
    id: "existing",
    source: "graph",
    metadata: [],
  };
  const document = getFileDocument([other, existing]);
  expect(document).toMatchObject({ kind: "document", id: "document-2", source: "local" });
  expect(getFileDocument([other, existing, document])).toBe(document);
});

test("a document offers only its compatible roles and anchors a new relation by reference", () => {
  const document = { ...getFileDocument([]), title: "Report" };
  const options = getEntityRelationRoles(document, ["employment", "authoring", "topic_assignment"]);
  expect(options.map(({ kind, role }) => [kind, role.name])).toEqual([
    ["authoring", "document"],
    ["topic_assignment", "subject"],
  ]);
  const [{ role }] = options;
  const result = addRelation({ entities: [document], relations: [] }, "authoring", {
    role,
    entity: document,
  });
  expect(result.relations[0]).toEqual({
    kind: "authoring",
    document: { kind: "document", id: document.id, source: "local" },
    person: { kind: "person", id: "", source: "local" },
    metadata: [],
  });
});

test("adding contact channels creates a distinct local contact card for each relation", () => {
  const initial: AnnotationPayload = {
    entities: [{ kind: "person", source: "local", id: "contact_card-1", metadata: [] }],
    relations: [],
  };
  const first = addRelation(initial, "contact_channel");
  const second = addRelation(first, "contact_channel");

  expect(initial.entities).toHaveLength(1);
  expect(initial.relations).toEqual([]);
  expect(first.entities).toHaveLength(2);
  expect(first.relations).toHaveLength(1);
  expect(second.entities).toEqual([
    initial.entities[0],
    { kind: "contact_card", source: "local", id: "contact_card-2" },
    { kind: "contact_card", source: "local", id: "contact_card-3" },
  ]);
  expect(second.relations).toEqual([
    {
      kind: "contact_channel",
      information: { kind: "contact_card", source: "local", id: "contact_card-2" },
      contactable: { kind: "person", source: "local", id: "" },
    },
    {
      kind: "contact_channel",
      information: { kind: "contact_card", source: "local", id: "contact_card-3" },
      contactable: { kind: "person", source: "local", id: "" },
    },
  ]);
});

test("adding other relation kinds keeps the entity collection intact", () => {
  const initial: AnnotationPayload = {
    entities: [{ kind: "topic", source: "local", id: "topic-1", metadata: [] }],
    relations: [],
  };
  for (const kind of Object.keys(relationFields) as RelationKind[]) {
    if (kind === "contact_channel") continue;
    const result = addRelation(initial, kind);
    expect(result.entities).toEqual(initial.entities);
    expect(result.relations).toHaveLength(1);
    expect(result.relations[0].kind).toBe(kind);
  }
});

test.each(["person", "project", "organization"] as const)(
  "contact channels allow a %s owner",
  (kind) => {
    const payload = addRelation({ entities: [], relations: [] }, "contact_channel");
    const role = relationFields.contact_channel.roles.find((entry) => entry.name === "contactable");
    expect(role).toBeDefined();
    if (!role) throw new Error("Contact owner role is missing");
    const reference = { kind, source: "graph", id: `${kind}-owner` } as const;
    const relation = setRelationReference(payload.relations[0], role, reference);
    expect(relation).toMatchObject({ contactable: reference });
  },
);

test("removing a contact channel removes its card and preserves other relations and entities", () => {
  const initial: AnnotationPayload = {
    entities: [{ kind: "person", source: "local", id: "person-1", metadata: [] }],
    relations: [
      {
        kind: "employment",
        employee: { kind: "person", source: "local", id: "person-1" },
        employer: { kind: "organization", source: "graph", id: "lab" },
      },
    ],
  };
  const withFirst = addRelation(initial, "contact_channel");
  const withBoth = addRelation(withFirst, "contact_channel");
  const result = removeRelation(withBoth, 1);

  expect(result.entities).toEqual([initial.entities[0], withBoth.entities[2]]);
  expect(result.relations).toEqual([initial.relations[0], withBoth.relations[2]]);
  expect(withBoth.entities).toHaveLength(3);
  expect(withBoth.relations).toHaveLength(3);
  expect(removeRelation(result, 0).entities).toEqual(result.entities);
});
