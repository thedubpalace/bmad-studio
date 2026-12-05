import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setCsrfToken } from "../api/client";
import type { ChangePreview, ClaudeMdProposals } from "../api/types";
import { ChangeReview } from "./ChangeReview";
import { ChangesPage } from "./ChangesPage";
import { clearPending, getPending } from "./changeStore";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const diff = {
  hunks: [{ old_start: 22, old_lines: 1, new_start: 22, new_lines: 2, lines: [
    { type: "context" as const, old: 22, new: 22, text: "- `designReady != true` → หยุด", spans: [] },
    { type: "add" as const, old: null, new: 23, text: "  - ยกเว้นเมื่อ flow ปิดขั้น `ux-design`", spans: [] },
  ] }],
  added: 1, removed: 0, truncated: false, old_eof_newline: true, new_eof_newline: true,
};

const data: ClaudeMdProposals = {
  path: "CLAUDE.md", exists: true, base_sha256: "c".repeat(64), issues: [], command: "uv run …",
  blocks: [{ block: "flow-resolver-rule", state: "missing" }, { block: "dispatch-table", state: "applied" }],
  agentGuards: [
    { agent: "developer", path: ".claude/agents/developer.md", sha256: "d".repeat(64), state: "suggested", diff,
      guards: [{ line: 22, flag: "designReady", stage: "ux-design", text: "- `designReady != true` → หยุด", applied: false }] },
  ],
};

const preview: ChangePreview = {
  preview_id: "p".repeat(32), path: "CLAUDE.md", kind: "claude-md", op: "modify", impact: "high", confirm_phrase: "CLAUDE.md",
  base_sha256: "c".repeat(64), proposed_sha256: "e".repeat(64), diff: { ...diff, hunks: [] }, warnings: [], errors: [],
  confirm_token: "t", expires_at: "2026-11-26T12:00:00Z",
};

let location = "";
let previewStale = false;
function Probe() {
  const loc = useLocation();
  location = loc.pathname + loc.search;
  return null;
}

