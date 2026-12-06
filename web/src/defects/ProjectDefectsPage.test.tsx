import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Defect, ProjectDefects } from "../api/types";
import { ProjectDefectsPage } from "./ProjectDefectsPage";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function defect(over: Partial<Defect>): Defect {
  return {
    id: "lessons/x", notePath: "lessons/x.md", title: "x", project: "alpha", projectKnown: true, agent: "developer",
    tags: ["defect"], created: "2026-12-01T00:00:00Z", lastSeen: "2026-12-01T00:00:00Z", seen: 1, what: null, cause: null,
    rule: null, verification: null, status: "open", recurring: false, promoted: false, needsPromote: false, fixRefs: [],
    evidence: [], memoryUrl: "http://127.0.0.1:5022", promoteCommand: null, ...over,
  };
}

const PROMOTE = 'node "C:/am/cli.js" promote lessons/2026-12-01-a.md --topic defect-tracking --project alpha';
const HOSTILE = '<img src=x onerror="window.__pwned=1"> **bold**';

const defects: Defect[] = [
  defect({
    id: "lessons/2026-12-01-a", notePath: "lessons/2026-12-01-a.md", title: `Recurring open ${HOSTILE}`, seen: 3,
    recurring: true, needsPromote: true, promoteCommand: PROMOTE, tags: ["defect", "git", "ui", "docker", "ci"],
    rule: "Always run the suite",
    cause: "Skipped tests", what: "line\n".repeat(10), status: "open",
    evidence: [{ kind: "review", path: "reviews/9-1-x.md", exists: true }, { kind: "retro", path: "retros/epic-9.md", exists: false }],
  }),
  defect({
    id: "lessons/2026-12-02-b", notePath: "lessons/2026-12-02-b.md", title: "Fixed with link", status: "fixed", seen: 2,
    recurring: true, promoted: true, agent: "reviewer", lastSeen: "2026-12-05T00:00:00Z",
    fixRefs: [{ sha: "abc1234def5678", url: "https://github.com/o/r/commit/abc1234def5678" }, { sha: "fedcba9876", url: null }],
    verification: "uv run pytest -q tests/test_x.py",
  }),
  defect({ id: "lessons/2026-12-03-c", notePath: "lessons/2026-12-03-c.md", title: "Prevented one", status: "prevented",
    memoryUrl: "javascript:alert(1)" }),
];

function payload(over: Partial<ProjectDefects> = {}): ProjectDefects {
  return {
    project: "alpha", availability: { state: "ok", reason: null, unreadable: 0, vaultPath: "C:/am/vault" }, defects,
    summary: null, recordCommand: "node C:/am/cli.js add lesson --agent <agent> --project alpha --tags defect",
    memoryUrl: "http://127.0.0.1:5022", ...over,
  };
}

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

let lastLocation = "";
function LocationProbe() {
  const location = useLocation();
  lastLocation = location.pathname + location.search + location.hash;
  return null;
}

