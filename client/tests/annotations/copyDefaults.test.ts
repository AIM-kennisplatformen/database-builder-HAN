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

test("copies to the folder and descendants and reports individual failures", async () => {
  const list = vi.mocked(listFolderChildren);
  list
    .mockResolvedValueOnce([
      { item_id: "nested", name: "Nested", kind: "folder" },
      { item_id: "unchanged", name: "Unchanged.jpg", kind: "file" },
    ])
    .mockResolvedValueOnce([{ item_id: "denied", name: "Denied.pdf", kind: "file" }]);
  vi.mocked(getAnnotation).mockImplementation(async (_groupId, target) =>
    target.kind !== "team" && target.itemId === "unchanged" ? makeResponse(defaults) : null,
  );
  const write = vi.mocked(saveAnnotation);
  write.mockImplementation(async (_groupId, target, payload) => {
    if (target.kind !== "team" && target.itemId === "denied") throw new Error("Access revoked");
    return makeResponse(payload);
  });
  const progress = vi.fn();
  const result = await copyFolderDefaults(
    "team",
    folder,
    defaults,
    "replace",
    new AbortController().signal,
    progress,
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
    {
      kind: "file",
      name: "Denied.pdf",
      path: "Research/Nested/Denied.pdf",
      driveId: "library",
      itemId: "denied",
    },
  ]);
  expect(progress).toHaveBeenLastCalledWith({ processed: 4, total: 4 });
  expect(result).toEqual({
    updated: 2,
    unchanged: 1,
    failures: [{ path: "Research/Nested/Denied.pdf", message: "Access revoked" }],
    folderAnnotation: makeResponse(defaults),
  });
});

test("does not write anything if folder discovery fails", async () => {
  vi.mocked(listFolderChildren).mockRejectedValue(new Error("Folder access revoked"));
  await expect(
    copyFolderDefaults("team", folder, defaults, "replace", new AbortController().signal, vi.fn()),
  ).rejects.toThrow("Folder access revoked");
  expect(saveAnnotation).not.toHaveBeenCalled();
});
