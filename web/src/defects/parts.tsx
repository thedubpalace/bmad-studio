// ชิ้นส่วนเล็กของหน้า Defects — ข้อความทั้งหมดเป็น text node (AD-17: ข้อความ lesson เป็น untrusted)
import { type ReactNode, useEffect, useRef, useState } from "react";

import type { Defect, DefectAvailability } from "../api/types";
import { Icon, type IconName } from "../components/Icon";
import { en } from "../i18n/en";

const STATUS_ICON: Record<Defect["status"], IconName> = { open: "pending", fixed: "wrench", prevented: "shield" };

/** ไอคอน + ข้อความ (สีไม่ใช่ช่องทางเดียว) — สถานะมาจาก API */
export function DefectStatusBadge({ status }: { status: Defect["status"] }) {
  const help = en.defects.statusHelp[status];
  return (
    <span className={`defect-status defect-status--${status}`} title={help} aria-label={help} role="img">
      <Icon name={STATUS_ICON[status]} size={16} />
      <span aria-hidden="true">{en.defects.status[status]}</span>
    </span>
  );
}

export function SeenBadge({ seen }: { seen: number }) {
  return (
    <span className={`seen-badge mono${seen >= 2 ? " seen-badge--many" : ""}`} aria-label={en.defects.seenLabel(seen)}
          role="img">
      <span aria-hidden="true">×{seen}</span>
    </span>
  );
}

/** แสดงเฉพาะเมื่อ API บอกว่า recurring; promoted แล้ว = ชิปจาง */
export function RecurringFlag({ defect }: { defect: Pick<Defect, "recurring" | "promoted"> }) {
  if (!defect.recurring) return null;
  return (
    <span className={`recurring-flag${defect.promoted ? " recurring-flag--promoted" : ""}`}>
      <Icon name="repeat" size={14} />
      <span>{defect.promoted ? en.defects.recurringPromoted : en.defects.recurringNotPromoted}</span>
    </span>
  );
}

/** ปุ่ม copy + live region (ข้อความ "Copied" อ่านโดย screen reader) */
export function CopyButton({ text, what }: { text: string; what: string }) {
  const [state, setState] = useState<"idle" | "ok" | "fail">("idle");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const done = (next: "ok" | "fail") => {
    setState(next);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState("idle"), 2000);
  };
  return (
    <span className="copy-button">
      <button type="button" className="button button--secondary copy-button__button" aria-label={en.defects.copyLabel(what)}
              onClick={() => {
                const clip = typeof navigator !== "undefined" ? navigator.clipboard : undefined;
                if (!clip) {
                  done("fail");
                  return;
                }
                clip.writeText(text).then(() => done("ok"), () => done("fail"));
              }}>
        <Icon name={state === "ok" ? "check" : "copy"} size={16} />
        <span aria-hidden="true">{state === "ok" ? en.defects.copied : state === "fail" ? en.defects.copyFailed : en.defects.copy}</span>
      </button>
      <span className="sr-only" role="status">{state === "ok" ? en.defects.copied : state === "fail" ? en.defects.copyFailed : ""}</span>
    </span>
  );
}

/** mono block ที่ wrap ได้ + ปุ่ม copy (บนมือถือปุ่มอยู่บรรทัดแยกใต้บล็อก) */
export function MonoBlock({ text, what }: { text: string; what: string }) {
  return (
    <div className="mono-block">
      <pre className="mono-block__text mono">{text}</pre>
      <CopyButton text={text} what={what} />
    </div>
  );
}

/** ลิงก์ภายนอก: แท็บใหม่ + rel="noopener noreferrer" เสมอ (AD-17) */
export function ExternalLink({ href, children, className, label }: {
  href: string; children: ReactNode; className?: string; label?: string;
}) {
  return (
    <a className={className} href={href} target="_blank" rel="noopener noreferrer" title={label}
       aria-label={label ? `${label} ${en.defects.newTab}` : undefined}>
      {children}
      <Icon name="external" size={16} />
      <span className="sr-only"> {en.defects.newTab}</span>
    </a>
  );
}

/** vault ไม่พร้อม (AD-17): warn ไม่ใช่ danger และไม่มีตัวเลข — ใช้ทั้งหน้าโปรเจกต์และ /defects */
export function UnavailableBanner({ availability, onRetry }: { availability: DefectAvailability; onRetry: () => void }) {
  const reason = availability.reason ? en.defects.unavailableReason[availability.reason] ?? availability.reason : null;
  return (
    <div className="banner banner--warn defects-banner defects-banner--unavailable" role="status">
      <Icon name="alert" size={18} />
      <div className="defects-banner__body">
        <p className="banner__title">{en.defects.unavailableTitle}</p>
        {reason ? <p>{reason}</p> : null}
        <p className="muted">{en.defects.unavailableFix}</p>
        {availability.vaultPath ? (
          <p className="defects-banner__path">
            <span className="muted">{en.defects.vaultPath}: </span>
            <span className="mono">{availability.vaultPath}</span>
          </p>
        ) : null}
      </div>
      <div className="banner__actions">
        <button type="button" className="button button--secondary" onClick={onRetry}>{en.errors.retry}</button>
      </div>
    </div>
  );
}

/** เรียก API ไม่สำเร็จ (5xx/network) ≠ unavailable */
export function ErrorBanner({ title, detail, onRetry }: { title: string; detail?: string | null; onRetry?: () => void }) {
  return (
    <div className="banner banner--danger defects-banner" role="alert">
      <Icon name="alert" size={18} />
      <p>
        <span className="banner__title">{title}</span>
        {detail ? <span className="defects-banner__detail">{detail}</span> : null}
      </p>
      {onRetry ? (
        <div className="banner__actions">
          <button type="button" className="button button--secondary" onClick={onRetry}>{en.errors.retry}</button>
        </div>
      ) : null}
    </div>
  );
}

export function PartialBanner({ availability }: { availability: DefectAvailability }) {
  if (availability.state !== "partial" || availability.unreadable <= 0) return null;
  return (
    <p className="banner defects-banner defects-banner--partial" role="status">
      <Icon name="alert" size={18} />
      <span>{en.defects.partial(availability.unreadable)}</span>
    </p>
  );
}
