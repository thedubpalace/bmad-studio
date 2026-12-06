import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DefectsOverview } from "../api/types";
import { SessionProvider } from "../auth/SessionContext";
import { resetGitBadgeStore } from "../changes/GitBadge";
import { resetOverviewStore } from "../defects/overviewStore";
import { AppShell } from "./AppShell";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function overview(needsPromoteCount: number, state: "ok" | "unavailable" = "ok"): DefectsOverview {
  return {
    availability: { state, reason: state === "ok" ? null : "vault_not_found", unreadable: 0 },
    summary: state === "ok"
      ? { totals: { total: 5, open: 3, fixed: 1, prevented: 1, recurring: 3, needsPromote: needsPromoteCount }, projects: [],
          topRecurring: [], needsPromoteCount }
      : null,
  };
}

describe("AppShell defects navigation", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn();
  let defects: () => Response;

  beforeEach(() => {
    resetOverviewStore();
    resetGitBadgeStore();
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    defects = () => json(200, { ok: true, data: overview(3) });
    fetchMock.mockImplementation(async (url: string) => {
      if (url === "/api/session") {
        return json(200, { ok: true, data: { authenticated: true, username: "admin", role: "admin", csrf: "t" } });
      }
      if (url === "/api/defects") return defects();
      if (url === "/api/git/status") return json(500, { ok: false, error: { code: "x", message: "x" } });
      return json(404, { ok: false, error: { code: "not_found", message: "nope" } });
    });
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    document.body.querySelectorAll(".overlay").forEach((n) => n.remove());
    vi.unstubAllGlobals();
  });

  async function render(path = "/") {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={[path]}>
          <SessionProvider>
            <AppShell title="Projects"><p>body</p></AppShell>
          </SessionProvider>
        </MemoryRouter>,
      );
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
  }

  const sidebarItems = () => Array.from(container.querySelectorAll(".sidenav__nav a"));

  it("puts Defects 6th in the sidebar after Changes with the needsPromoteCount badge", async () => {
    await render();
    expect(sidebarItems().map((a) => a.textContent?.replace(/\d+$/, ""))).toEqual(
      ["Projects", "Default Flow", "Agents", "BMAD", "Changes", "Defects"]);
    const item = sidebarItems()[5];
    expect(item.getAttribute("href")).toBe("/defects");
    const badge = item.querySelector(".nav-badge");
    expect(badge?.textContent).toBe("3");
    expect(badge?.getAttribute("aria-label")).toBe("3 recurring defects not promoted");
  });

  it("keeps the mobile tab bar at 5 slots and puts Defects (with badge) in More", async () => {
    await render();
    expect(container.querySelectorAll(".tabbar a")).toHaveLength(5);
    expect(Array.from(container.querySelectorAll(".tabbar a")).some((a) => a.getAttribute("href") === "/defects")).toBe(false);
    const more = container.querySelector<HTMLButtonElement>(".topbar .more-button");
    expect(more?.getAttribute("aria-label")).toBe("More, 3 recurring defects not promoted");
    expect(more?.querySelector(".more-button__dot")).not.toBeNull();
    await act(async () => more!.click());
    const sheet = document.body.querySelector(".sheet"); // portal to body
    expect(sheet?.getAttribute("role")).toBe("dialog");
    expect(container.contains(sheet)).toBe(false);
    const link = sheet?.querySelector(".more-menu a");
    expect(link?.getAttribute("href")).toBe("/defects");
    expect(link?.querySelector(".nav-badge")?.textContent).toBe("3");
  });

  it("hides the badge (no false 0) when count is 0, vault unavailable or the request fails", async () => {
    for (const make of [
      () => json(200, { ok: true, data: overview(0) }),
      () => json(200, { ok: true, data: overview(0, "unavailable") }),
      () => json(500, { ok: false, error: { code: "internal", message: "boom" } }),
    ]) {
      resetOverviewStore();
      defects = make;
      await render();
      expect(sidebarItems()[5].querySelector(".nav-badge")).toBeNull();
      expect(sidebarItems()[5].textContent).toBe("Defects");
      expect(container.querySelector(".more-button__dot")).toBeNull();
      expect(container.querySelector(".more-button")?.getAttribute("aria-label")).toBe("More");
      act(() => root.unmount());
      root = createRoot(container);
    }
  });
});
