// /agents — รายการ agent ของ Veda (REQ-042, UX-DR10). description/body เป็นข้อความล้วน (React escape) — เป็นข้อมูล ไม่ใช่คำสั่ง
import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { Link } from "react-router";

import { api, ApiError } from "../api/client";
import type { AgentList as AgentListData, AgentSummary } from "../api/types";
import { Icon } from "../components/Icon";
import { th } from "../i18n/th";

type State = { kind: "loading" } | { kind: "ready"; data: AgentListData } | { kind: "error"; message: string };

export function AgentTags({ agent }: { agent: AgentSummary }) {
  const count = agent.referenceCount ?? 0;
  return (
    <p className="item__tags">
      {agent.referencesKnown === false ? (
        <span className="tag tag--warn">{th.agents.referencesUnknown}</span>
      ) : count > 0 ? (
        <span className="tag">{th.agents.referenced(count)}</span>
      ) : (
        <span className="tag">{th.agents.unreferenced}</span>
      )}
      {agent.inDispatchTable === false ? <span className="tag tag--warn">{th.agents.notInDispatch}</span> : null}
      {agent.descriptionIssues?.length ? (
        <span className="tag tag--danger"><Icon name="alert" size={14} /> {th.agents.descriptionNeedsFix}</span>
      ) : null}
      {agent.issues?.length && !agent.descriptionIssues?.length ? (
        <span className="tag tag--danger"><Icon name="alert" size={14} /> {th.agents.fileIssues}</span>
      ) : null}
    </p>
  );
}

function AgentRow({ agent }: { agent: AgentSummary }) {
  return (
    <li className="item agent-row">
      <p className="item__name">
        <Link className="mono agent-row__link" to={`/agents/${encodeURIComponent(agent.name)}`}>{agent.name}</Link>
      </p>
      <p className="item__desc">{agent.description || th.agents.noDescription}</p>
      <p className="agent-row__meta muted">
        <span className="mono">{agent.model ?? th.agents.modelInherit}</span>
        {" · "}
        <span>{agent.tools ? agent.tools.join(", ") : th.agents.toolsAll}</span>
      </p>
      <AgentTags agent={agent} />
    </li>
  );
}

export function SubmoduleBadge() {
  return (
    <span className="tag tag--warn agent-submodule" title={th.agents.submoduleHint}>
      {th.agents.submodule}
    </span>
  );
}

export function AgentList() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [query, setQuery] = useState("");
  const searchId = useId();

  const load = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      setState({ kind: "ready", data: await api.get<AgentListData>("/api/agents") });
    } catch (cause) {
      setState({ kind: "error", message: cause instanceof ApiError ? cause.message : th.agents.loadFailed });
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const visible = useMemo(() => {
    if (state.kind !== "ready") return [];
    const q = query.trim().toLowerCase();
    return state.data.agents.filter((a) => !q || a.name.includes(q) || a.description.toLowerCase().includes(q));
  }, [state, query]);

  if (state.kind === "loading") {
    return <section className="panel glass" aria-busy="true"><p className="muted">{th.agents.loading}</p></section>;
  }
  if (state.kind === "error") {
    return (
      <section className="panel surface-solid error-panel" role="alert">
        <p className="error-panel__title"><Icon name="alert" /><span>{th.agents.loadFailed}</span></p>
        <p>{state.message}</p>
        <button type="button" className="button button--secondary" onClick={() => void load()}>{th.errors.retry}</button>
      </section>
    );
  }
  const unreadable = state.data.unreadableFlows ?? [];
  return (
    <section className="panel glass agent-list" aria-labelledby="agents-title">
      <div className="agent-list__head">
        <h2 id="agents-title" className="section-title">{th.agents.title} <SubmoduleBadge /></h2>
        <Link className="button button--primary" to="/agents/new">{th.agents.create}</Link>
      </div>
      <p className="muted">{th.agents.lead}</p>
      {state.data.legacyBackup ? (
        <p className="form-error" role="status"><Icon name="alert" size={16} /> {th.agents.legacyBackup}</p>
      ) : null}
      {unreadable.length ? (
        <p className="form-error" role="status">
          <Icon name="alert" size={16} /> {th.agents.unreadableFlows(unreadable.map((u) => u.flow).join(", "))}
        </p>
      ) : null}
      <div className="field">
        <label className="field__label" htmlFor={searchId}>{th.agents.search}</label>
        <input id={searchId} className="input" type="search" value={query} onChange={(e) => setQuery(e.target.value)} />
      </div>
      {visible.length ? (
        <ul className="item-list">{visible.map((a) => <AgentRow key={a.name} agent={a} />)}</ul>
      ) : (
        <p className="muted">{state.data.agents.length ? th.agents.noMatch : th.agents.empty}</p>
      )}
    </section>
  );
}