describe("ProjectDefectsPage", () => {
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
    vi.useRealTimers();
  });

  async function render(url: string) {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={[url]}>
          <Routes>
            <Route path="/p/:name/defects" element={<><ProjectDefectsPage /><LocationProbe /></>} />
          </Routes>
        </MemoryRouter>,
      );
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }

  const rows = () => Array.from(container.querySelectorAll<HTMLLIElement>(".defect-list > .defect-row"));
  const text = () => container.textContent ?? "";
  const click = async (el: Element | null | undefined) => {
    expect(el).toBeTruthy();
    await act(async () => (el as HTMLElement).click());
  };

  it("renders the list from the API with badges, tabs, breadcrumb and the agent-memory link", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/projects/alpha/defects");
    expect(rows()).toHaveLength(3);
    expect(text()).toContain("3 of 3");
    const first = rows()[0];
    expect(first.className).toContain("defect-row--recurring");
    expect(first.querySelector("[aria-label='Seen 3 times']")).not.toBeNull();
    expect(first.querySelector(".defect-status--open")?.getAttribute("aria-label")).toBe("Open: no fix reference recorded");
    expect(first.textContent).toContain("Recurring · not promoted");
    // tags: defect hidden, max 3 + "+1"
    expect(Array.from(first.querySelectorAll(".defect-tag")).map((t) => t.textContent)).toEqual(["git", "ui", "docker", "+1"]);
    expect(first.querySelector("time")?.getAttribute("dateTime")).toBe("2026-12-01T00:00:00Z");
    expect(rows()[1].textContent).toContain("Recurring · promoted");
    expect(rows()[2].className).toContain("defect-row--prevented");
    // tabs + breadcrumb
    const tabs = Array.from(container.querySelectorAll(".project-tabs a")).map((a) => [a.textContent, a.getAttribute("href")]);
    expect(tabs).toEqual([["Status", "/p/alpha"], ["Flow", "/p/alpha/flow"], ["Defects", "/p/alpha/defects"]]);
    expect(container.querySelector(".project-tabs__item--active")?.textContent).toBe("Defects");
    expect(container.querySelector(".breadcrumb [aria-current='page']")?.textContent).toBe("Defects");
    const open = container.querySelector<HTMLAnchorElement>(".defects-head__memory-link");
    expect(open?.href).toBe("http://127.0.0.1:5022/");
    expect(open?.rel).toBe("noopener noreferrer");
    expect(open?.target).toBe("_blank");
  });

  it("renders lesson text as text only (no HTML injection)", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects");
    expect(rows()[0].querySelector(".defect-row__title")?.textContent).toBe(`Recurring open ${HOSTILE}`);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("strong, b")).toBeNull();
    expect((window as { __pwned?: number }).__pwned).toBeUndefined();
  });

  it("expands a row into the detail: rule, cause, clamped text, fix links, verification, evidence", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects");
    const button = rows()[0].querySelector("button.defect-row__button")!;
    expect(button.getAttribute("aria-expanded")).toBe("false");
    await click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    const detail = document.getElementById(button.getAttribute("aria-controls")!)!;
    const labels = Array.from(detail.querySelectorAll(".defect-field__label")).map((l) => l.textContent);
    expect(labels).toEqual(["Rule", "Cause", "What happened", "Fix", "Verification", "Evidence"]);
    expect(detail.textContent).toContain("Always run the suite");
    expect(detail.querySelector(".defect-prose--clamped")).not.toBeNull();
    await click(Array.from(detail.querySelectorAll("button")).find((b) => b.textContent === "Show more"));
    expect(detail.querySelector(".defect-prose--clamped")).toBeNull();
    expect(detail.textContent).toContain("No fix commit recorded");
    expect(detail.textContent).toContain("No verification recorded");
    const evidence = Array.from(detail.querySelectorAll(".evidence-list__item")).map((li) => li.textContent);
    expect(evidence[0]).toContain("reviews/9-1-x.md");
    expect(evidence[0]).toContain("found in .veda/projects/alpha/");
    expect(evidence[1]).toContain("retros/epic-9.md");
    expect(evidence[1]).toContain("(file not found)");
    expect(detail.querySelector(".evidence-list a")).toBeNull();
    const note = detail.querySelector<HTMLAnchorElement>(".defect-detail__memory");
    expect(note?.textContent).toContain("View note in agent-memory");
    expect(note?.rel).toBe("noopener noreferrer");
    expect(detail.textContent).toContain("lessons/2026-12-01-a.md");

    await click(rows()[1].querySelector("button.defect-row__button"));
    const fixed = rows()[1];
    const chips = Array.from(fixed.querySelectorAll(".sha-chip"));
    expect(chips.map((c) => c.textContent?.replace(/\(opens in a new tab\)/, "").trim())).toEqual(["abc1234", "fedcba9"]);
    expect(chips[0].tagName).toBe("A");
    expect((chips[0] as HTMLAnchorElement).href).toBe("https://github.com/o/r/commit/abc1234def5678");
    expect((chips[0] as HTMLAnchorElement).rel).toBe("noopener noreferrer");
    expect(chips[1].tagName).toBe("SPAN"); // no url from the API = plain text
    expect(fixed.querySelector(".mono-block__text")?.textContent).toBe("uv run pytest -q tests/test_x.py");

    // a memoryUrl that is not http(s) never becomes a link
    await click(rows()[2].querySelector("button.defect-row__button"));
    expect(rows()[2].querySelector(".defect-detail__memory")).toBeNull();
    expect(container.querySelector("a[href^='javascript']")).toBeNull();
  });

  it("copies a SHA and announces it", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects");
    await click(rows()[1].querySelector("button.defect-row__button"));
    await click(rows()[1].querySelector(".fix-list button"));
    expect(writeText).toHaveBeenCalledWith("abc1234def5678");
    expect(rows()[1].querySelector("[role='status']")?.textContent).toBe("Copied");
  });

  it("shows Ready to promote with the backend command, copies it and never sends a write (story 9-5)", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects");
    await click(rows()[0].querySelector("button.defect-row__button"));
    const hint = rows()[0].querySelector(".defect-promote");
    expect(hint?.querySelector(".defect-promote__title")?.textContent).toBe("Ready to promote — run in a terminal:");
    expect(hint?.querySelector(".mono-block__text")?.textContent).toBe(PROMOTE);
    const copy = hint?.querySelector<HTMLButtonElement>(".copy-button__button");
    expect(copy?.getAttribute("aria-label")).toBe("Copy promote command");
    await click(copy);
    expect(writeText).toHaveBeenCalledWith(PROMOTE);
    expect(hint?.querySelector("[role='status']")?.textContent).toBe("Copied");
    expect(copy?.textContent).toBe("Copied");
    // อ่านอย่างเดียว: มีแค่ GET ของรายการ ไม่มี request อื่น
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls.every(([, init]) => !init?.method || init.method === "GET")).toBe(true);
  });

  it("shows no promote block when the command is null, the defect is promoted or not recurring", async () => {
    const list = [
      defect({ id: "lessons/u", notePath: "lessons/u v.md", title: "Unsafe path", seen: 2, recurring: true,
        needsPromote: true, promoteCommand: null }),
      defect({ id: "lessons/p", notePath: "lessons/p.md", title: "Promoted", seen: 4, recurring: true, promoted: true,
        status: "prevented", promoteCommand: PROMOTE }),
      defect({ id: "lessons/o", notePath: "lessons/o.md", title: "Once", promoteCommand: PROMOTE }),
    ];
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload({ defects: list }) }));
    await render("/p/alpha/defects");
    for (const row of rows()) await click(row.querySelector("button.defect-row__button"));
    expect(container.querySelectorAll(".defect-detail")).toHaveLength(3);
    expect(container.querySelector(".defect-promote")).toBeNull();
    expect(text()).not.toContain("Ready to promote");
    const promoted = rows().find((r) => r.textContent?.includes("Promoted"));
    expect(promoted?.querySelector(".recurring-flag--promoted")?.textContent).toBe("Recurring · promoted");
    expect(rows().find((r) => r.textContent?.includes("Unsafe path"))?.textContent).toContain("Recurring · not promoted");
  });

  it("applies filters from the query string and writes changes back", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects?status=open&recurring=1");
    expect(rows().map((r) => r.id)).toEqual(["lessons/2026-12-01-a"]);
    expect(text()).toContain("1 of 3");
    expect(container.querySelector("[aria-live='polite']")?.textContent).toBe("1 defect shown");
    const chip = (label: string) => Array.from(container.querySelectorAll<HTMLButtonElement>(".filter-chip")).find((b) => b.textContent === label);
    expect(chip("Open")?.getAttribute("aria-pressed")).toBe("true");
    expect(chip("Fixed")?.getAttribute("aria-pressed")).toBe("false");
    await click(chip("Fixed"));
    expect(lastLocation).toBe("/p/alpha/defects?status=open%2Cfixed&recurring=1");
    // sort select
    const sort = Array.from(container.querySelectorAll<HTMLSelectElement>(".defect-filters__more select"))[2];
    await act(async () => {
      sort.value = "recent";
      sort.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(lastLocation).toContain("sort=recent");
  });

  it("shows no-match with Clear filters", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects?tag=nothing-like-this");
    expect(rows()).toHaveLength(0);
    expect(text()).toContain("No defects match these filters");
    expect(container.querySelector("[aria-live='polite']")?.textContent).toBe("0 defects shown");
    await click(Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "Clear filters"));
    expect(lastLocation).toBe("/p/alpha/defects");
    expect(rows()).toHaveLength(3);
  });

  it("opens the mobile Filters sheet and applies the draft", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects?agent=developer");
    const openButton = container.querySelector<HTMLButtonElement>(".defect-filters__open")!;
    expect(openButton.textContent).toContain("Filters (1)");
    await click(openButton);
    const sheet = document.querySelector("[role='dialog']")!;
    expect(sheet.textContent).toContain("Filters");
    const box = sheet.querySelector<HTMLInputElement>("input[type='checkbox']")!;
    await click(box);
    expect(lastLocation).toBe("/p/alpha/defects?agent=developer"); // draft, not applied yet
    await click(Array.from(sheet.querySelectorAll("button")).find((b) => b.textContent === "Apply"));
    expect(lastLocation).toBe("/p/alpha/defects?recurring=1&agent=developer");
    expect(document.querySelector("[role='dialog']")).toBeNull();
  });

  it("expands the row named by #<id>", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects#lessons/2026-12-02-b");
    expect(rows()[1].querySelector("button")?.getAttribute("aria-expanded")).toBe("true");
    expect(rows()[0].querySelector("button")?.getAttribute("aria-expanded")).toBe("false");
  });

  it("hints when #<id> is hidden by filters and Show it clears them, keeping sort (review 9-3 N3)", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    // the overview links with an encoded id (lessons%2F…)
    await render("/p/alpha/defects?status=open&sort=recent#lessons%2F2026-12-02-b");
    expect(rows()).toHaveLength(1);
    expect(text()).toContain("The linked defect is hidden by the current filters.");
    const show = Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "Show it");
    await click(show);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(lastLocation).toBe("/p/alpha/defects?sort=recent#lessons%2F2026-12-02-b");
    expect(text()).not.toContain("hidden by the current filters");
    const target = container.querySelector<HTMLLIElement>("[id='lessons/2026-12-02-b']");
    expect(target?.querySelector("button")?.getAttribute("aria-expanded")).toBe("true");
    expect(scroll).toHaveBeenCalled();
  });

  it("shows no hint when #<id> is visible or unknown", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await render("/p/alpha/defects?status=open#lessons/does-not-exist");
    expect(text()).not.toContain("hidden by the current filters");
  });

  it("shows the empty state with the record command from the API", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload({ defects: [] }) }));
    await render("/p/alpha/defects");
    expect(text()).toContain("No defects recorded for alpha");
    expect(text()).toContain("Defects are agent-memory lessons tagged defect.");
    expect(container.querySelector(".mono-block__text")?.textContent).toBe(payload().recordCommand);
    expect(container.querySelector(".defect-filters")).toBeNull();
  });

  it("shows unavailable as a scoped warning without numbers", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload({
      availability: { state: "unavailable", reason: "vault_not_found", unreadable: 0, vaultPath: "C:/missing/vault" },
      defects: null,
    }) }));
    await render("/p/alpha/defects");
    const banner = container.querySelector(".banner--warn")!;
    expect(banner.textContent).toContain("Defect data unavailable");
    expect(banner.textContent).toContain("agent-memory vault not found at the configured path");
    expect(banner.textContent).toContain("C:/missing/vault");
    expect(container.querySelector(".banner--danger")).toBeNull();
    expect(text()).not.toMatch(/\d+ of \d+/);
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload() }));
    await click(Array.from(banner.querySelectorAll("button")).find((b) => b.textContent === "Retry"));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(rows()).toHaveLength(3);
  });

  it("shows a red error with Retry on 5xx and network failures", async () => {
    fetchMock.mockResolvedValue(json(500, { ok: false, code: "internal", error: "Boom" }));
    await render("/p/alpha/defects");
    const banner = container.querySelector(".banner--danger")!;
    expect(banner.textContent).toContain("Couldn't load defects");
    expect(banner.textContent).toContain("Retry");
    fetchMock.mockRejectedValue(new TypeError("offline"));
    await click(Array.from(banner.querySelectorAll("button")).find((b) => b.textContent === "Retry"));
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(container.querySelector(".banner--danger")?.textContent).toContain("Unable to connect");
  });

  it("says project not found on 404 without Retry", async () => {
    fetchMock.mockResolvedValue(json(404, { ok: false, code: "project_not_found", error: "nope" }));
    await render("/p/ghost/defects");
    const banner = container.querySelector(".banner--danger")!;
    expect(banner.textContent).toContain("Project not found in registry");
    expect(banner.querySelector("button")).toBeNull();
  });

  it("shows the list plus a partial banner", async () => {
    fetchMock.mockResolvedValue(json(200, { ok: true, data: payload({
      availability: { state: "partial", reason: null, unreadable: 2, vaultPath: "C:/am/vault" } }) }));
    await render("/p/alpha/defects");
    expect(rows()).toHaveLength(3);
    expect(container.querySelector(".defects-banner--partial")?.textContent).toContain("2 notes couldn't be read");
  });

  it("shows a 5-row skeleton only after 400ms", async () => {
    vi.useFakeTimers();
    let resolve: (r: Response) => void = () => {};
    fetchMock.mockReturnValue(new Promise<Response>((r) => { resolve = r; }));
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/p/alpha/defects"]}>
          <Routes><Route path="/p/:name/defects" element={<ProjectDefectsPage />} /></Routes>
        </MemoryRouter>,
      );
    });
    expect(container.querySelectorAll(".defect-row--skeleton")).toHaveLength(0);
    await act(async () => {
      vi.advanceTimersByTime(399);
    });
    expect(container.querySelectorAll(".defect-row--skeleton")).toHaveLength(0);
    await act(async () => {
      vi.advanceTimersByTime(2);
    });
    expect(container.querySelectorAll(".defect-row--skeleton")).toHaveLength(5);
    await act(async () => {
      resolve(json(200, { ok: true, data: payload() }));
    });
    vi.useRealTimers();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(container.querySelectorAll(".defect-row--skeleton")).toHaveLength(0);
    expect(rows()).toHaveLength(3);
  });
});

// AD-17: lesson text is rendered as text nodes only — no raw HTML or markdown renderer in web/src/defects/
const DEFECT_SOURCES = import.meta.glob(["./*.{ts,tsx}", "!./*.test.{ts,tsx}"], {
  query: "?raw", import: "default", eager: true,
}) as Record<string, string>;

describe("defects sources (AD-17)", () => {
  it("never inject HTML or render markdown", () => {
    const names = Object.keys(DEFECT_SOURCES);
    expect(names).toContain("./ProjectDefectsPage.tsx");
    expect(names).toContain("./DefectRow.tsx");
    for (const [name, source] of Object.entries(DEFECT_SOURCES)) {
      expect(source, name).not.toMatch(/dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|markdown|marked|remark|rehype|DOMParser/i);
    }
  });

  it("puts rel=noopener noreferrer on every external target=_blank link", () => {
    for (const [name, source] of Object.entries(DEFECT_SOURCES)) {
      for (const match of source.matchAll(/<a\b[^>]*>/g)) {
        if (match[0].includes('target="_blank"')) expect(match[0], name).toContain('rel="noopener noreferrer"');
      }
    }
  });
});
