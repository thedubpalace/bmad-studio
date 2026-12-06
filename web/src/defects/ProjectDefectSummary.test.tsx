import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DefectProjectRow, FlowStatus, ProjectDefects } from "../api/types";
import { ProjectFlowPage } from "../projects/ProjectFlowPage";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const status: FlowStatus = {
  project: "alpha", hasSprint: true, flow: { default: "packaged", overlay: null }, registry: {}, track: "full",
  complete: false, hints: [], warnings: [], reviewUrl: null, locked: [],
  next: { stage: "develop", agent: "developer", skill: "bmad-build", gate: "none", optional: false, status: "active", note: null },
  stages: [{ id: "develop", agent: "developer", skill: "bmad-build", gate: "none", after: [], enabled: true, optional: false,
    condition: null, status: "active", skipReason: null, note: null, locked: false, lockReason: null, overridden: false,
    default: null }],
};

function counts(over: Partial<DefectProjectRow> = {}): DefectProjectRow {
  return { project: "alpha", known: true, total: 4, open: 2, fixed: 1, prevented: 1, recurring: 1, needsPromote: 0,
           lastSeen: null, ...over };
}

function defects(over: Partial<ProjectDefects> = {}): ProjectDefects {
  return { project: "alpha", availability: { state: "ok", reason: null, unreadable: 0, vaultPath: "C:/am/vault" },
           defects: [], summary: counts(), recordCommand: null, memoryUrl: null, ...over };
}

function json(code: number, body: unknown) {
  return new Response(JSON.stringify(body), { status: code, headers: { "Content-Type": "application/json" } });
}

describe("ProjectDefectSummary on /p/<name>", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn();
  let defectsResponse: () => Promise<Response>;

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    fetchMock.mockImplementation((url: string) =>
      url.endsWith("/defects") ? defectsResponse() : Promise.resolve(json(200, { ok: true, data: status })));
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
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/p/alpha"]}>
          <Routes>
            <Route path="/p/:name" element={<ProjectFlowPage />} />
          </Routes>
        </MemoryRouter>,
      );
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }

  const row = () => container.querySelector<HTMLElement>(".defect-summary");
  const link = () => row()?.querySelector<HTMLAnchorElement>("a");

  it("sits right under the Next step callout and shows open + recurring counts from the API summary", async () => {
    defectsResponse = () => Promise.resolve(json(200, { ok: true, data: defects() }));
    await render();
    expect(fetchMock.mock.calls.map(([u]) => u)).toContain("/api/projects/alpha/defects");
    expect(container.querySelector("#flow-next")?.nextElementSibling).toBe(row());
    expect(link()?.textContent).toBe("Defects · 2 open · 1 recurring");
    expect(link()?.getAttribute("href")).toBe("/p/alpha/defects");
    expect(row()?.textContent).not.toContain("promoted yet");
    expect(fetchMock.mock.calls.every(([, init]) => !init || !init.method || init.method === "GET")).toBe(true);
  });

  it("uses the API summary, not the defects list, for the numbers", async () => {
    defectsResponse = () => Promise.resolve(json(200, { ok: true, data: defects({ defects: [],
      summary: counts({ open: 7, recurring: 3 }) }) }));
    await render();
    expect(link()?.textContent).toBe("Defects · 7 open · 3 recurring");
  });

  it("warns (without blocking) when recurring defects are not promoted", async () => {
    defectsResponse = () => Promise.resolve(json(200, { ok: true, data: defects({ summary: counts({ needsPromote: 1 }) }) }));
    await render();
    expect(row()?.querySelector(".recurring-flag")?.textContent).toBe("Recurring · not promoted");
    expect(row()?.textContent).toContain("1 recurring defect isn't promoted yet");
    expect(container.querySelector(".stage-row--active")).not.toBeNull();
    defectsResponse = () => Promise.resolve(json(200, { ok: true, data: defects({ summary: counts({ needsPromote: 2 }) }) }));
    act(() => root.unmount());
    root = createRoot(container);
    await render();
    expect(row()?.textContent).toContain("2 recurring defects aren't promoted yet");
  });

  it("says none recorded when the project has no defects", async () => {
    defectsResponse = () => Promise.resolve(json(200, { ok: true, data: defects({ summary: counts({ total: 0, open: 0,
      fixed: 0, prevented: 0, recurring: 0 }) }) }));
    await render();
    expect(row()?.classList.contains("defect-summary--none")).toBe(true);
    expect(link()?.textContent).toBe("Defects · none recorded");
    expect(link()?.getAttribute("href")).toBe("/p/alpha/defects");
  });

  it("shows unavailable with an icon and no numbers when the vault is not available", async () => {
    defectsResponse = () => Promise.resolve(json(200, { ok: true, data: defects({ summary: null, defects: null,
      availability: { state: "unavailable", reason: "vault_not_found", unreadable: 0, vaultPath: "C:/x" } }) }));
    await render();
    expect(link()?.textContent).toBe("Defects · unavailable");
    expect(link()?.querySelector("svg")).not.toBeNull();
    expect(link()?.getAttribute("href")).toBe("/p/alpha/defects");
    expect(row()?.textContent).not.toMatch(/\d/);
  });

  it("keeps the status page working when the defects request fails, and can retry", async () => {
    defectsResponse = () => Promise.resolve(json(500, { ok: false, code: "internal", error: "boom" }));
    await render();
    expect(row()?.textContent).toContain("Defects · couldn't load");
    expect(container.querySelector(".stage-row--active")).not.toBeNull();
    expect(container.querySelector(".callout")?.textContent).toContain("develop");
    defectsResponse = () => Promise.resolve(json(200, { ok: true, data: defects() }));
    await act(async () => {
      row()!.querySelector("button")!.click();
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(link()?.textContent).toBe("Defects · 2 open · 1 recurring");
  });

  it("shows a fixed-size skeleton while loading and does not hold up the stage list", async () => {
    let resolve: (r: Response) => void = () => undefined;
    defectsResponse = () => new Promise<Response>((r) => { resolve = r; });
    await render();
    expect(container.querySelector(".stage-row--active")).not.toBeNull();
    expect(row()?.classList.contains("defect-summary--loading")).toBe(true);
    expect(row()?.getAttribute("aria-hidden")).toBe("true");
    expect(row()?.querySelector(".skeleton-bar")).not.toBeNull();
    await act(async () => {
      resolve(json(200, { ok: true, data: defects() }));
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(link()?.textContent).toBe("Defects · 2 open · 1 recurring");
  });
});
