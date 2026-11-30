// Subpath reverse proxy (review ab26aa7 B1): base from <meta name="bmad-base">, API prefixing, router basename
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { BrowserRouter, Link, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, getBasePath, routerBasename, setCsrfToken } from "./client";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function setBase(content: string | null) {
  document.head.querySelectorAll('meta[name="bmad-base"]').forEach((node) => node.remove());
  if (content === null) return;
  const meta = document.createElement("meta");
  meta.setAttribute("name", "bmad-base");
  meta.setAttribute("content", content);
  document.head.append(meta);
}

afterEach(() => setBase(null));

describe("getBasePath", () => {
  it.each([
    [null, ""],
    ["", ""],
    ["/", ""],
    ["  ", ""],
    ["/x", "/x"],
    ["/x/", "/x"],
    [" /team/studio ", "/team/studio"],
  ])("meta %j -> %j", (content, expected) => {
    setBase(content);
    expect(getBasePath()).toBe(expected);
    expect(routerBasename()).toBe(expected || undefined);
  });
});

describe("apiRequest under a base path", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockImplementation(async () =>
      new Response(JSON.stringify({ ok: true, data: 1 }), { status: 200, headers: { "Content-Type": "application/json" } }),
    );
    vi.stubGlobal("fetch", fetchMock);
    setCsrfToken(null);
  });

  afterEach(() => vi.unstubAllGlobals());

  it("leaves paths untouched at the root", async () => {
    await api.get("/api/session");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/session");
  });

  it("prepends the base only to root-absolute paths", async () => {
    setBase("/studio/");
    await api.get("/api/session");
    await api.post("/api/login", {});
    await api.get("relative/x");
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(["/studio/api/session", "/studio/api/login", "relative/x"]);
  });
});

describe("router basename", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    window.history.replaceState(null, "", "/");
  });

  function render() {
    act(() => {
      root.render(
        <BrowserRouter basename={routerBasename()}>
          <Routes>
            <Route path="/p/:name" element={<p data-testid="page">project</p>} />
            <Route path="*" element={<p data-testid="page">other</p>} />
          </Routes>
          <Link to="/p/bmad-studio">go</Link>
        </BrowserRouter>,
      );
    });
  }

  it("matches deep links and builds links under the prefix", () => {
    setBase("/studio");
    window.history.replaceState(null, "", "/studio/p/x");
    render();
    expect(container.querySelector('[data-testid="page"]')?.textContent).toBe("project");
    expect(container.querySelector("a")?.getAttribute("href")).toBe("/studio/p/bmad-studio");
  });

  it("uses plain paths without a prefix", () => {
    window.history.replaceState(null, "", "/p/x");
    render();
    expect(container.querySelector('[data-testid="page"]')?.textContent).toBe("project");
    expect(container.querySelector("a")?.getAttribute("href")).toBe("/p/bmad-studio");
  });
});
