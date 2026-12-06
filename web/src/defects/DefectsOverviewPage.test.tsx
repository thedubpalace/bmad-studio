import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DefectProjectRow, DefectsOverview, DefectSummary } from "../api/types";
import { DefectsOverviewPage } from "./DefectsOverviewPage";
import { badgeCount, refreshOverview, resetOverviewStore, useDefectsBadge } from "./overviewStore";
import { DEFAULT_SORT, nextSort, sortRows, visibleRows } from "./overview";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function row(over: Partial<DefectProjectRow>): DefectProjectRow {
  return { project: "x", known: true, total: 0, open: 0, fixed: 0, prevented: 0, recurring: 0, needsPromote: 0, lastSeen: null,
    ...over };
}

const projects: DefectProjectRow[] = [
  row({ project: "alpha", total: 3, open: 2, fixed: 1, recurring: 1, needsPromote: 1, lastSeen: "2026-12-01T00:00:00Z" }),
  row({ project: "beta", total: 4, open: 3, prevented: 1, recurring: 1, needsPromote: 0, lastSeen: "2026-12-05T00:00:00Z" }),
  row({ project: "gamma", total: 2, open: 0, fixed: 2, recurring: 2, needsPromote: 2, lastSeen: "2026-11-20T00:00:00Z" }),
  row({ project: "empty-one", total: 0 }),
  row({ project: "ghost", known: false, total: 1, open: 1 }),
];

function summary(over: Partial<DefectSummary> = {}): DefectSummary {
  return {
    // totals are whatever the API says — the page must not add rows up itself
    totals: { total: 10, open: 6, fixed: 3, prevented: 1, recurring: 4, needsPromote: 3, lastSeen: null },
    projects,
    topRecurring: [
      { id: "lessons/2026-12-01-a", title: "Top <b>one</b>", project: "gamma", projectKnown: true, seen: 4, status: "fixed",
        promoted: false, needsPromote: true, lastSeen: null },
      { id: "lessons/2026-12-02-b", title: "Orphan", project: "ghost", projectKnown: false, seen: 2, status: "open",
        promoted: true, needsPromote: false, lastSeen: null },
    ],
    needsPromoteCount: 3,
    ...over,
  };
}

function payload(over: Partial<DefectsOverview> = {}): DefectsOverview {
  return {
    availability: { state: "ok", reason: null, unreadable: 0, vaultPath: "C:/am/vault" }, summary: summary(),
    recordCommand: "node C:/am/cli.js add lesson --agent <agent> --project <project> --tags defect",
    memoryUrl: "http://127.0.0.1:5022", ...over,
  };
}

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("overview sorting", () => {
  it("defaults to Recurring then Open, descending", () => {
    expect(sortRows(projects, DEFAULT_SORT).map((r) => r.project)).toEqual(["gamma", "beta", "alpha", "ghost", "empty-one"]);
  });

  it("toggles direction on the same column and starts names A→Z, numbers high→low", () => {
    expect(nextSort(DEFAULT_SORT, "recurring")).toEqual({ key: "recurring", dir: "ascending" });
    expect(nextSort(DEFAULT_SORT, "project")).toEqual({ key: "project", dir: "ascending" });
    expect(nextSort(DEFAULT_SORT, "open")).toEqual({ key: "open", dir: "descending" });
    expect(sortRows(projects, { key: "project", dir: "ascending" }).map((r) => r.project))
      .toEqual(["alpha", "beta", "empty-one", "gamma", "ghost"]);
    // unknown last-seen sorts last when newest first
    expect(sortRows(projects, { key: "lastSeen", dir: "descending" }).map((r) => r.project).slice(0, 3))
      .toEqual(["beta", "alpha", "gamma"]);
  });

  it("hides projects with no defects unless asked", () => {
    expect(visibleRows(projects, false).map((r) => r.project)).not.toContain("empty-one");
    expect(visibleRows(projects, true)).toHaveLength(5);
  });

  it("badge is the API needsPromoteCount, never a false 0", () => {
    expect(badgeCount(payload())).toBe(3);
    expect(badgeCount(payload({ summary: summary({ needsPromoteCount: 0 }) }))).toBeNull();
    expect(badgeCount(payload({ availability: { state: "unavailable", reason: "vault_not_found", unreadable: 0 }, summary: null })))
      .toBeNull();
    expect(badgeCount(null)).toBeNull();
  });
});

