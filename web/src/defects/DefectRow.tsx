// แถวของ DefectList (ปุ่ม disclosure) + DefectDetail — ทุกช่องมาจาก API (AD-16), ข้อความ lesson เป็น text node (AD-17)
import { type ReactNode, useState } from "react";

import type { Defect } from "../api/types";
import { Icon } from "../components/Icon";
import { en } from "../i18n/en";
import { displayTags, relativeTime, safeExternalUrl } from "./filters";
import { CopyButton, DefectStatusBadge, ExternalLink, MonoBlock, RecurringFlag, SeenBadge } from "./parts";

const MAX_TAGS = 3;
/** ข้อความยาวกว่านี้ (หรือเกิน 6 บรรทัด) ตัดย่อ 6 บรรทัด + "Show more" */
const LONG_TEXT = 420;

function LastSeen({ iso }: { iso: string | null | undefined }) {
  const rel = relativeTime(iso);
  if (!iso || !rel) return <span className="defect-row__last muted">{en.defects.lastSeenUnknown}</span>;
  return (
    <span className="defect-row__last muted">
      <time dateTime={iso} title={iso}>{en.defects.lastSeen(rel)}</time>
    </span>
  );
}

function Tags({ tags }: { tags: string[] }) {
  if (tags.length === 0) return null;
  const extra = tags.length - MAX_TAGS;
  return (
    <span className="defect-row__tags">
      {tags.slice(0, MAX_TAGS).map((tag) => <span key={tag} className="tag defect-tag">{tag}</span>)}
      {extra > 0 ? (
        <span className="tag defect-tag" title={tags.slice(MAX_TAGS).join(", ")} aria-label={en.defects.moreTagsLabel(extra)}>
          {en.defects.moreTags(extra)}
        </span>
      ) : null}
    </span>
  );
}

function Field({ label, children, lead }: { label: string; children: ReactNode; lead?: boolean }) {
  return (
    <section className={`defect-field${lead ? " defect-field--lead" : ""}`}>
      <h3 className="defect-field__label">{label}</h3>
      {children}
    </section>
  );
}

function Prose({ text }: { text: string | null | undefined }) {
  const [open, setOpen] = useState(false);
  if (!text) return <p className="defect-field__empty muted">{en.defects.notRecorded}</p>;
  const long = text.length > LONG_TEXT || text.split("\n").length > 6;
  return (
    <>
      <p className={`defect-prose${long && !open ? " defect-prose--clamped" : ""}`}>{text}</p>
      {long ? (
        <button type="button" className="link-button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? en.defects.showLess : en.defects.showMore}
        </button>
      ) : null}
    </>
  );
}

/** "Ready to promote" (REQ-072 b/c, AD-17): คำสั่งสำเร็จรูปจาก backend เท่านั้น — null (ส่วนใดไม่ปลอดภัย) = ไม่แสดง;
 *  แอปไม่ execute คำสั่ง แค่ให้ copy */
function PromoteHint({ defect }: { defect: Defect }) {
  if (!defect.needsPromote || !defect.promoteCommand) return null;
  return (
    <section className="defect-promote" aria-label={en.defects.promoteTitle}>
      <h3 className="defect-promote__title">
        <Icon name="repeat" size={16} />
        <span>{en.defects.promoteTitle}</span>
      </h3>
      <MonoBlock text={defect.promoteCommand} what={en.defects.promoteWhat} />
      <p className="defect-promote__hint muted">{en.defects.promoteHint}</p>
    </section>
  );
}

