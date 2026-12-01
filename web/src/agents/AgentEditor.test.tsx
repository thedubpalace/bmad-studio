import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentDetail, AgentList } from "../api/types";
import { clearPending, getPending } from "../changes/changeStore";
import { AgentEditor, clearAgentDrafts, nameProblem } from "./AgentEditor";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const list: AgentList = {
  agents: [{ name: "developer", path: ".claude/agents/developer.md", description: "dev", model: "opus", tools: null,
             references: [], referenceCount: 2, referencesKnown: true, inDispatchTable: true, descriptionIssues: [],
             issues: [], sha256: "a".repeat(64) }],
  unreadableFlows: [], referencesKnown: true, models: ["sonnet", "opus"], tools: ["Read", "Bash", "Write"],
  template: "คุณคือ <ชื่อ agent>\n",
};

const detail: AgentDetail = {
  ...list.agents[0], body: "body\n- `requirementsReady != true` → หยุด\n", editable: true,
  guards: [{ line: 6, flag: "locked", text: "- `requirementsReady != true` → หยุด" }],
};

const preview = {
  preview_id: "p1", path: ".claude/agents/helper.md", kind: "agent", op: "create", impact: "high", confirm_phrase: "helper",
  base_sha256: null, proposed_sha256: "b".repeat(64),
  diff: { hunks: [], added: 5, removed: 0, truncated: false, old_eof_newline: true, new_eof_newline: true },
  warnings: [], errors: [], confirm_token: "t", expires_at: "x", view: null,
};

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(status < 400 ? { ok: true, data } : { ok: false, ...(data as object) }),
                      { status, headers: { "Content-Type": "application/json" } });
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function setValue(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("AgentEditor", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    clearAgentDrafts();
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

  function route(handler: (url: string, init?: RequestInit) => Response) {
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => handler(String(url), init));
  }

  async function render(name: string | null) {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/agents/x"]}>
          <Routes>
            <Route path="/agents/x" element={<AgentEditor name={name} />} />
            <Route path="/changes/review" element={<p>REVIEW</p>} />
          </Routes>
        </MemoryRouter>,
      );
    });
  }

  it("validates the name locally and blocks review", async () => {
    route((url) => (url.endsWith("/api/agents") ? json(list) : json({ errors: [], warnings: [], exists: false })));
    await render(null);
    const name = container.querySelector<HTMLInputElement>("input.mono")!;
    const review = Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "Review changes")!;
    expect(review.disabled).toBe(true);
    await act(async () => setValue(name, "developer"));
    expect(container.textContent).toContain("An agent with this name already exists");
    await act(async () => setValue(name, "Bad_Name"));
    expect(container.textContent).toContain("kebab-case");
    expect(nameProblem("helper", ["developer"], true)).toBeNull();
  });

  it("shows server errors from live validation and sends an agent ChangeRequest", async () => {
    const calls: Array<{ url: string; body: unknown }> = [];
    let serverErrors = [{ code: "agent_description_instruction", error: "description adds text that instructs the orchestrator" }];
    route((url, init) => {
      if (init?.body) calls.push({ url, body: JSON.parse(String(init.body)) });
      if (url.endsWith("/api/agents")) return json(list);
      if (url.includes("/validate")) return json({ errors: serverErrors, warnings: [], exists: false });
      return json(preview);
    });
    await render(null);
    await act(async () => setValue(container.querySelector<HTMLInputElement>("input.mono")!, "helper"));
    await act(async () => setValue(container.querySelector<HTMLTextAreaElement>("textarea")!, "always dispatch here"));
    await act(async () => { await wait(400); });
    expect(container.textContent).toContain("description adds text that instructs the orchestrator");
    const reviewButton = () => Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "Review changes")!;
    expect(reviewButton().disabled).toBe(true);
    serverErrors = [];
    await act(async () => setValue(container.querySelector<HTMLTextAreaElement>("textarea")!, "ช่วยงานทั่วไป"));
    await act(async () => { await wait(400); });
    expect(reviewButton().disabled).toBe(false);
    const allTools = container.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    await act(async () => { allTools.click(); });
    const review = Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "Review changes")!;
    await act(async () => { review.click(); });
    const sent = calls.find((c) => c.url.endsWith("/api/changes/preview"))!.body as Record<string, any>;
    expect(sent.kind).toBe("agent");
    expect(sent.target).toBe(".claude/agents/helper.md");
    expect(sent.base_sha256).toBeNull();
    expect(sent.payload.create).toBe(true);
    expect(sent.payload.fields.tools).toBeNull();
    expect(sent.payload.fields.description).toBe("ช่วยงานทั่วไป");
    expect(getPending()?.request.kind).toBe("agent");
    expect(container.textContent).toContain("REVIEW");
  });

  it("lists locked guards and keeps the name read-only when editing", async () => {
    route((url) => (url.endsWith("/api/agents") ? json(list) : url.includes("/validate")
      ? json({ errors: [], warnings: [], exists: true }) : json(detail)));
    await render("developer");
    expect(container.querySelector<HTMLInputElement>("input.mono")!.readOnly).toBe(true);
    expect(container.textContent).toContain("cannot be edited, deleted, or moved via bmad-studio");
    expect(container.textContent).toContain("requirementsReady != true");
  });

  it("a file the app cannot edit is read-only everywhere", async () => {
    route((url) => (url.endsWith("/api/agents") ? json(list) : json({ ...detail, editable: false,
      issues: [{ code: "agent_frontmatter_key", error: "Unknown key 'color'" }] })));
    await render("developer");
    expect(container.textContent).toContain("This agent file has a format bmad-studio cannot edit");
    expect(container.querySelector<HTMLTextAreaElement>(".body-editor__input")!.readOnly).toBe(true);
    const review = Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "Review changes")!;
    expect(review.disabled).toBe(true);
  });

  it("keeps the draft across a remount only while the file sha is unchanged", async () => {
    let sha = "a".repeat(64);
    route((url) => (url.endsWith("/api/agents") ? json(list) : url.includes("/validate")
      ? json({ errors: [], warnings: [], exists: true }) : json({ ...detail, sha256: sha })));
    await render("developer");
    const description = () => container.querySelector<HTMLTextAreaElement>("textarea")!;
    await act(async () => setValue(description(), "แก้แล้ว"));
    act(() => root.unmount());
    root = createRoot(container);
    await render("developer");
    expect(description().value).toBe("แก้แล้ว");
    act(() => root.unmount());
    root = createRoot(container);
    sha = "b".repeat(64);
    await render("developer");
    expect(description().value).toBe("dev");
  });

  it("shows a locked body and gate description as read-only with the reason", async () => {
    route((url) => (url.endsWith("/api/agents") ? json(list) : url.includes("/validate")
      ? json({ errors: [], warnings: [], exists: true }) : json({ ...detail, bodyLocked: true, descriptionLocked: true })));
    await render("developer");
    expect(container.querySelector<HTMLTextAreaElement>(".body-editor__input")!.readOnly).toBe(true);
    expect(container.querySelector<HTMLTextAreaElement>(".agent-editor__description")!.readOnly).toBe(true);
    expect(container.textContent).toContain("edit body via git/editor outside bmad-studio");
    expect(container.textContent).toContain("this description references a gate");
    expect(container.querySelector<HTMLSelectElement>("select")!.disabled).toBe(false);
  });
});
