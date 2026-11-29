import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setCsrfToken } from "../api/client";
import type { GitStatus } from "../api/types";
import { GitBadge, resetGitBadgeStore } from "./GitBadge";
import { GitStatusPanel } from "./GitStatusPanel";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const dirtyStatus: GitStatus = {
  badgeState: "dirty",
  studioDirtyCount: 2,
  submodulePointerChanged: false,
  repos: [
    {
      id: "veda",
      label: "veda",
      available: true,
      error: null,
      branch: "main",
      ahead: 2,
      behind: 0,
      submodulePointerChanged: false,
      canCommit: false,
      blockedReason: "submodule .claude/agents มีไฟล์ของแอปค้างอยู่ 1 ไฟล์ — ต้อง commit ใน .claude/agents ก่อน",
      studioFiles: [
        { path: ".veda/flow.default.yaml", status: "modified", xy: ".M", staged: false, unstaged: true, untracked: false, studio: true, isSubmodulePointer: false },
      ],
      otherFiles: [
        { path: ".veda/projects/registry.json", status: "modified", xy: ".M", staged: false, unstaged: true, untracked: false, studio: false, isSubmodulePointer: false },
      ],
    },
    {
      id: "agents",
      label: ".claude/agents",
      available: true,
      error: null,
      branch: "main",
      ahead: 0,
      behind: 0,
      submodulePointerChanged: false,
      canCommit: true,
      blockedReason: null,
      studioFiles: [
        { path: "helper.md", status: "untracked", xy: "??", staged: false, unstaged: true, untracked: true, studio: true, isSubmodulePointer: false },
      ],
      otherFiles: [
        { path: "README.md", status: "modified", xy: ".M", staged: false, unstaged: true, untracked: false, studio: false, isSubmodulePointer: false },
      ],
    },
  ],
};

describe("GitBadge & GitStatusPanel (Epic 8)", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    resetGitBadgeStore();
    setCsrfToken("csrf");
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  it("GitBadge renders clean, dirty, submodule, and error states", async () => {
    for (const [state, count, expected] of [
      ["clean", 0, "สะอาด"],
      ["dirty", 3, "แก้แล้ว 3 ไฟล์"],
      ["submodule", 0, "submodule มี commit ใหม่"],
      ["error", 0, "อ่านสถานะ git ไม่ได้"],
    ] as const) {
      fetchMock.mockResolvedValueOnce(
        json(200, { ok: true, data: { badgeState: state, studioDirtyCount: count, submodulePointerChanged: state === "submodule", repos: [] } }),
      );
      await act(async () => {
        root.render(
          <MemoryRouter>
            <GitBadge />
          </MemoryRouter>,
        );
      });
      expect(container.textContent).toContain(expected);
      act(() => root.unmount());
      resetGitBadgeStore();
      root = createRoot(container);
    }
  });

  it("two mounted GitBadge instances share a single GET /api/git/status request", async () => {
    fetchMock.mockResolvedValue(
      json(200, { ok: true, data: { badgeState: "clean", studioDirtyCount: 0, submodulePointerChanged: false, repos: [] } }),
    );
    await act(async () => {
      root.render(
        <MemoryRouter>
          <GitBadge />
          <GitBadge />
        </MemoryRouter>,
      );
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain("สะอาด");
  });

  it("GitStatusPanel shows both repos, dimmed non-studio files, ahead count, and two-step CommitDialog without push", async () => {
    const afterSubmodule: GitStatus = {
      ...dirtyStatus,
      badgeState: "submodule",
      studioDirtyCount: 0,
      submodulePointerChanged: true,
      repos: [
        {
          ...dirtyStatus.repos[0],
          canCommit: true,
          blockedReason: null,
          submodulePointerChanged: true,
          studioFiles: [
            { path: ".claude/agents", status: "modified", xy: ".M", staged: false, unstaged: true, untracked: false, studio: true, isSubmodulePointer: true },
          ],
        },
        { ...dirtyStatus.repos[1], studioFiles: [] },
      ],
    };

    fetchMock.mockImplementation((url: string) => {
      if (url === "/api/git/status") {
        return Promise.resolve(json(200, { ok: true, data: fetchMock.mock.calls.filter((c) => c[0] === "/api/git/status").length > 1 ? afterSubmodule : dirtyStatus }));
      }
      if (url === "/api/git/agents/preview") {
        return Promise.resolve(json(200, {
          ok: true,
          data: {
            preview_id: "a".repeat(32),
            kind: "git-commit",
            repo: "agents",
            files: ["helper.md"],
            message: "agent: อัปเดต helper.md",
            confirm_token: "tok",
            expires_at: "2026-11-29T04:10:00Z",
            noPush: true,
          },
        }));
      }
      if (url === "/api/git/agents/commit") {
        return Promise.resolve(json(200, {
          ok: true,
          data: {
            commit_sha: "abc1234",
            repo: "agents",
            files: ["helper.md"],
            message: "agent: อัปเดต helper.md",
            committed_at: "2026-11-29T04:01:00Z",
            noPush: true,
            submodulePointerChanged: true,
          },
        }));
      }
      return Promise.reject(new Error(`unexpected ${url}`));
    });

    await act(async () => {
      root.render(
        <MemoryRouter>
          <GitStatusPanel />
        </MemoryRouter>,
      );
    });

    // แสดง 2 repo + ahead + ไฟล์ dirty อื่นมีป้าย "ไม่ได้แก้ผ่านแอปนี้" และไม่มี checkbox
    expect(container.textContent).toContain("veda");
    expect(container.textContent).toContain(".claude/agents");
    expect(container.textContent).toContain("ยังไม่ push (2 commit นำหน้า remote)");
    expect(container.textContent).toContain("ไม่ได้แก้ผ่านแอปนี้");
    expect(container.querySelectorAll(".git-file--other input[type='checkbox']").length).toBe(0);

    // เปิด CommitDialog ของ .claude/agents
    const agentsCard = container.querySelector("#git-repo-agents")!;
    const prepareBtn = agentsCard.querySelector("button.button--primary") as HTMLButtonElement;
    await act(async () => {
      prepareBtn.click();
    });

    const dialog = container.querySelector("[role='dialog']")!;
    expect(dialog.textContent).toContain("ไม่ push");

    // ขั้น 1 -> preview
    const previewBtn = Array.from(dialog.querySelectorAll("button")).find((b) => b.textContent?.includes("ตรวจข้อความ commit"))!;
    await act(async () => {
      previewBtn.click();
    });

    // ขั้น 2 -> แสดงข้อความตัวเต็มแบบอ่านอย่างเดียว + ปุ่ม Commit
    expect(dialog.querySelector("pre.commit-preview")?.textContent).toBe("agent: อัปเดต helper.md");
    const confirmBtn = Array.from(dialog.querySelectorAll("button")).find((b) => b.textContent === "Commit")!;
    await act(async () => {
      confirmBtn.click();
    });

    // หลัง commit submodule สำเร็จ แสดงแบนเนอร์ส้ม pointer เปลี่ยน + ปุ่ม "ไปที่ commit veda"
    expect(container.textContent).toContain("abc1234");
    expect(container.textContent).toContain("pointer ของ .claude/agents ใน veda เปลี่ยนแล้ว — ต้อง commit แยกใน veda");
    expect(container.textContent).toContain("ไปที่ commit veda");
  });
});