export function DefectDetail({ defect, id }: { defect: Defect; id: string }) {
  const memoryUrl = safeExternalUrl(defect.memoryUrl);
  const project = defect.project ?? "";
  return (
    <div className="defect-detail" id={id}>
      <Field label={en.defects.rule} lead>
        {defect.rule ? <p className="defect-prose defect-prose--rule">{defect.rule}</p>
          : <p className="defect-field__empty muted">{en.defects.notRecorded}</p>}
      </Field>
      <PromoteHint defect={defect} />
      <Field label={en.defects.cause}>
        {defect.cause ? <p className="defect-prose">{defect.cause}</p>
          : <p className="defect-field__empty muted">{en.defects.notRecorded}</p>}
      </Field>
      <Field label={en.defects.what}>
        <Prose text={defect.what} />
      </Field>
      <Field label={en.defects.fix}>
        {defect.fixRefs.length === 0 ? (
          <p className="defect-field__empty muted">{en.defects.noFix}</p>
        ) : (
          <ul className="fix-list">
            {defect.fixRefs.map((ref) => {
              const short = ref.sha.slice(0, 7);
              // ลิงก์เฉพาะเมื่อ API ส่ง url (registry มี repo GitHub) — UI ไม่ประกอบ URL เอง
              const url = safeExternalUrl(ref.url);
              return (
                <li key={ref.sha} className="fix-list__item">
                  {url ? (
                    <ExternalLink href={url} className="sha-chip sha-chip--link mono" label={en.defects.commitOnGitHub(ref.sha)}>
                      {short}
                    </ExternalLink>
                  ) : (
                    <span className="sha-chip mono" title={ref.sha}>{short}</span>
                  )}
                  <CopyButton text={ref.sha} what={`commit ${short}`} />
                </li>
              );
            })}
          </ul>
        )}
      </Field>
      <Field label={en.defects.verification}>
        {defect.verification ? <MonoBlock text={defect.verification} what={en.defects.verification.toLowerCase()} />
          : <p className="defect-field__empty muted">{en.defects.noVerification}</p>}
      </Field>
      <Field label={en.defects.evidence}>
        {defect.evidence.length === 0 ? (
          <p className="defect-field__empty muted">{en.defects.noEvidence}</p>
        ) : (
          <ul className="evidence-list">
            {defect.evidence.map((item) => (
              <li key={item.path} className={`evidence-list__item${item.exists ? "" : " evidence-list__item--missing"}`}>
                <Icon name={item.exists ? "check" : "alert"} size={16} />
                <span className="mono">{item.path}</span>
                <span className="muted evidence-list__note">
                  {item.exists ? en.defects.evidenceFound(project) : en.defects.evidenceMissing}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Field>
      <div className="defect-detail__note">
        <span className="muted">{en.defects.notePath}: </span>
        <span className="mono">{defect.notePath}</span>
        {memoryUrl ? (
          <ExternalLink href={memoryUrl} className="defect-detail__memory">
            {en.defects.viewNote}
          </ExternalLink>
        ) : null}
      </div>
    </div>
  );
}

export function DefectRow({ defect, expanded, onToggle }: { defect: Defect; expanded: boolean; onToggle: () => void }) {
  const detailId = `${defect.id}--detail`;
  const tone = defect.needsPromote ? " defect-row--recurring" : defect.status === "prevented" ? " defect-row--prevented" : "";
  return (
    <li className={`defect-row${tone}`} id={defect.id}>
      <button type="button" className="defect-row__button" aria-expanded={expanded} aria-controls={expanded ? detailId : undefined} onClick={onToggle}>
        <span className="defect-row__status"><DefectStatusBadge status={defect.status} /></span>
        <span className="defect-row__title">{defect.title}</span>
        <span className="defect-row__seen"><SeenBadge seen={defect.seen} /></span>
        <span className="defect-row__meta">
          <Tags tags={displayTags(defect)} />
          {defect.agent ? <span className="defect-row__agent"><span className="sr-only">{en.defects.agentLabel}: </span>{defect.agent}</span> : null}
        </span>
        <LastSeen iso={defect.lastSeen} />
        {defect.recurring ? <span className="defect-row__flag"><RecurringFlag defect={defect} /></span> : null}
        <span className="defect-row__chevron" aria-hidden="true"><Icon name="chevron" size={18} /></span>
      </button>
      {expanded ? <DefectDetail defect={defect} id={detailId} /> : null}
    </li>
  );
}
