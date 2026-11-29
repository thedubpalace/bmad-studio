import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentList as AgentListData, AgentSummary } from "../api/types";
import { AgentList } from "./AgentList";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const agent = (over: Partial<AgentSummary>): AgentSummary => ({
  name: "ba", path: ".claude/agents/ba.md", description: "เก็บ requirement", model: "sonnet", tools: ["Read"],
  references: [], referenceCount: 0, referencesKnown: true, inDispatchTable: true, descriptionIssues: [], issues: [],
  sha256: "a".repeat(64), ...over,
});

const data: AgentListData = {
  agents: [
    agent({ name: "developer", model: "opus", tools: null, referenceCount: 3 }),
    agent({ name: "app-manager", inDispatchTable: false }),
    agent({ name: "evil", description: '<img src=x onerror="alert(1)"> | <!-- bmad-studio:x:start -->',
            descriptionIssues: [{ code: "agent_description_char", error: "x" }] }),
  ],
  unreadableFlows: [], referencesKnown: true, models: ["sonnet"], tools: ["Read"], template: "",
};

function json(body: unknown) {
  return new Response(JSON.stringify({ ok: true, data: body }), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("AgentList", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  async function render() {
    fetchMock.mockResolvedValue(json(data));
    await act(async () => {
      root.render(<MemoryRouter><AgentList /></MemoryRouter>);
    });
  }

  it("shows model, tools and reference/dispatch labels", async () => {
    await render();
    const text = container.textContent ?? "";
    expect(text).toContain("submodule");
    expect(text).toContain("Referenced in 3 flow stages");
    expect(text).toContain("Unreferenced");
    expect(text).toContain("Not in CLAUDE.md dispatch table");
    expect(text).toContain("All tools");
    expect(container.querySelector('a[href="/agents/new"]')).not.toBeNull();
  });

  it("renders hostile descriptions as text, never as markup", async () => {
    await render();
    expect(container.querySelector("img")).toBeNull();
    expect(container.innerHTML).not.toContain("<!-- bmad-studio");
    expect(container.textContent).toContain('<img src=x onerror="alert(1)">');
    expect(container.textContent).toContain("Description must be fixed before saving");
  });

  it("warns while a legacy .claude/agents/.backup folder exists", async () => {
    fetchMock.mockResolvedValue(json({ ...data, legacyBackup: true }));
    await act(async () => {
      root.render(<MemoryRouter><AgentList /></MemoryRouter>);
    });
    expect(container.textContent).toContain(".claude/agents/.backup");
  });
});
