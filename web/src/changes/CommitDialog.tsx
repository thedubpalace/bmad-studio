// CommitDialog — ยืนยัน commit สองขั้น (preview + confirm token kind git-commit) ไม่มี push (REQ-044, AD-11)
import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../api/client";
import type { GitCommitResult, GitPreview, GitRepoStatus } from "../api/types";
import { Icon } from "../components/Icon";
import { th } from "../i18n/th";

export function suggestCommitMessage(repo: GitRepoStatus, selected: string[]): string {
  if (selected.length === 1) {
    const file = selected[0];
    if (file === ".claude/agents") return "chore: update .claude/agents submodule pointer";
    if (repo.id === "agents") return `agent: update ${file}`;
    if (file.includes("flow")) return `flow: update ${file}`;
    if (file === "CLAUDE.md") return "docs: update bmad-studio block in CLAUDE.md";
    return `bmad: update ${file}`;
  }
  if (repo.id === "agents") return `agent: update ${selected.length} agent files`;
  return `bmad-studio: update ${selected.length} files`;
}

interface CommitDialogProps {
  repo: GitRepoStatus;
  initialFiles: string[];
  onClose: () => void;
  onCommitted: (result: GitCommitResult) => void;
}

export function CommitDialog({ repo, initialFiles, onClose, onCommitted }: CommitDialogProps) {
  const studioFiles = repo.studioFiles ?? [];
  const [selected, setSelected] = useState<string[]>(() =>
    initialFiles.length > 0 ? initialFiles : studioFiles.map((f) => f.path),
  );
  const [message, setMessage] = useState<string>(() => suggestCommitMessage(repo, initialFiles));
  const [preview, setPreview] = useState<GitPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const titleRef = useRef<HTMLHeadingElement | null>(null);

  useEffect(() => {
    titleRef.current?.focus();
  }, [preview]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, onClose]);

  const toggleFile = (path: string) => {
    setSelected((prev) => (prev.includes(path) ? prev.filter((p) => p !== path) : [...prev, path]));
  };

  const handlePreview = () => {
    if (busy) return;
    if (selected.length === 0) {
      setError(th.git.selectAtLeastOne);
      return;
    }
    if (!message.trim()) {
      setError(th.git.messageRequired);
      return;
    }
    setBusy(true);
    setError(null);
    api
      .post<GitPreview>(`/api/git/${repo.id}/preview`, { files: selected, message })
      .then(
        (data) => {
          setBusy(false);
          setPreview(data);
        },
        (cause: unknown) => {
          setBusy(false);
          setError(cause instanceof ApiError ? cause.message : th.errors.unexpected);
        },
      );
  };

  const handleConfirm = () => {
    if (busy || !preview) return;
    setBusy(true);
    setError(null);
    api
      .post<GitCommitResult>(`/api/git/${repo.id}/commit`, {
        preview_id: preview.preview_id,
        confirm_token: preview.confirm_token,
      })
      .then(
        (result) => {
          setBusy(false);
          onCommitted(result);
        },
        (cause: unknown) => {
          setBusy(false);
          setError(cause instanceof ApiError ? cause.message : th.errors.unexpected);
        },
      );
  };

  return (
    <div className="commit-backdrop" role="presentation">
      <div className="commit-dialog" role="dialog" aria-modal="true" aria-labelledby="commit-dialog-title">
        <div className="commit-dialog__head">
          <div>
            <p className="commit-dialog__step">{preview ? th.git.stepConfirm : th.git.stepCompose}</p>
            <h2 id="commit-dialog-title" className="commit-dialog__title" tabIndex={-1} ref={titleRef}>
              {th.git.dialogTitle(repo.label)}
            </h2>
          </div>
          <span className="tag tag--warn">{th.git.noPushTag}</span>
        </div>

        {error ? (
          <p className="form-error" role="alert">
            <Icon name="alert" size={16} /> {error}
          </p>
        ) : null}

        {!preview ? (
          <>
            <div>
              <p className="field__label">{th.git.filesLabel}</p>
              <ul className="git-file-list">
                {studioFiles.map((file) => (
                  <li key={file.path} className="git-file">
                    <label className="git-file__check">
                      <input
                        type="checkbox"
                        checked={selected.includes(file.path)}
                        onChange={() => toggleFile(file.path)}
                        disabled={busy}
                      />
                      <span className="mono git-file__path">{file.path}</span>
                    </label>
                    {file.isSubmodulePointer ? <span className="tag tag--warn">{th.git.submodulePointerTag}</span> : null}
                  </li>
                ))}
              </ul>
            </div>

            <div className="field">
              <label className="field__label" htmlFor="commit-message-input">
                {th.git.messageLabel}
              </label>
              <textarea
                id="commit-message-input"
                className="commit-dialog__textarea"
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                placeholder={th.git.messagePlaceholder}
                disabled={busy}
              />
            </div>

            <div className="commit-dialog__actions">
              <button type="button" className="button button--secondary" onClick={onClose} disabled={busy}>
                {th.git.cancel}
              </button>
              <button
                type="button"
                className="button button--primary"
                onClick={handlePreview}
                aria-disabled={busy || selected.length === 0 || !message.trim()}
              >
                {busy ? th.git.previewing : th.git.previewButton}
              </button>
            </div>
          </>
        ) : (
          <>
            <div>
              <p className="field__label">{th.git.filesLabel}</p>
              <ul className="git-file-list">
                {preview.files.map((path) => (
                  <li key={path} className="git-file">
                    <span className="mono git-file__path">{path}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div>
              <p className="field__label">{th.git.previewHeading}</p>
              <pre className="commit-preview mono">{preview.message}</pre>
            </div>

            <div className="commit-dialog__actions">
              <button
                type="button"
                className="button button--secondary"
                onClick={() => {
                  setPreview(null);
                  setError(null);
                }}
                disabled={busy}
              >
                {th.git.backToEdit}
              </button>
              <button type="button" className="button button--primary" onClick={handleConfirm} aria-disabled={busy}>
                {busy ? th.git.committing : th.git.confirmButton}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
