import { describe, expect, it } from "vitest";

import type { Defect } from "../api/types";
import { agentOptions, applyFilters, DEFAULT_FILTERS, isDefault, parseFilters, relativeTime, safeExternalUrl,
  sheetFilterCount, tagOptions, writeFilters, displayTags } from "./filters";

function defect(over: Partial<Defect>): Defect {
  return {
    id: "lessons/x", notePath: "lessons/x.md", title: "x", project: "alpha", projectKnown: true, agent: "developer",
    tags: ["defect"], created: "2026-12-01T00:00:00Z", lastSeen: "2026-12-01T00:00:00Z", seen: 1, what: null, cause: null,
    rule: null, verification: null, status: "open", recurring: false, promoted: false, needsPromote: false, fixRefs: [],
    evidence: [], memoryUrl: "http://127.0.0.1:5022", ...over,
  };
}

// API order (seen desc, then last seen) — "Most recurring" keeps it as is
const list = [
  defect({ id: "a", seen: 3, status: "open", recurring: true, needsPromote: true, tags: ["defect", "git"], agent: "developer", lastSeen: "2026-11-01T00:00:00Z" }),
  defect({ id: "b", seen: 2, status: "fixed", recurring: true, promoted: true, tags: ["Defect", "ui"], agent: "reviewer", lastSeen: "2026-12-05T00:00:00Z" }),
  defect({ id: "c", seen: 1, status: "prevented", tags: ["defect", "git", "ui"], agent: null, lastSeen: null }),
  defect({ id: "d", seen: 1, status: "open", tags: ["defect"], agent: "developer", lastSeen: "2026-12-03T00:00:00Z" }),
];
const ids = (items: Defect[]) => items.map((d) => d.id);

describe("defect filters", () => {
  it("parses and writes the query string (defaults are omitted)", () => {
    expect(parseFilters(new URLSearchParams(""))).toEqual(DEFAULT_FILTERS);
    const f = parseFilters(new URLSearchParams("status=open,bogus&recurring=1&sort=recent&tag=git&agent=developer"));
    expect(f).toEqual({ statuses: ["open"], recurring: true, tag: "git", agent: "developer", sort: "recent" });
    expect(writeFilters(f).toString()).toBe("status=open&recurring=1&tag=git&agent=developer&sort=recent");
    expect(writeFilters(DEFAULT_FILTERS, new URLSearchParams("status=open&x=1")).toString()).toBe("x=1");
    expect(parseFilters(new URLSearchParams("status=")).statuses).toEqual([]);
    expect(writeFilters({ ...DEFAULT_FILTERS, statuses: [] }).toString()).toBe("status=");
    expect(sheetFilterCount(f)).toBe(4);
    expect(isDefault(DEFAULT_FILTERS)).toBe(true);
    expect(isDefault({ ...DEFAULT_FILTERS, statuses: ["open"] })).toBe(false);
  });

  it("filters on API fields only and keeps the API order for Most recurring", () => {
    expect(ids(applyFilters(list, DEFAULT_FILTERS))).toEqual(["a", "b", "c", "d"]);
    expect(ids(applyFilters(list, { ...DEFAULT_FILTERS, statuses: ["open"] }))).toEqual(["a", "d"]);
    // Recurring only = needsPromote from the API (b is recurring but promoted)
    expect(ids(applyFilters(list, { ...DEFAULT_FILTERS, recurring: true }))).toEqual(["a"]);
    expect(ids(applyFilters(list, { ...DEFAULT_FILTERS, tag: "ui" }))).toEqual(["b", "c"]);
    expect(ids(applyFilters(list, { ...DEFAULT_FILTERS, agent: "developer" }))).toEqual(["a", "d"]);
    expect(ids(applyFilters(list, { ...DEFAULT_FILTERS, statuses: [] }))).toEqual([]);
  });

  it("sorts Latest seen newest first with missing dates last", () => {
    expect(ids(applyFilters(list, { ...DEFAULT_FILTERS, sort: "recent" }))).toEqual(["b", "d", "a", "c"]);
  });

  it("builds options from the data and hides the defect tag", () => {
    expect(tagOptions(list)).toEqual(["git", "ui"]);
    expect(agentOptions(list)).toEqual(["developer", "reviewer"]);
  });

  it("hides the convention tags defect and defect-tracking from chips and options (story 9-5)", () => {
    const d = { ...list[0], tags: ["Defect", "defect-tracking", "verification"] };
    expect(displayTags(d)).toEqual(["verification"]);
    expect(tagOptions([d])).toEqual(["verification"]);
  });

  it("accepts only http(s) URLs with a host", () => {
    expect(safeExternalUrl("http://127.0.0.1:5022")).toBe("http://127.0.0.1:5022");
    expect(safeExternalUrl("https://github.com/o/r/commit/abc1234")).toBe("https://github.com/o/r/commit/abc1234");
    for (const bad of ["javascript:alert(1)", "data:text/html,x", "http://", "ftp://x", "https://u:p@x.test", "", null, undefined]) {
      expect(safeExternalUrl(bad)).toBeNull();
    }
  });

  it("formats relative time in English", () => {
    const now = Date.parse("2026-12-06T00:00:00Z");
    expect(relativeTime("2026-12-03T00:00:00Z", now)).toBe("3 days ago");
    expect(relativeTime("2026-12-05T23:59:30Z", now)).toBe("this minute");
    expect(relativeTime("not a date", now)).toBeNull();
    expect(relativeTime(null, now)).toBeNull();
  });
});
