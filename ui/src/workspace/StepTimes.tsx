/**
 * 걸음별 시간 (12-01 시안 2 · 대표 「클릭하는 건 좋은데 너무 느리다」).
 *
 * 끝난 판의 `GET /v1/jobs/{id}` → `agent_trace.steps[]._stage_ms`(도구 한 번 안의 구간) · `took_ms`,
 * `agent_trace._stage_ms`(판 전체: 모델 · 도구 · 라우팅 · 검증 · 답 쓰기)를 막대로 보인다. 값은 백엔드가 잰 것 그대로 — 지어내지 않는다.
 * 구간 기록이 없는 옛 판은 걸음 전체 시간만 한 색으로.
 */
import { t } from "../i18n";
import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import type { JarvisClient } from "../backend";
import type { JobDetail } from "../types";
import "./stepTimes.css";

/** 구간 이름 → 사람이 읽는 다섯 묶음. 모르는 이름은 「그 밖」. */
const GROUP: Record<string, Bucket> = {
  worker_queue: "wait", background_yield: "wait", wait_for_load_state: "wait", document_ready: "wait",
  find_element: "find", current_page: "find", observe_before: "find", signals_before: "find",
  guarded_click: "act", navigate: "act", new_window: "act",
  await_any_change: "settle", await_expected_change: "settle", visual_pause: "settle", show_visual: "settle",
  capture: "other", restore_focus: "other", worker_other: "other",
};
type Bucket = "wait" | "find" | "act" | "settle" | "other";
const BUCKETS: Bucket[] = ["wait", "find", "act", "settle", "other"];
export const BUCKET_LABEL: Record<Bucket, string> = {
  wait: "차례 · 로딩 기다림", find: "찾기", act: "누르기 · 열기", settle: "화면 바뀜 기다림", other: "찍기 · 그 밖",
};
const JOB_LABEL: Record<string, string> = {
  model_wall: "모델", tool_wall: "도구", routing: "판단", verification: "검증", answer_write: "답 쓰기",
  answer_delivery: "답 보내기", read_capture: "읽은 화면 찍기", agent_other: "그 밖", other: "그 밖",
};

interface Row { step: number; tool: string; took: number; parts: Record<Bucket, number> | null; }

export function rowsOf(detail: JobDetail | null): Row[] {
  const steps = (detail?.result?.agent_trace?.steps ?? []) as unknown as Array<Record<string, unknown>>;
  return steps.map((step) => {
    const raw = step._stage_ms as Record<string, number> | undefined;
    let parts: Record<Bucket, number> | null = null;
    if (raw && typeof raw === "object") {
      parts = { wait: 0, find: 0, act: 0, settle: 0, other: 0 };
      for (const [name, ms] of Object.entries(raw)) if (typeof ms === "number" && ms > 0) parts[GROUP[name] ?? "other"] += ms;
    }
    return { step: Number(step.step) || 0, tool: String(step.tool ?? ""), took: Number(step.took_ms) || 0, parts };
  });
}

export function biggest(parts: Record<Bucket, number> | null): Bucket | null {
  if (!parts) return null;
  return BUCKETS.reduce<Bucket | null>((best, key) => (parts[key] > (best ? parts[best] : 0) ? key : best), null);
}

const sec = (ms: number) => (ms >= 10_000 ? `${Math.round(ms / 1000)}${t("초")}` : `${(ms / 1000).toFixed(1)}${t("초")}`);

export function StepTimes({ client, jobId }: { client: JarvisClient | null; jobId: string }) {
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    if (!client || !jobId) return;
    let alive = true;
    client.getJob(jobId).then((next) => alive && setDetail(next)).catch(() => alive && setError(true));
    return () => { alive = false; };
  }, [client, jobId]);

  if (error) return <p className="st-note">{t("시간 기록을 읽지 못했습니다")}</p>;
  if (!detail) return <p className="st-note"><Loader2 size={12} className="spin" /> {t("시간 기록을 읽는 중")}</p>;
  const rows = rowsOf(detail);
  if (!rows.length) return <p className="st-note">{t("도구를 쓴 걸음이 없습니다")}</p>;
  const max = Math.max(...rows.map((row) => row.took), 1);
  const slowest = rows.reduce((a, b) => (b.took > a.took ? b : a));
  const job = (detail.result?.agent_trace as { _stage_ms?: Record<string, number> } | undefined)?._stage_ms;
  const jobParts = job ? Object.entries(job).filter(([, ms]) => ms >= 500).sort((a, b) => b[1] - a[1]) : [];
  const hasParts = rows.some((row) => row.parts);
  const why = biggest(slowest.parts);

  return (
    <div className="st" aria-label={t("걸음별 시간")}>
      {jobParts.length > 0 && (
        <p className="st-job">{jobParts.map(([name, ms]) => `${t(JOB_LABEL[name] ?? "그 밖")} ${sec(ms)}`).join(" · ")}</p>
      )}
      {hasParts && (
        <div className="st-legend">{BUCKETS.map((key) => <span key={key}><i className={`st-${key}`} />{t(BUCKET_LABEL[key])}</span>)}</div>
      )}
      <ol className="st-rows">
        {rows.map((row) => (
          <li key={row.step} className={row === slowest ? "slow" : ""}>
            <span className="st-n">{row.step}</span>
            <span className="st-bar" style={{ width: `${Math.max(2, (row.took / max) * 100)}%` }} title={row.tool}>
              {row.parts
                ? BUCKETS.map((key) => row.parts![key] > 0 && (
                  <i key={key} className={`st-${key}`} style={{ flexGrow: row.parts![key] }} />
                ))
                : <i className="st-plain" style={{ flexGrow: 1 }} />}
            </span>
            <span className="st-s">{sec(row.took)}</span>
          </li>
        ))}
      </ol>
      <p className="st-why">
        {t("가장 오래 걸린 걸음 {0} · {1}", slowest.step, sec(slowest.took))}
        {why ? ` · ${t("대부분 {0}", t(BUCKET_LABEL[why]))}` : ""}
      </p>
      {!hasParts && <p className="st-note">{t("이 판은 구간 기록 전 판이라 걸음 전체 시간만 보입니다")}</p>}
    </div>
  );
}
