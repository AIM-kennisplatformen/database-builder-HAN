import { expect, test, vi } from "vite-plus/test";
import { saveAnnotation } from "../../src/api/client";
import {
  fileDraftKey,
  readFileDrafts,
  saveFileDrafts,
  type FileDraft,
} from "../../src/annotations/browserDrafts";

vi.mock("../../src/api/client", () => ({ saveAnnotation: vi.fn() }));

function draft(id: string): FileDraft {
  return {
    target: { kind: "file", name: `${id}.pdf`, itemId: id, path: `${id}.pdf`, driveId: "drive" },
    payload: { entities: [], relations: [] },
    editedAt: null,
  };
}

test("reloads drafts for the active team from browser storage", () => {
  const first = draft("one");
  const second = draft("two");
  const key = fileDraftKey("team", first.target);
  const items = new Map([
    [key, JSON.stringify(first)],
    [fileDraftKey("team", second.target), "{corrupt"],
    [fileDraftKey("another-team", second.target), JSON.stringify(second)],
  ]);
  const storage = {
    length: items.size,
    key: (index: number) => [...items.keys()][index] ?? null,
    getItem: (key: string) => items.get(key) ?? null,
  };
  expect(readFileDrafts("team", storage)).toEqual({ [key]: first });
});

test("saves the rest of a batch after a conflict and only clears successful drafts", async () => {
  const first = { ...draft("one"), editedAt: "2026-01-01T10:00:00Z" };
  const failed = { ...draft("stale"), editedAt: "2026-01-01T09:00:00Z" };
  const last = draft("three");
  const save = vi.mocked(saveAnnotation);
  const response = {
    edited_at: "2026-01-01T11:00:00Z",
    edited_by: "operator",
    payload: first.payload,
  };
  save
    .mockResolvedValueOnce(response)
    .mockRejectedValueOnce(new Error("The saved annotation has changed."))
    .mockResolvedValueOnce(response);
  const controller = new AbortController();
  const onSaved = vi.fn();

  const result = await saveFileDrafts("team", [first, failed, last], controller.signal, onSaved);

  expect(result).toEqual({
    saved: 2,
    errors: { [fileDraftKey("team", failed.target)]: "The saved annotation has changed." },
  });
  expect(save.mock.calls.map((call) => [call[1], call[4]])).toEqual([
    [first.target, first.editedAt],
    [failed.target, failed.editedAt],
    [last.target, null],
  ]);
  expect(save.mock.calls[0][2].entities).toMatchObject([{ kind: "document", source: "local" }]);
  expect(onSaved.mock.calls).toEqual([[first], [last]]);
});
