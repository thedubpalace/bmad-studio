// ส่วน "ลบ agent" ในหน้า agent (REQ-042 c, story 7-3, UX-DR10): ถูก flow อ้าง = แทนปุ่มด้วยเหตุผล + ลิงก์ไปแก้ flow
// (บล็อก ไม่ใช่เตือน); ไม่ถูกอ้าง = ผ่าน Review/Confirm "ย้ายไปสำรอง". server ตรวจซ้ำเสมอ (validate_change, AD-14)
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { ApiError } from "../api/client";
import type { AgentDetail } from "../api/types";
import { stageLink } from "../bmad/SkillCatalog";
import { startChange } from "../changes/changeStore";
import { Icon } from "../components/Icon";
import { th } from "../i18n/th";

export function AgentDelete({ agent }: { agent: AgentDetail }) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const refs = agent.references ?? [];
  const locked = (agent.guards ?? []).filter((g) => g.flag === "locked");
  const unknown = agent.referencesKnown === false;

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      await startChange({ kind: "agent-delete", target: agent.path, payload: {}, base_sha256: agent.sha256 ?? null },
                        `/agents/${encodeURIComponent(agent.name)}`);
      navigate("/changes/review?step=review");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : th.errors.unexpected);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel glass agent-delete" aria-labelledby="agent-delete-title">
      <h2 id="agent-delete-title" className="section-title">{th.agentDelete.title}</h2>
      {refs.length ? (
        <div className="agent-delete__blocked" role="note">
          <p><Icon name="lock" size={16} /> {th.agentDelete.referenced(refs.length)}</p>
          <ul className="skill-uses">
            {refs.map((u) => (
              <li key={JSON.stringify([u.kind, u.flow, u.track, u.stage])}>
                <Link to={stageLink(u)} className="mono">{th.skills.useLabel(u, u.track, u.stage)}</Link>
                {!u.enabled ? <span className="tag">{th.skills.stageOff}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : unknown ? (
        <p className="agent-delete__blocked" role="note"><Icon name="alert" size={16} /> {th.agentDelete.unknown}</p>
      ) : locked.length ? (
        <p className="agent-delete__blocked" role="note"><Icon name="lock" size={16} /> {th.agentDelete.locked}</p>
      ) : (
        <>
          <p className="muted">{th.agentDelete.lead}</p>
          <div className="config-actions">
            <button type="button" className="button button--danger" disabled={busy} onClick={() => void start()}>
              {busy ? th.agentEditor.reviewing : th.agentDelete.action}
            </button>
          </div>
        </>
      )}
      {error ? <p className="form-error" role="alert">{error}</p> : null}
    </section>
  );
}
