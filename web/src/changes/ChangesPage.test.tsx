import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setCsrfToken } from "../api/client";
import type { ChangeEntry, ChangePreview } from "../api/types";
import { ChangeReview } from "./ChangeReview";
import { ChangeDetail, ChangesPage, typeLabel } from "./ChangesPage";
import { clearPending, getPending } from "./changeStore";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const entries: ChangeEntry[] = [
  { change_id: "b".repeat(32), at: "2026-11-24T12:05:00Z", path: "_bmad/custom/config.toml", kind: "revert", op: "modify", added: 1, removed: 1, impact: "normal", reverts: "a".repeat(32), new_sha256: "1".repeat(64), current_sha256: "1".repeat(64), changed_since: false },
  { change_id: "a".repeat(32), at: "2026-11-24T12:00:00Z", path: ".claude/agents/developer.md", kind: "text", op: "create", added: 3, removed: 0, impact: "high", reverts: null, new_sha256: "2".repeat(64), current_sha256: "3".repeat(64), changed_since: true },
];

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

let location = "";
function Probe() {
  const loc = useLocation();
  location = loc.pathname + loc.search;
  return null;
}

describe("ChangesPage", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn();

  beforeEach(() => {
    // ส่วนข้อเสนอ CLAUDE.md (story 5-2) และ GitStatusPanel (story 8-1) โหลดของตัวเอง — test ในไฟล์นี้ตรวจเฉพาะประวัติ
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
      url === "/api/claude-md/proposals"
        ? Promise.resolve(json(200, { ok: true, data: { path: "CLAUDE.md", exists: true, base_sha256: null, issues: [], blocks: [], agentGuards: [], command: "" } }))
        : url === "/api/git/status"
          ? Promise.resolve(json(200, { ok: true, data: { badgeState: "clean", studioDirtyCount: 0, submodulePointerChanged: false, repos: [] } }))
          : fetchMock(url, init),
    );
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener: () => undefined, removeEventListener: () => undefined }));
    fetchMock.mockReset();
    setCsrfToken("csrf");
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    clearPending();
    vi.unstubAllGlobals();
  });

  async function render(url: string) {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={[url]}>
          <Routes>
            <Route path="/changes" element={<ChangesPage />} />
            <Route path="/changes/review" element={<ChangeReview />} />
            <Route path="/changes/:changeId" element={<ChangeDetail />} />
          </Routes>
          <Probe />
        </MemoryRouter>,
      );
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
  const text = () => container.textContent ?? "";
  const button = (label: string) => [...container.querySelectorAll("button")].find((b) => b.textContent?.includes(label));

  it("labels change types", () => {
    expect(typeLabel({ kind: "text", op: "modify" })).toBe("Modify");
    expect(typeLabel({ kind: "text", op: "create" })).toBe("Create");
    expect(typeLabel({ kind: "text", op: "delete" })).toBe("Delete (archived)");
    expect(typeLabel({ kind: "revert", op: "modify" })).toBe("Revert");
  });

  it("lists entries newest first with time, type, stats, diff link and revert", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: entries }));
    await render("/changes");
    const paths = [...container.querySelectorAll(".change-item__path")].map((p) => p.textContent);
    expect(paths).toEqual(["_bmad/custom/config.toml", ".claude/agents/developer.md"]);
    expect(text()).toContain("Revert");
    expect(text()).toContain("Create");
    expect(text()).toContain("+3 −0 lines");
    expect(text()).toContain("File was modified again after this entry");
    expect([...container.querySelectorAll(".change-item")][1].querySelector(`a[href="/changes/${"a".repeat(32)}"]`)?.textContent).toBe("View diff");
    expect(container.querySelectorAll("time")[0].getAttribute("dateTime")).toBe("2026-11-24T12:05:00Z");
  });

  it("shows the empty state when nothing was written", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: [] }));
    await render("/changes");
    expect(text()).toContain("No changes yet");
  });

  it("revert creates a revert ChangeRequest through the same review/confirm flow", async () => {
    const preview: ChangePreview = {
      preview_id: "c".repeat(32), path: ".claude/agents/developer.md", kind: "revert", op: "delete", impact: "high",
      confirm_phrase: "developer", base_sha256: "3".repeat(64), proposed_sha256: null,
      diff: { hunks: [], added: 0, removed: 3 },
      warnings: [{ code: "changed_since", error: "The file was edited after this entry — reverting overwrites those edits too" }],
      errors: [], confirm_token: "1.x", expires_at: "t",
    };
    fetchMock.mockResolvedValueOnce(json(200, { ok: true, data: entries })).mockResolvedValueOnce(json(200, { ok: true, data: preview }));
    await render("/changes");
    const revert = [...container.querySelectorAll(".change-item")][1].querySelector("button")!;
    await act(async () => {
      revert.click();
      await new Promise((r) => setTimeout(r, 0));
    });
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe("/api/changes/preview");
    expect(JSON.parse(init.body)).toEqual({
      kind: "revert", target: ".claude/agents/developer.md", payload: { change_id: "a".repeat(32) }, base_sha256: "3".repeat(64),
    });
    expect(location).toBe("/changes/review?step=review");
    expect(text()).toContain("The file was edited after this entry — reverting overwrites those edits too");
    expect(text()).toContain("Move to backup");
    expect(getPending()?.returnTo).toBe("/changes");
    await act(async () => {
      button("Next: Confirm")!.click();
    });
    expect(button("Revert file")).toBeTruthy();
    expect(text()).toContain("This file will be moved to backup");
    expect(text()).toContain("reverting overwrites those edits too");
  });

  it("shows the server error when a revert preview fails", async () => {
    fetchMock
      .mockResolvedValueOnce(json(200, { ok: true, data: entries }))
      .mockResolvedValueOnce(json(410, { ok: false, code: "backup_missing", error: "The backup file for this entry was not found" }));
    await render("/changes");
    await act(async () => {
      button("Revert this file")!.click();
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(text()).toContain("The backup file for this entry was not found");
    expect(location).toBe("/changes");
  });

  it("detail page shows the read-only diff", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: {
      change_id: "a".repeat(32), path: "_bmad/custom/config.toml", op: "modify", kind: "text", at: "2026-11-24T12:00:00Z",
      diff: { added: 1, removed: 1, hunks: [{ old_start: 1, old_lines: 1, new_start: 1, new_lines: 1, lines: [
        { type: "del", old: 1, new: null, text: "x = 1", spans: [[4, 5]] },
        { type: "add", old: null, new: 1, text: "x = 2", spans: [[4, 5]] },
      ] }] },
    } }));
    await render(`/changes/${"a".repeat(32)}`);
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/changes/${"a".repeat(32)}`);
    expect(text()).toContain("Read-only");
    expect(text()).toContain("x = 2");
    expect(button("Write file")).toBeUndefined();
    expect(button("Revert file")).toBeUndefined();
  });

  it("detail page handles an unknown id", async () => {
    fetchMock.mockResolvedValue(json(404, { ok: false, code: "change_not_found", error: "This entry is not in the history" }));
    await render("/changes/zzz");
    expect(text()).toContain("Change entry not found");
  });

  it("detail page offers retry for non-404 errors and links a revert to the entry it undid", async () => {
    fetchMock
      .mockResolvedValueOnce(json(410, { ok: false, code: "diff_unavailable", error: "Not enough data to show a diff for this entry" }))
      .mockResolvedValueOnce(json(410, { ok: false, code: "diff_unavailable", error: "Not yet" }));
    await render(`/changes/${"a".repeat(32)}`);
    expect(text()).toContain("Unable to load diff for this entry");
    await act(async () => {
      button("Retry")!.click();
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    act(() => root.unmount());
    root = createRoot(container);
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(json(200, { ok: true, data: entries }));
    await render("/changes");
    expect(container.querySelector(`a[href="/changes/${"a".repeat(32)}"]`)).toBeTruthy();
    expect(text()).toContain("Reverts an earlier change");
  });
});
