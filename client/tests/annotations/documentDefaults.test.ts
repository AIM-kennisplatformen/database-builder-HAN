import { expect, test } from "vite-plus/test";
import type { AnnotationPayload, InheritedDocumentDefaults } from "../../src/api/client";
import { copyDocumentDefaults } from "../../src/annotations/documentDefaults";

const source: InheritedDocumentDefaults = {
  folder_id: "folder",
  folder_name: "Reports",
  payload: {
    entities: [
      { kind: "document", source: "local", id: "placeholder", metadata: [] },
      {
        kind: "person",
        source: "local",
        id: "person-1",
        given_name: "Helen",
        metadata: [],
        default_entity_id: "caaf10a9-df9a-46a5-a9c7-78648049729c",
      },
    ],
    relations: [
      {
        kind: "authoring",
        metadata: [],
        document: { kind: "document", source: "local", id: "placeholder" },
        person: { kind: "person", source: "local", id: "person-1" },
      },
      {
        kind: "topic_assignment",
        subject: { kind: "document", source: "local", id: "placeholder" },
        topic: { kind: "topic", source: "graph", id: "energy" },
      },
    ],
  },
};

const suggestions = source.payload.relations.map((relation) => ({ source, relation }));

test("copies a chosen relation, binds it to the file, and keeps existing draft fields", () => {
  const draft: AnnotationPayload = {
    entities: [
      {
        kind: "document",
        source: "local",
        id: "my-document",
        title: "Existing title",
        metadata: [],
      },
      {
        kind: "person",
        source: "local",
        id: "person-1",
        given_name: "Different person",
        metadata: [],
      },
    ],
    relations: [],
  };

  const updated = copyDocumentDefaults(draft, [suggestions[0]]);
  expect(updated.entities.slice(0, 2)).toEqual(draft.entities);
  expect(updated.entities[2]).toMatchObject({
    given_name: "Helen",
    default_entity_id: "caaf10a9-df9a-46a5-a9c7-78648049729c",
  });
  expect(updated.entities[2].id).not.toBe("person-1");
  expect(updated.relations).toEqual([
    {
      kind: "authoring",
      metadata: [],
      document: { kind: "document", source: "local", id: "my-document" },
      person: { kind: "person", source: "local", id: updated.entities[2].id },
    },
  ]);
  expect(draft.relations).toEqual([]);
});

test("copies remaining suggestions without overwriting an already-copied relation or entity", () => {
  const empty: AnnotationPayload = { entities: [], relations: [] };
  const existing = copyDocumentDefaults(empty, [suggestions[0]]);
  const edited = {
    ...existing,
    entities: existing.entities.map((entity) =>
      entity.kind === "person" ? { ...entity, given_name: "Helena" } : entity,
    ),
  };

  const all = copyDocumentDefaults(edited, suggestions);
  expect(all.entities).toEqual(edited.entities);
  expect(all.relations.map((relation) => relation.kind)).toEqual(["authoring", "topic_assignment"]);
  expect(copyDocumentDefaults(all, suggestions)).toBe(all);
});