describe("ClaudeMdProposals (/changes)", () => {
  let container: HTMLDivElement;
  let root: Root;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  let proposals: ClaudeMdProposals = data;

  beforeEach(() => {
    calls.length = 0;
    proposals = data;
    previewStale = false;
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener: () => undefined, removeEventListener: () => undefined }));
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      if (url === "/api/claude-md/proposals") return Promise.resolve(json(200, { ok: true, data: proposals }));
      if (url === "/api/changes") return Promise.resolve(json(200, { ok: true, data: [] }));
      if (url === "/api/changes/preview") {
        return Promise.resolve(previewStale
          ? json(409, { ok: false, code: "suggestion_stale", error: "Stale" })
          : json(200, { ok: true, data: preview }));
      }
      return Promise.resolve(json(404, { ok: false, code: "not_found", error: "x" }));
    });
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

  async function render(url = "/changes") {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={[url]}>
          <Routes>
            <Route path="/changes" element={<ChangesPage />} />
            <Route path="/changes/review" element={<ChangeReview />} />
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
  const buttons = (label: string) => [...container.querySelectorAll("button")].filter((b) => b.textContent?.includes(label));
  async function click(el: Element | undefined) {
    if (!el) throw new Error("missing element");
    await act(async () => {
      el.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 0));
    });
  }

  it("shows each block with its state and the untouched-text note", async () => {
    await render();
    expect(text()).toContain("CLAUDE.md Flow Binding Proposals");
    expect(text()).toContain("Content outside markers");
    expect(text()).toContain("Resolver rule");
    expect(text()).toContain("Not applied");
    expect(text()).toContain("Applied");
    expect(text()).toContain("No changes yet"); // ส่วนประวัติยังอยู่ (ว่าง)
  });

  it("an applied block's button is disabled with a visible reason and makes no request", async () => {
    await render();
    const applied = buttons("View diff")[1];
    expect(applied.getAttribute("aria-disabled")).toBe("true");
    const reason = document.getElementById(applied.getAttribute("aria-describedby") ?? "");
    expect(reason?.textContent).toContain("Block already matches what bmad-studio generates");
    await click(applied);
    expect(calls.some((c) => c.url === "/api/changes/preview")).toBe(false);
  });

  it("View diff opens a claude-md preview (block only, no text) and the high-impact review", async () => {
    await render();
    await click(buttons("View diff")[0]);
    const sent = calls.find((c) => c.url === "/api/changes/preview");
    expect(JSON.parse(String(sent?.init?.body))).toEqual({
      kind: "claude-md", target: "CLAUDE.md", payload: { block: "flow-resolver-rule" }, base_sha256: "c".repeat(64),
    });
    expect(location).toBe("/changes/review?step=review");
    expect(getPending()?.preview.impact).toBe("high");
    expect(text()).toContain("Content outside markers");
    expect(text()).toContain("High impact");
  });

  it("stale and invalid states", async () => {
    proposals = { ...data, issues: [{ code: "claude_md_marker_duplicate", error: "Line 3: duplicate dispatch-table block" }],
      blocks: [{ block: "flow-resolver-rule", state: "invalid" }, { block: "dispatch-table", state: "invalid" }] };
    await render();
    expect(text()).toContain("Invalid markers");
    expect(text()).toContain("Line 3: duplicate dispatch-table block");
    expect(buttons("View diff").slice(0, 2).every((b) => b.getAttribute("aria-disabled") === "true")).toBe(true);
    act(() => root.unmount());
    root = createRoot(container);
    proposals = { ...data, blocks: [{ block: "flow-resolver-rule", state: "stale" }, { block: "dispatch-table", state: "missing" }] };
    await render();
    expect(text()).toContain("Out of date");
    expect(text()).toContain("agent list changed");
    expect(buttons("View diff")[0].getAttribute("aria-disabled")).toBe("false");
  });

  it("defect-tracking block (story 9-1) is listed and opens a claude-md preview with only the block name", async () => {
    proposals = { ...data, memoryRootConfigured: false,
      blocks: [...data.blocks, { block: "defect-tracking", state: "missing" }] };
    await render();
    expect(text()).toContain("Defect tracking");
    expect(text()).toContain("bmad-studio:defect-tracking");
    expect(text()).toContain("BMAD_STUDIO_AGENT_MEMORY_ROOT is not set");
    await click(buttons("View diff")[2]);
    const posted = calls.filter((c) => c.init?.method === "POST");
    expect(posted).toHaveLength(1);
    expect(JSON.parse(String(posted[0].init?.body))).toEqual({
      kind: "claude-md", target: "CLAUDE.md", payload: { block: "defect-tracking" }, base_sha256: "c".repeat(64),
    });
  });

  it("no memory-root hint when it is configured", async () => {
    proposals = { ...data, memoryRootConfigured: true };
    await render();
    expect(text()).not.toContain("BMAD_STUDIO_AGENT_MEMORY_ROOT");
  });

  it("a guard mixed with another gate shows the manual-split state and no diff", async () => {
    proposals = { ...data, agentGuards: [{ agent: "mixed", path: ".claude/agents/mixed.md", sha256: null, state: "manual", diff: null,
      guards: [{ line: 4, flag: "designReady", stage: "ux-design", text: "- `planReady != true` และ designReady != true", applied: false,
        manual: true, otherGates: ["planReady"] }] }] };
    await render();
    expect(text()).toContain("Manual split required");
    expect(text()).toContain("guards other gates (planReady)");
    expect(buttons("View diff")).toHaveLength(2); // เฉพาะสอง block ของ CLAUDE.md
  });

  it("agent guard suggestion opens an agent ChangeRequest (story 7-4) and only sends the sha it saw", async () => {
    await render();
    expect(text()).toContain("Agent Guard Suggestions");
    expect(text()).toContain("Line 22");
    expect(text()).toContain("relaxes only designReady");
    await click(buttons("View diff")[2]);
    const posted = calls.filter((c) => c.init?.method === "POST");
    expect(posted).toHaveLength(1);
    expect(JSON.parse(String(posted[0].init?.body))).toEqual({
      kind: "agent", target: ".claude/agents/developer.md", payload: { suggestion: { sha256: "d".repeat(64) } },
      base_sha256: "d".repeat(64),
    });
    expect(location).toBe("/changes/review?step=review");
  });

  it("a manual suggestion links to the agent editor instead of a diff button", async () => {
    proposals = { ...data, agentGuards: [{ agent: "mixed", path: ".claude/agents/mixed.md", sha256: "m".repeat(64), state: "manual",
      diff: null, guards: [{ line: 4, flag: "designReady", stage: "ux-design", text: "x", applied: false, manual: true,
      otherGates: ["planReady"] }] }] };
    await render();
    expect(container.querySelector('a[href="/agents/mixed"]')).not.toBeNull();
    expect(buttons("View diff")).toHaveLength(2);
  });

  it("a 409 marks the suggestion stale and offers a reload", async () => {
    previewStale = true;
    await render();
    await click(buttons("View diff")[2]);
    expect(text()).toContain("Stale — agent file changed after this suggestion was generated");
    expect(buttons("View diff")).toHaveLength(2);
    const before = calls.filter((c) => c.url === "/api/claude-md/proposals").length;
    await click(buttons("Reload proposals")[0]);
    expect(calls.filter((c) => c.url === "/api/claude-md/proposals").length).toBe(before + 1);
    expect(location).toBe("/changes");
  });
});
