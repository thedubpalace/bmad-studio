import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FlowStatus, ProjectSummary, StageRow } from "../api/types";
import { ProjectFlowPage } from "./ProjectFlowPage";
import { groupOf, ProjectsPage } from "./ProjectsPage";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const chips = [
  { id: "requirements", agent: "ba", status: "done", skipReason: null, gate: "none" },
  { id: "requirements-review", agent: "human", status: "active", skipReason: null, gate: "human" },
  { id: "ux-design", agent: "ux-designer", status: "skipped", skipReason: "condition hasFrontend is not true in the registry", gate: "none" },
] as ProjectSummary["stages"];

const projects: ProjectSummary[] = [
  { project: "alpha", description: "UI app", status: "developing", error: null, complete: false, overridden: true,
    next: { stage: "review", agent: "reviewer", skill: "bmad-code-review", gate: "agent-confirm", optional: false, status: "active" },
    stages: chips },
  { project: "gatey", description: "รอคน", status: "bootstrapped", error: null, complete: false, overridden: false,
    next: { stage: "requirements-review", agent: "human", gate: "human", optional: false, status: "active" }, stages: chips },
  { project: "shipped", status: "deployed", error: null, complete: true, overridden: false, next: null, stages: chips },
  { project: "broken", status: null, complete: false, overridden: false, next: null, stages: [],
    error: { code: "flow_invalid", source: ".veda/projects/broken/flow.yaml", issues: [{ code: "locked_gate_violation", error: "x" }] } },
];

function row(over: Partial<StageRow>): StageRow {
  return { id: "x", agent: "ba", skill: null, gate: "none", after: [], enabled: true, optional: false, condition: null,
           status: "pending", skipReason: null, note: null, locked: false, lockReason: null, overridden: false, default: null, ...over };
}

