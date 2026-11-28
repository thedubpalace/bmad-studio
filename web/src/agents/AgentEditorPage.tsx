import { useParams } from "react-router";

import { AgentEditor } from "./AgentEditor";

/** ห่อ AgentEditor ด้วย key ของชื่อ — เปลี่ยน agent แล้ว state ของฟอร์มเริ่มใหม่ */
export function AgentEditorPage({ create = false }: { create?: boolean }) {
  const { name = "" } = useParams();
  const target = create ? null : name;
  return <AgentEditor key={target ?? "new"} name={target} />;
}
