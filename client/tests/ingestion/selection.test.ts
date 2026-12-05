import { expect, test, vi } from "vite-plus/test";
import { listFolderChildren } from "../../src/api/client";
import {
  buildIngestionRequest,
  resolveSelection,
  updateSelection,
} from "../../src/ingestion/selection";

vi.mock("../../src/api/client", () => ({ listFolderChildren: vi.fn() }));

test("resolves selected descendants with file and folder exclusions", async () => {
  const loadFolder = vi.mocked(listFolderChildren);
  loadFolder.mockImplementation(async (_groupId, driveId, path) => {
    expect(driveId).toBe("library");
    if (path === "") {
      return [
        { item_id: "1", name: "Skip.pdf", kind: "file" },
        { item_id: "2", name: "Private", kind: "folder" },
        { item_id: "3", name: "Unopened", kind: "folder" },
        { item_id: "4", name: "Photo.jpg", kind: "file" },
      ];
    }
    expect(path).toBe("Unopened");
    return [{ item_id: "5", name: "Report.docx", kind: "file" }];
  });

  const rules = [
    { driveId: "library", path: "", kind: "folder", selected: true },
    { driveId: "library", path: "Skip.pdf", kind: "file", selected: false },
    { driveId: "library", path: "Private", kind: "folder", selected: false },
    { driveId: "library", path: "Private/Include.txt", kind: "file", selected: true },
    { driveId: "other", path: "Notes.md", kind: "file", selected: true },
  ] as const;
  const files = await resolveSelection("team", [...rules], new AbortController().signal);

  expect(buildIngestionRequest(files)).toEqual({
    include: [
      { drive_id: "library", paths: ["Unopened/Report.docx", "Private/Include.txt"], depth: 1 },
      { drive_id: "other", paths: ["Notes.md"], depth: 1 },
    ],
  });
  expect(loadFolder.mock.calls.map(([, , path]) => path)).toEqual(["", "Unopened"]);
});

test("deselecting the parent clears descendant rules without building an all-drive request", async () => {
  const root = { driveId: "library", path: "", kind: "folder" } as const;
  const selection = [
    { ...root, selected: true },
    { driveId: "library", path: "Private", kind: "folder", selected: false },
    { driveId: "library", path: "Private/Include.txt", kind: "file", selected: true },
  ] as const;
  const cleared = updateSelection([...selection], { ...root, selected: false });
  const files = await resolveSelection("team", cleared, new AbortController().signal);

  expect(files).toEqual([]);
  expect(() => buildIngestionRequest(files)).toThrow("Select at least one supported file");
});
