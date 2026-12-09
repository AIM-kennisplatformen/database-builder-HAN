import { beforeEach, expect, test, vi } from "vite-plus/test";
import {
  getAnnotation,
  listFolderChildren,
  saveAnnotation,
  type AnnotationPayload,
} from "../../src/api/client";
import { copyDefaults, copyFolderDefaults } from "../../src/annotations/copyDefaults";

vi.mock("../../src/api/client", () => ({
  getAnnotation: vi.fn(),
  listFolderChildren: vi.fn(),
  saveAnnotation: vi.fn(),
}));

beforeEach(() => vi.resetAllMocks());

const defaults: AnnotationPayload = {
  entities: [
    { kind: "person", id: "person-1", source: "local", given_name: "Ada", metadata: [] },
    { kind: "topic", id: "unused", source: "local", topic_name: "Astronomy", metadata: [] },
  ],
  relations: [
    {
      kind: "employment",
      employee: { kind: "person", source: "local", id: "person-1" },
      employer: { kind: "organization", source: "graph", id: "lab" },
    },
    {
      kind: "interest",
      subject: { kind: "person", source: "local", id: "person-1" },
      topic: { kind: "topic", source: "graph", id: "Engineering" },
    },
  ],
};

test("fills an empty relations section with copies of only its required local entities", () => {
  const current: AnnotationPayload = {
    entities: [
      { kind: "person", id: "person-1", source: "local", given_name: "Grace", metadata: [] },
    ],
    relations: [],
  };

  expect(copyDefaults(current, defaults, "fill")).toEqual({
    entities: [
      current.entities[0],
      { kind: "person", id: "person-2", source: "local", given_name: "Ada", metadata: [] },
    ],
    relations: [
      {
        kind: "employment",
        employee: { kind: "person", source: "local", id: "person-2" },
        employer: { kind: "organization", source: "graph", id: "lab" },
      },
      {
        kind: "interest",
        subject: { kind: "person", source: "local", id: "person-2" },
        topic: { kind: "topic", source: "graph", id: "Engineering" },
      },
    ],
  });
  expect(defaults.entities[0].id).toBe("person-1");
});

test("keeps existing relation values when filling and replaces both sections in replace mode", () => {
  const current: AnnotationPayload = {
    entities: [],
    relations: [
      {
        kind: "interest",
        subject: { kind: "person", source: "graph", id: "grace" },
        topic: { kind: "topic", source: "graph", id: "Research" },
      },
    ],
  };

  expect(copyDefaults(current, defaults, "fill")).toEqual({
    entities: defaults.entities,
    relations: current.relations,
  });
  expect(copyDefaults(current, defaults, "replace")).toEqual(defaults);
});

const folder = {
  kind: "folder",
  name: "Research",
  path: "Research",
  driveId: "library",
  itemId: "folder",
} as const;
const makeResponse = (payload: AnnotationPayload) => ({
  payload,
  edited_by: "editor",
  edited_at: "2026-01-01T12:00:00Z",
});

