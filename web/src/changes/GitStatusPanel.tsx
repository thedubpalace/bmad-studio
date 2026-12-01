// GitStatusPanel — แสดงสถานะ 2 repo (veda และ .claude/agents) แยกไฟล์แอปกับไฟล์อื่น + ปุ่ม commit (REQ-044, UX-DR11)
import { useCallback, useEffect, useState } from "react";

import { api, ApiError } from "../api/client";
import type { GitCommitResult, GitFile, GitRepoStatus, GitStatus } from "../api/types";
import { Icon } from "../components/Icon";
import { en } from "../i18n/en";
import { CommitDialog } from "./CommitDialog";
import { notifyGitChanged } from "./GitBadge";

function fileStatusTag(status: GitFile["status"]): string {
  switch (status) {
    case "added":
      return en.git.statusAdded;
    case "deleted":
      return en.git.statusDeleted;
    case "renamed":
      return en.git.statusRenamed;
    case "untracked":
      return en.git.statusUntracked;
    default:
      return en.git.statusModified;
  }
}

export function GitStatusPanel() {
  const [data, setData] = useState<GitStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedByRepo, setSelectedByRepo] = useState<Record<string, string[]>>({});
  const [dialogRepo, setDialogRepo] = useState<{ repo: GitRepoStatus; files: string[] } | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    api.get<GitStatus>("/api/git/status").then(
      (res) => {
        setData(res);
        setSelectedByRepo((prev) => {
          const next: Record<string, string[]> = {};
          for (const repo of res.repos) {
            const valid = new Set((repo.studioFiles ?? []).map((f) => f.path));
            if (Object.prototype.hasOwnProperty.call(prev, repo.id)) {
              // คงการเลือกเดิม (รวมกรณีผู้ใช้ตั้งใจเอาติ๊กออกทั้งหมด — retro epic-8 A2)
              next[repo.id] = prev[repo.id].filter((p) => valid.has(p));
            } else {
              next[repo.id] = Array.from(valid);
            }
          }
          return next;
        });
      },
      (cause: unknown) => {
        setError(cause instanceof ApiError ? cause.message : en.errors.unexpected);
      },
    );
  }, []);

  useEffect(load, [load]);

  const toggleFile = (repoId: string, path: string) => {
    setSelectedByRepo((prev) => {
      const current = prev[repoId] ?? [];
      const next = current.includes(path) ? current.filter((p) => p !== path) : [...current, path];
      return { ...prev, [repoId]: next };
    });
  };

  const openVedaPointerCommit = () => {
    if (!data) return;
    const veda = data.repos.find((r) => r.id === "veda");
    if (!veda) return;
    const vedaStudio = veda.studioFiles ?? [];
    const pointer = vedaStudio.find((f) => f.isSubmodulePointer);
    const files = pointer ? [pointer.path] : vedaStudio.map((f) => f.path);
    if (veda.canCommit && files.length > 0) {
      setDialogRepo({ repo: veda, files });
    } else {
      document.getElementById("git-repo-veda")?.scrollIntoView({ behavior: "smooth" });
    }
  };

  const handleCommitted = (result: GitCommitResult) => {
    const label = result.repo === "agents" ? ".claude/agents" : "veda";
    setDialogRepo(null);
    setBanner(en.git.commitSuccess(label, result.commit_sha ?? null));
    notifyGitChanged();
    load();
  };

  if (error) {
    return (
      <section className="panel glass git-panel">
        <div className="error-panel" role="alert">
          <p className="error-panel__title">
            <Icon name="alert" /> {en.git.loadFailed}
          </p>
          <p>{error}</p>
          <button type="button" className="button button--secondary" onClick={load}>
            {en.errors.retry}
          </button>
        </div>
      </section>
    );
  }

  if (!data) {
    return (
      <section className="panel glass git-panel" aria-busy="true">
        <p className="muted">{en.git.loading}</p>
      </section>
    );
  }

  const vedaRepo = data.repos.find((r) => r.id === "veda");

  return (
    <section className="panel glass git-panel" aria-label={en.git.title}>
      <div className="git-panel__header">
        <div>
          <h2 className="section-title">{en.git.title}</h2>
          <p className="muted">{en.git.lead}</p>
        </div>
        <button type="button" className="button button--secondary" onClick={load}>
          <Icon name="reset" size={16} /> {en.git.refresh}
        </button>
      </div>

      {banner ? (
        <div className="git-banner git-banner--ok" role="status">
          <p className="git-banner__text">
            <Icon name="check" size={18} /> {banner}
          </p>
        </div>
      ) : null}

      {data.submodulePointerChanged ? (
        <div className="git-banner git-banner--warn" role="status">
          <p className="git-banner__text">
            <Icon name="link" size={18} /> {en.git.submodulePointerBanner}
          </p>
          {vedaRepo?.canCommit && (vedaRepo.studioFiles?.length ?? 0) > 0 ? (
            <button type="button" className="button button--primary" onClick={openVedaPointerCommit}>
              {en.git.goToVedaCommit}
            </button>
          ) : null}
        </div>
      ) : null}

      <div className="git-panel__repos">
        {data.repos.map((repo) => {
          const studioFiles = repo.studioFiles ?? [];
          const otherFiles = repo.otherFiles ?? [];
          const selected = selectedByRepo[repo.id] ?? [];
          const blocked = !repo.canCommit && Boolean(repo.blockedReason);
          return (
            <article key={repo.id} id={`git-repo-${repo.id}`} className="git-repo">
              <div className="git-repo__head">
                <h3 className="git-repo__title">
                  <Icon name={repo.id === "agents" ? "link" : "git"} size={18} />
                  <span className="mono">{repo.label}</span>
                </h3>
                <div className="git-repo__meta">
                  {repo.branch ? <span className="tag mono">{en.git.branch(repo.branch)}</span> : null}
                  {typeof repo.ahead === "number" && repo.ahead > 0 ? (
                    <span className="tag tag--warn">{en.git.ahead(repo.ahead)}</span>
                  ) : null}
                </div>
              </div>

              {!repo.available ? (
                <p className="form-error" role="alert">
                  <Icon name="alert" size={16} /> {repo.error ?? en.git.loadFailed}
                </p>
              ) : (
                <>
                  {blocked ? (
                    <p className="form-error" role="status">
                      <Icon name="alert" size={16} /> {repo.blockedReason}
                    </p>
                  ) : null}

                  <div>
                    <p className="hint">{en.git.studioHeading}</p>
                    {studioFiles.length === 0 ? (
                      <p className="muted">{en.git.noStudioFiles}</p>
                    ) : (
                      <ul className="git-file-list">
                        {studioFiles.map((file) => (
                          <li key={file.path} className="git-file">
                            <label className="git-file__check">
                              <input
                                type="checkbox"
                                checked={selected.includes(file.path)}
                                onChange={() => toggleFile(repo.id, file.path)}
                                disabled={!repo.canCommit}
                              />
                              <span className="mono git-file__path">{file.path}</span>
                            </label>
                            <span className="git-file__tags">
                              {file.isSubmodulePointer ? (
                                <span className="tag tag--warn">{en.git.submodulePointerTag}</span>
                              ) : null}
                              <span className="tag">{fileStatusTag(file.status)}</span>
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  {otherFiles.length > 0 ? (
                    <div>
                      <p className="hint">{en.git.otherHeading}</p>
                      <ul className="git-file-list">
                        {otherFiles.map((file) => (
                          <li key={file.path} className="git-file git-file--other">
                            <span className="mono git-file__path">{file.path}</span>
                            <span className="git-file__tags">
                              <span className="tag">{en.git.notFromStudio}</span>
                              <span className="tag">{fileStatusTag(file.status)}</span>
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}

                  <div className="git-repo__actions">
                    <button
                      type="button"
                      className="button button--primary"
                      aria-disabled={!repo.canCommit || selected.length === 0}
                      onClick={() => {
                        if (!repo.canCommit || selected.length === 0) return;
                        setDialogRepo({ repo, files: selected });
                      }}
                    >
                      {en.git.prepareCommit(selected.length)}
                    </button>
                    <span className="tag">{en.git.noPushTag}</span>
                  </div>
                </>
              )}
            </article>
          );
        })}
      </div>

      {dialogRepo ? (
        <CommitDialog
          repo={dialogRepo.repo}
          initialFiles={dialogRepo.files}
          onClose={() => setDialogRepo(null)}
          onCommitted={handleCommitted}
        />
      ) : null}
    </section>
  );
}
