// @vitest-environment node
// REQ-052 AC (e): no Thai (U+0E00-U+0E7F) in user-facing strings of the web UI.
// Comments may be in any language, so they are removed using the real parser's comment list (oxc via
// rolldown), not a hand-written stripper: regex literals, URLs in JSX text and nested templates are tokenised
// correctly (review 964f3d5 N1).
import { parseSync } from "rolldown/experimental";
import { describe, expect, it } from "vitest";
import { en } from "./i18n/en";

const THAI = /[฀-๿]/;

// Every non-test source under web/src, as raw text (Vite resolves the glob at transform time).
const SOURCES = import.meta.glob(["./**/*.{ts,tsx}", "!./**/*.test.{ts,tsx}"], {
  query: "?raw", import: "default", eager: true,
}) as Record<string, string>;

/** Lines (1-based) that contain Thai outside comments. Throws if the file does not parse. */
function thaiLines(fileName: string, source: string): number[] {
  const result = parseSync(fileName, source, { lang: fileName.endsWith("x") ? "tsx" : "ts" });
  if (result.errors.length > 0) throw new Error(`${fileName}: ${result.errors[0].message}`);
  const chars = source.split("");
  for (const comment of result.comments) {
    for (let i = comment.start; i < comment.end; i++) if (chars[i] !== "\n") chars[i] = " ";
  }
  return chars.join("").split("\n").flatMap((line, index) => (THAI.test(line) ? [index + 1] : []));
}

describe("REQ-052 English UI", () => {
  it("catches Thai that a naive comment stripper would hide", () => {
    const planted = [
      "const r = /^\\/*/;", // a regex that starts like a block comment
      'const a = "ก"; // ข', // the comment is allowed, the string is not
      "const j = <p>See https://x.example ค</p>;", // a URL in JSX text is not a // comment
      'const t = `a ${`b ${"ง"}`} http://y`; /* จ */', // nested template, then a URL
      'const z = "😀"; const after = "ฉ";', // UTF-16 offsets after an astral character
    ].join("\n");
    expect(thaiLines("probe.tsx", planted)).toEqual([2, 3, 4, 5]);
    expect(thaiLines("probe.ts", "// ไทย\n/* ไทย */\nconst ok = 1;\n")).toEqual([]);
  });

  it("finds no Thai outside comments in web/src", () => {
    const names = Object.keys(SOURCES);
    expect(names).toContain("./i18n/en.ts");
    expect(names).toContain("./main.tsx"); // the glob reaches the entry point and nested folders
    expect(names.some((name) => name.startsWith("./changes/"))).toBe(true);
    const hits = names.flatMap((name) => thaiLines(name, SOURCES[name]).map((line) => `${name}:${line}`));
    expect(hits).toEqual([]);
  });

  it("uses singular nouns for a count of 1 (review 964f3d5 N5)", () => {
    expect(en.bmad.skillCount(1)).toBe("1 skill");
    expect(en.bmad.skillCount(2)).toBe("2 skills");
    expect(en.bmad.agentCount(1)).toBe("1 agent");
    expect(en.git.ahead(1)).toBe("Not pushed (1 commit ahead of remote)");
    expect(en.git.prepareCommit(1)).toBe("Prepare commit (1 file)");
    expect(en.agentDelete.referenced(1)).toContain("referenced by 1 flow stage —");
    expect(en.effective.more(1)).toBe("and 1 more key (see diff)");
    expect(en.agentEditor.bodyCount(1, 1)).toBe("1 line · 1 char");
  });
});