test("saves folder templates, stages file drafts and reports individual failures", async () => {
  const list = vi.mocked(listFolderChildren);
  list
    .mockResolvedValueOnce([
      { item_id: "nested", name: "Nested", kind: "folder" },
      { item_id: "unchanged", name: "Unchanged.jpg", kind: "file" },
    ])
    .mockResolvedValueOnce([
      { item_id: "denied", name: "Denied.pdf", kind: "file" },
      { item_id: "draft", name: "Draft.pdf", kind: "file" },
    ]);
  vi.mocked(getAnnotation).mockImplementation(async (_groupId, target) => {
    if (target.kind !== "team" && target.itemId === "denied") throw new Error("Access revoked");
    return target.kind !== "team" && target.itemId === "unchanged" ? makeResponse(defaults) : null;
  });
  const write = vi.mocked(saveAnnotation);
  write.mockImplementation(async (_groupId, _target, payload) => makeResponse(payload));
  const progress = vi.fn();
  const stage = vi.fn();
  const result = await copyFolderDefaults(
    "team",
    folder,
    defaults,
    "replace",
    new AbortController().signal,
    progress,
    { get: () => undefined, stage },
  );

  expect(list.mock.calls.map((call) => call[2])).toEqual(["Research", "Research/Nested"]);
  expect(write.mock.calls.map((call) => call[1])).toEqual([
    folder,
    {
      kind: "folder",
      name: "Nested",
      path: "Research/Nested",
      driveId: "library",
      itemId: "nested",
    },
  ]);
  expect(stage).toHaveBeenCalledOnce();
  expect(stage).toHaveBeenCalledWith(
    expect.objectContaining({ itemId: "draft" }),
    expect.objectContaining({ payload: defaults, editedAt: null }),
  );
  expect(progress).toHaveBeenLastCalledWith({ processed: 5, total: 5 });
  expect(result).toEqual({
    updated: 2,
    staged: 1,
    unchanged: 1,
    failures: [{ path: "Research/Nested/Denied.pdf", message: "Access revoked" }],
    folderAnnotation: makeResponse(defaults),
  });
});

test("does not write anything if folder discovery fails", async () => {
  vi.mocked(listFolderChildren).mockRejectedValue(new Error("Folder access revoked"));
  await expect(
    copyFolderDefaults("team", folder, defaults, "replace", new AbortController().signal, vi.fn(), {
      get: () => undefined,
      stage: vi.fn(),
    }),
  ).rejects.toThrow("Folder access revoked");
  expect(saveAnnotation).not.toHaveBeenCalled();
});

const contactDefaults: AnnotationPayload = {
  entities: [
    { kind: "person", source: "local", id: "person-1", given_name: "Ada", metadata: [] },
    { kind: "contact_card", source: "local", id: "contact_card-1", mail: "ada@example.test" },
    { kind: "topic", source: "local", id: "unused-topic", topic_name: "Unused", metadata: [] },
  ],
  relations: [
    {
      kind: "contact_channel",
      contactable: { kind: "person", source: "local", id: "person-1" },
      information: { kind: "contact_card", source: "local", id: "contact_card-1" },
    },
  ],
};

test("fills the entities section when existing contact cards belong to relations", () => {
  const current: AnnotationPayload = {
    entities: [{ kind: "contact_card", source: "local", id: "contact_card-1", phone: "12345" }],
    relations: [
      {
        kind: "contact_channel",
        contactable: { kind: "organization", source: "graph", id: "lab" },
        information: { kind: "contact_card", source: "local", id: "contact_card-1" },
      },
    ],
  };
  const result = copyDefaults(current, contactDefaults, "fill");

  expect(result.entities).toEqual([
    current.entities[0],
    contactDefaults.entities[0],
    contactDefaults.entities[2],
  ]);
  expect(result.relations).toEqual(current.relations);
  expect(current.entities).toHaveLength(1);
  expect(copyDefaults(current, contactDefaults, "replace")).toEqual(contactDefaults);
});

test("copies nested contact cards with empty relations while preserving existing entities", () => {
  const current: AnnotationPayload = {
    entities: [
      { kind: "person", source: "local", id: "person-1", given_name: "Grace", metadata: [] },
    ],
    relations: [],
  };
  const result = copyDefaults(current, contactDefaults, "fill");

  expect(result.entities).toEqual([
    current.entities[0],
    { kind: "person", source: "local", id: "person-2", given_name: "Ada", metadata: [] },
    contactDefaults.entities[1],
  ]);
  expect(result.relations).toEqual([
    {
      kind: "contact_channel",
      contactable: { kind: "person", source: "local", id: "person-2" },
      information: { kind: "contact_card", source: "local", id: "contact_card-1" },
    },
  ]);
  expect(contactDefaults.relations[0]).toMatchObject({ contactable: { id: "person-1" } });
});
