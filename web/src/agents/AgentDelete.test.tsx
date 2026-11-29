import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentDetail } from "../api/types";
import { clearPending } from "../changes/changeStore";
import { AgentDelete } from "./AgentDelete";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const base: AgentDetail = {
  name: "skill-scout", path: ".claude/agents/skill-scout.md", description: "scout", model: "sonnet", tools: ["Read"],
  references: [], referenceCount: 0, referencesKnown: true, inDispatchTable: true, descriptionIssues: [], issues: [],
  sha256: "a".repeat(64), body: "x\n", guards: [], editable: true,
};

describe("AgentDelete", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    clearPending();
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  async function render(agent: AgentDetail) {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/a"]}>
          <Routes>
            <Route path="/a" element={<AgentDelete agent={agent} />} />
            <Route path="/changes/review" element={<p>REVIEW</p>} />
          </Routes>
        </MemoryRouter>,
      );
    });
  }

  it("replaces the button with the reason and flow links when referenced", async () => {
    await render({ ...base, referenceCount: 1,
                   references: [{ flow: "demo", kind: "project", track: "full", stage: "devops", enabled: false }] });
    expect(container.querySelector("button")).toBeNull();
    expect(container.textContent).toContain("Cannot delete");
    expect(container.querySelector('a[href="/p/demo/flow?track=full&stage=devops"]')).not.toBeNull();
  });

  it("blocks when references are unknown or a locked guard exists", async () => {
    await render({ ...base, referencesKnown: false });
    expect(container.querySelector("button")).toBeNull();
    await render({ ...base, guards: [{ line: 3, flag: "locked", text: "requirementsReady" }] });
    expect(container.querySelector("button")).toBeNull();
  });

  it("sends an agent-delete ChangeRequest for an unreferenced agent", async () => {
    const sent: unknown[] = [];
    fetchMock.mockImplementation(async (_url: string, init?: RequestInit) => {
      sent.push(JSON.parse(String(init?.body)));
      return new Response(JSON.stringify({ ok: true, data: { preview_id: "p", op: "delete", errors: [], warnings: [],
        diff: { hunks: [], added: 0, removed: 3 }, impact: "high", confirm_phrase: "skill-scout", confirm_token: "t" } }),
        { status: 200, headers: { "Content-Type": "application/json" } });
    });
    await render(base);
    const button = container.querySelector("button")!;
    expect(button.textContent).toBe("Delete agent (move to backup)");
    await act(async () => { button.click(); });
    expect(sent[0]).toEqual({ kind: "agent-delete", target: ".claude/agents/skill-scout.md", payload: {},
                              base_sha256: "a".repeat(64) });
    expect(container.textContent).toContain("REVIEW");
  });
});