const status: FlowStatus = {
  project: "gatey", hasSprint: false, flow: { default: "packaged", overlay: ".veda/projects/gatey/flow.yaml" },
  registry: {}, track: "full", complete: false, hints: [], warnings: [{ code: "condition_unknown", error: "registry has no hasFrontend" }],
  reviewUrl: "https://example.test/review",
  next: { stage: "requirements-review", agent: "human", gate: "human", optional: false, status: "active", note: "รอคน" },
  locked: [{ stage: "requirements-review", reason: "Locked by policy" }],
  stages: [
    row({ id: "requirements", agent: "ba", status: "done" }),
    row({ id: "requirements-review", agent: "human", gate: "human", status: "active", locked: true, lockReason: "Locked by policy" }),
    row({ id: "ux-design", agent: "ux-designer", status: "skipped", skipReason: "Disabled in flow (enabled: false)", overridden: true }),
  ],
};

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("projects views", () => {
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

  async function render(url: string) {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={[url]}>
          <Routes>
            <Route path="/" element={<ProjectsPage />} />
            <Route path="/p/:name" element={<ProjectFlowPage />} />
          </Routes>
        </MemoryRouter>,
      );
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
  const text = () => container.textContent ?? "";

  it("groups projects (not a card grid) with stage chips and override badge", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: projects }));
    await render("/");
    expect(container.querySelector<HTMLInputElement>("input[type=checkbox]")!.checked).toBe(true);
    expect([...container.querySelectorAll("h2")].map((h) => h.textContent ?? "")).not.toContain("Completed (1)");
    await act(async () => {
      container.querySelector<HTMLInputElement>("input[type=checkbox]")!.click();
    });
    const headings = [...container.querySelectorAll("h2")].map((h) => h.textContent ?? "");
    expect(headings).toEqual(["Waiting for human approval (1)", "In progress (1)", "Invalid flow (1)", "Completed (1)"]);
    expect(text()).toContain(".veda/projects/broken/flow.yaml");
    expect(text()).toContain("review · reviewer (gate: Agent confirm)");
    expect(text()).toContain("Custom");
    expect(text()).toContain("Invalid flow — resolver will not guess next stage");
    const chip = container.querySelector(".stage-chip--skipped");
    expect(chip?.textContent).toContain("hasFrontend");
    expect(container.querySelectorAll(".stage-chip").length).toBe(9);
    expect(groupOf(projects[1])).toBe("human");
  });

  it("a project whose status is developed is shown as completed and hidden with completed projects", async () => {
    const finished: ProjectSummary = { ...projects[0], project: "finished", status: "developed", complete: false };
    const brokenButFinished: ProjectSummary = { ...finished, project: "old-broken", error: { code: "flow_invalid", source: "x", issues: [] } };
    const running: ProjectSummary = { ...projects[0], project: "still-working", status: "developing", complete: false };
    expect(groupOf(finished)).toBe("done");
    expect(groupOf(brokenButFinished)).toBe("done");
    expect(groupOf(running)).not.toBe("done");
    fetchMock.mockResolvedValue(json(200, { ok: true, data: [finished, running] }));
    await render("/");
    expect(text()).not.toContain("finished");
    expect(text()).toContain("still-working");
    await act(async () => {
      container.querySelector<HTMLInputElement>("input[type=checkbox]")!.click();
    });
    const headings = [...container.querySelectorAll("h2")].map((h) => h.textContent ?? "");
    expect(headings).toContain("Completed (1)");
    expect(text()).toContain("Finished — status is developed, no further work planned");
  });

  it("a project with no next step that is not complete is not grouped as done", async () => {
    const stuck: ProjectSummary = { ...projects[0], project: "stuck", next: null, complete: false, overridden: false };
    expect(groupOf(stuck)).toBe("working");
    fetchMock.mockResolvedValue(json(200, { ok: true, data: [stuck] }));
    await render("/");
    await act(async () => {
      container.querySelector<HTMLInputElement>("input[type=checkbox]")!.click();
    });
    expect(text()).toContain("stuck");
    expect(text()).toContain("No runnable next stage");
  });

  it("filters by search and hides done projects", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: projects }));
    await render("/");
    const input = container.querySelector<HTMLInputElement>("input[type=search]")!;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      setter.call(input, "รอ");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(container.querySelectorAll(".project-row").length).toBe(1);
    expect(text()).toContain("Showing 1 of 4 projects");
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      setter.call(input, "");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(text()).not.toContain("shipped");
    expect(container.querySelectorAll(".project-row").length).toBe(3);
    await act(async () => {
      container.querySelector<HTMLInputElement>("input[type=checkbox]")!.click();
    });
    expect(text()).toContain("shipped");
    expect(container.querySelectorAll(".project-row").length).toBe(4);
  });

  it("shows next-step callout, skip reason, lock from API and an external /review link without approve button", async () => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(url.endsWith("/defects")
      ? json(200, { ok: true, data: { project: "gatey", availability: { state: "unavailable", reason: "not_configured", unreadable: 0 } } })
      : json(200, { ok: true, data: status })));
    await render("/p/gatey");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/projects/gatey/flow-status?track=full");
    expect(container.querySelector(".callout")?.textContent).toContain("Next stage:");
    expect(container.querySelector(".callout")?.textContent).toContain("requirements-review · Human approval (gate: Human approval)");
    expect(text()).toContain("Disabled in flow (enabled: false)");
    expect(container.querySelector(".stage-row--skipped")).not.toBeNull();
    expect(container.querySelector(".stage-row--locked")?.textContent).toContain("Locked by policy");
    const links = [...container.querySelectorAll<HTMLAnchorElement>("a[target=_blank]")];
    expect(links.length).toBeGreaterThan(0);
    expect(links.every((a) => a.href === "https://example.test/review" && a.rel.includes("noopener"))).toBe(true);
    const buttons = [...container.querySelectorAll("button")].map((b) => b.textContent ?? "");
    expect(buttons.some((b) => b.toLowerCase().includes("approve"))).toBe(false);
    expect(buttons.filter((b) => !["full", "quick", "urgent"].includes(b))).toEqual([]); // ไม่มีปุ่มที่เขียนอะไร
    expect(text()).toContain("No sprint plan yet");
    expect(text()).toContain("registry has no hasFrontend");
    expect(fetchMock.mock.calls.every(([, init]) => !init || !init.method || init.method === "GET")).toBe(true);
  });

  it("switches track via the query string", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: { ...status, track: "quick", next: null, entry: { ok: false, requirementsReady: true, status: ["running"], reason: "cannot enter track quick" } } }));
    await render("/p/gatey?track=quick");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/projects/gatey/flow-status?track=quick");
    expect(text()).toContain("Track entry condition not met — cannot enter track quick");
  });

  it("urgent track: requests track=urgent and warns that gates are skipped", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: { ...status, track: "urgent",
      next: { stage: "develop", agent: "developer", skill: "bmad-build", gate: "none", optional: false, status: "pending", note: null },
      entry: { ok: true, requirementsReady: false, status: ["bootstrapped"], reason: null } } }));
    await render("/p/gatey?track=urgent");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/projects/gatey/flow-status?track=urgent");
    expect(text()).toContain("Urgent track: skips the human requirements approval and code review");
    const pressed = [...container.querySelectorAll("button[aria-pressed='true']")].map((b) => b.textContent);
    expect(pressed).toEqual(["urgent"]);
  });

  it("clicking the track toggle refetches and ignores stale responses", async () => {
    let resolveFirst: (r: Response) => void = () => undefined;
    fetchMock.mockImplementationOnce(() => new Promise<Response>((r) => { resolveFirst = r; }));
    fetchMock.mockResolvedValueOnce(json(200, { ok: true, data: { ...status, track: "quick", next: null,
      entry: { ok: false, requirementsReady: true, status: ["running"], reason: "QUICK-BLOCKED" } } }));
    await render("/p/gatey");
    const quick = [...container.querySelectorAll("button")].find((b) => b.textContent === "quick")!;
    await act(async () => {
      quick.click();
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(fetchMock.mock.calls[1][0]).toBe("/api/projects/gatey/flow-status?track=quick");
    expect(quick.getAttribute("aria-pressed")).toBe("true");
    expect(text()).toContain("QUICK-BLOCKED");
    await act(async () => {
      resolveFirst(json(200, { ok: true, data: status })); // คำตอบของ full ที่มาช้า ต้องไม่ทับ
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(text()).toContain("QUICK-BLOCKED");
  });

  it("says why when there is no next step but the flow is not complete", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: { ...status, next: null, complete: false } }));
    await render("/p/gatey");
    const callout = container.querySelector(".callout")?.textContent ?? "";
    expect(callout).toContain("No runnable next stage yet");
    expect(callout).not.toContain("flow is complete");
  });

  it("says the flow is finished when complete and there is no next step", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: { ...status, next: null, complete: true } }));
    await render("/p/gatey");
    const callout = container.querySelector(".callout")?.textContent ?? "";
    expect(callout).toContain("flow is complete");
    expect(callout).not.toContain("No runnable next stage yet");
  });

  it("shows field-level locks from the API", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: { ...status, locked: [...status.locked, { field: "entry_condition", reason: "Quick entry condition locked" }] } }));
    await render("/p/gatey");
    expect(container.querySelector(".flow-status__lock")?.textContent).toContain("entry_condition");
  });

  it("renders flow_invalid issues and not-found", async () => {
    fetchMock.mockResolvedValueOnce(json(422, { ok: false, code: "flow_invalid", error: "x",
      details: { source: ".veda/projects/broken/flow.yaml", issues: [{ code: "locked_gate_violation", stage: "develop", error: "cannot skip the gate" }] } }));
    await render("/p/broken");
    expect(text()).toContain("This project's flow is invalid");
    expect(text()).toContain("locked_gate_violation · develop: cannot skip the gate");
    act(() => root.unmount());
    root = createRoot(container);
    fetchMock.mockResolvedValueOnce(json(404, { ok: false, code: "project_not_found", error: "Not found" }));
    await render("/p/ghost");
    expect(text()).toContain("Project not found in registry");
  });

  it("empty registry", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: [] }));
    await render("/");
    expect(text()).toContain("No projects in registry");
  });
});