describe("DefectsOverviewPage", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn();

  beforeEach(() => {
    resetOverviewStore();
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
    vi.useRealTimers();
  });

  async function render() {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/defects"]}>
          <Routes>
            <Route path="/defects" element={<DefectsOverviewPage />} />
          </Routes>
        </MemoryRouter>,
      );
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }

  function BadgeProbe() {
    const n = useDefectsBadge();
    return <output data-testid="badge">{n ?? "none"}</output>;
  }

  async function renderWithBadge() {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/defects"]}>
          <BadgeProbe />
          <Routes>
            <Route path="/defects" element={<DefectsOverviewPage />} />
          </Routes>
        </MemoryRouter>,
      );
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }

  it("opening /defects with a stale store makes one request shared by the page and the badge (review 9-4 N1)", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await renderWithBadge();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(container.querySelector("[data-testid='badge']")?.textContent).toBe("3");
    expect(container.querySelector(".defects-stat--recurring dd")?.textContent).toBe("3");
  });

  it("opening /defects with a fresh store still resyncs once, and Retry goes through the store", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { ok: true, data: payload({ summary: summary({ needsPromoteCount: 1 }) }) }));
    await act(async () => {
      await refreshOverview();
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    fetchMock.mockResolvedValueOnce(json(500, { ok: false, error: { code: "internal", message: "boom" } }));
    await renderWithBadge();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(container.querySelector("[role='alert']")).not.toBeNull();
    expect(container.querySelector("[data-testid='badge']")?.textContent).toBe("none");
    fetchMock.mockResolvedValueOnce(json(200, { ok: true, data: payload() }));
    await click(Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "Retry"));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(container.querySelector("[data-testid='badge']")?.textContent).toBe("3");
    expect(container.querySelector(".defects-stat--recurring dd")?.textContent).toBe("3");
  });

  const text = () => container.textContent ?? "";
  const bodyRows = () => Array.from(container.querySelectorAll(".defects-table tbody tr"))
    .map((tr) => tr.querySelector("th")?.textContent);
  const click = async (el: Element | null | undefined) => {
    expect(el).toBeTruthy();
    await act(async () => (el as HTMLElement).click());
  };

  it("shows the summary line from the API totals and the read-only source", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/defects");
    const stats = Array.from(container.querySelectorAll(".defects-stat")).map((s) => [s.querySelector("dt")?.textContent,
      s.querySelector("dd")?.textContent]);
    expect(stats).toEqual([["Open", "6"], ["Recurring & not promoted", "3"], ["Prevented", "1"]]);
    expect(container.querySelector(".defects-stat--open")?.className).toContain("defects-stat--hot");
    expect(text()).toContain("Source: agent-memory vault · read-only");
  });

  it("lists top recurring with deep links, plain text for unknown projects", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render();
    const items = Array.from(container.querySelectorAll(".top-recurring__row"));
    expect(items).toHaveLength(2);
    const link = items[0].querySelector("a");
    expect(link?.getAttribute("href")).toBe("/p/gamma/defects#lessons%2F2026-12-01-a");
    expect(link?.textContent).toBe("Top <b>one</b>"); // text node, not HTML
    expect(items[0].querySelector("b")).toBeNull();
    expect(items[0].querySelector("[aria-label='Seen 4 times']")).not.toBeNull();
    expect(items[0].textContent).toContain("Recurring · not promoted");
    expect(items[1].querySelector("a")).toBeNull();
    expect(items[1].textContent).toContain("ghost (not in registry)");
    expect(items[1].textContent).toContain("Recurring · promoted");
  });

  it("says No recurring defects when there are none", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload({ summary: summary({ topRecurring: [] }) }) }));
    await render();
    expect(text()).toContain("No recurring defects");
    expect(container.querySelector(".top-recurring")).toBeNull();
  });

  it("renders an accessible, sortable By project table and a stacked list", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render();
    const table = container.querySelector(".defects-table");
    expect(table?.querySelector("caption")).not.toBeNull();
    expect(Array.from(table!.querySelectorAll("thead th")).every((th) => th.getAttribute("scope") === "col")).toBe(true);
    expect(bodyRows()).toEqual(["gamma", "beta", "alpha", "ghost (not in registry)"]);
    const recurringHead = Array.from(table!.querySelectorAll("thead th"))[2];
    expect(recurringHead.getAttribute("aria-sort")).toBe("descending");
    // numbers are the API's row values
    expect(Array.from(table!.querySelectorAll("tbody tr")[0].querySelectorAll("td")).slice(0, 4).map((td) => td.textContent))
      .toEqual(["0", "2", "2", "0"]);
    expect(table!.querySelector("tbody th a")?.getAttribute("href")).toBe("/p/gamma/defects");
    expect(table!.querySelectorAll("tbody tr")[3].querySelector("a")).toBeNull();

    const projectHead = table!.querySelector("thead th");
    await click(projectHead?.querySelector("button"));
    expect(projectHead?.getAttribute("aria-sort")).toBe("ascending");
    expect(recurringHead.getAttribute("aria-sort")).toBe("none");
    expect(bodyRows()[0]).toBe("alpha");
    await click(projectHead?.querySelector("button"));
    expect(projectHead?.getAttribute("aria-sort")).toBe("descending");
    expect(bodyRows()[0]).toBe("ghost (not in registry)");

    // stacked list for < 640 mirrors the order, chips flex-wrap, links only for registry projects
    const stack = Array.from(container.querySelectorAll(".defects-stack__item"));
    expect(stack).toHaveLength(4);
    expect(stack[0].querySelector("a")).toBeNull(); // ghost (not in registry), sorted Z→A now
    expect(stack[1].querySelector("a")?.getAttribute("href")).toBe("/p/gamma/defects");
    expect(Array.from(stack[1].querySelectorAll(".defects-chip")).map((c) => c.textContent))
      .toEqual(["Open 0", "Recurring 2", "Fixed 2", "Prevented 0"]);
  });

  it("toggles projects with no defects", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render();
    expect(bodyRows()).not.toContain("empty-one");
    const toggle = container.querySelector<HTMLInputElement>(".defects-toggle input[role='switch']");
    expect(toggle?.closest("label")?.textContent).toContain("Show projects with no defects");
    await click(toggle);
    expect(bodyRows()).toContain("empty-one");
  });

  it("shows the empty state when nothing is recorded anywhere", async () => {
    const none = summary({ totals: { total: 0, open: 0, fixed: 0, prevented: 0, recurring: 0, needsPromote: 0 },
      projects: [row({ project: "alpha" })], topRecurring: [], needsPromoteCount: 0 });
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload({ summary: none }) }));
    await render();
    expect(text()).toContain("No defects recorded yet");
    expect(text()).toContain("Defects are agent-memory lessons tagged defect.");
    expect(container.querySelector(".mono-block__text")?.textContent).toBe(payload().recordCommand);
    expect(container.querySelector(".defects-stat")).toBeNull();
  });

  it("shows unavailable as a warning without any numbers", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload({
      availability: { state: "unavailable", reason: "vault_not_found", unreadable: 0, vaultPath: "C:/missing/vault" },
      summary: null }) }));
    await render();
    const banner = container.querySelector(".banner--warn");
    expect(banner?.textContent).toContain("Defect data unavailable");
    expect(banner?.textContent).toContain("agent-memory vault not found at the configured path");
    expect(banner?.textContent).toContain("C:/missing/vault");
    expect(container.querySelector(".defects-stat")).toBeNull();
    expect(container.querySelector(".defects-table")).toBeNull();
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await click(Array.from(banner!.querySelectorAll("button")).find((b) => b.textContent === "Retry"));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(container.querySelector(".defects-stat")).not.toBeNull();
  });

  it("shows a red error with Retry on 5xx", async () => {
    fetchMock.mockResolvedValue(json(500, { ok: false, error: { code: "internal", message: "boom" } }));
    await render();
    const banner = container.querySelector(".banner--danger");
    expect(banner?.getAttribute("role")).toBe("alert");
    expect(banner?.textContent).toContain("Couldn't load defects");
    expect(Array.from(banner!.querySelectorAll("button")).some((b) => b.textContent === "Retry")).toBe(true);
  });

  it("shows data plus a partial banner", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload({
      availability: { state: "partial", reason: null, unreadable: 2, vaultPath: null } }) }));
    await render();
    expect(text()).toContain("2 notes couldn't be read");
    expect(container.querySelector(".defects-stat")).not.toBeNull();
  });

  it("shows a number skeleton only after 400ms", async () => {
    vi.useFakeTimers();
    fetchMock.mockReturnValue(new Promise(() => {}));
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/defects"]}>
          <DefectsOverviewPage />
        </MemoryRouter>,
      );
    });
    expect(container.querySelector(".defects-summary--skeleton")).toBeNull();
    await act(async () => {
      vi.advanceTimersByTime(450);
    });
    expect(container.querySelector(".defects-summary--skeleton")).not.toBeNull();
  });
});
