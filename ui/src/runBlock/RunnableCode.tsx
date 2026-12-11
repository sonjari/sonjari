// 답 속 셸 명령 칸 — [복사] [▶ 실행] + 그 자리 확인 카드 (2026-12-07 · 설계_파일칸_실행단추 §1).
//
// 사람이 누를 때만 움직인다: ▶ → 서버가 등급 + 일회용 확인표 → 카드에 **명령 전문** → 사람이 「지금 실행」 → 결과.
// 화면은 서버가 매긴 등급만 그린다(여기서 다시 판정하지 않는다). 지움 · 관리자 등급은 체크를 해야 실행 단추가 켜진다.
import { useCallback, useEffect, useRef, useState } from "react";
import { openExternalUrl } from "../backend";
import { t } from "../i18n";
import { explainRunError, httpRunApi, type Prepared, type RunApi, type RunCategory, type RunResult } from "./runApi";
import { shellLabel } from "./shellFence";
import "./runBlock.css";

type Phase =
  | { name: "idle" }
  | { name: "preparing" }
  | { name: "confirm"; prepared: Prepared }
  | { name: "running"; prepared: Prepared }
  | { name: "done"; prepared: Prepared; result: RunResult; seconds: number }
  | { name: "error"; message: string };

function categoryLabel(category: RunCategory): string {
  if (category === "high") return t("지움 · 관리자");
  return category === "change" ? t("설정 바꿈") : t("읽기만");
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function RunnableCode({ command, shell, jobId, api = httpRunApi }: { command: string; shell: string; jobId?: string; api?: RunApi }) {
  const [phase, setPhase] = useState<Phase>({ name: "idle" });
  const [checked, setChecked] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [copied, setCopied] = useState<"" | "code" | "output">("");
  const alive = useRef(true);
  // StrictMode 는 효과를 한 번 접었다 다시 펴므로 켜는 쪽도 여기서 한다(안 그러면 개발 화면에서 결과가 안 찍힌다).
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const flash = useCallback((what: "code" | "output") => {
    setCopied(what);
    window.setTimeout(() => alive.current && setCopied(""), 1500);
  }, []);

  // 실행 중 경과 시간 — 1초마다.
  const running = phase.name === "running";
  useEffect(() => {
    if (!running) return undefined;
    setElapsed(0);
    const started = Date.now();
    const timer = window.setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [running]);

  const prepare = async () => {
    setChecked(false);
    setPhase({ name: "preparing" });
    try {
      const prepared = jobId ? await api.prepare(command, shell, jobId) : await api.prepare(command, shell);
      if (alive.current) setPhase({ name: "confirm", prepared });
    } catch (error) {
      if (alive.current) setPhase({ name: "error", message: explainRunError(error instanceof Error ? error.message : String(error)) });
    }
  };

  const execute = async (prepared: Prepared) => {
    setPhase({ name: "running", prepared });
    const started = Date.now();
    try {
      // 서버는 기억해 둔 명령을 돌린다 — 화면에 보인 명령을 같이 보내 바꿔치기가 없음을 서버가 대조한다.
      const result = await api.execute(prepared.ticket, prepared.command, prepared.high && checked);
      if (alive.current) setPhase({ name: "done", prepared, result, seconds: Math.max(0, (Date.now() - started) / 1000) });
    } catch (error) {
      if (alive.current) setPhase({ name: "error", message: explainRunError(error instanceof Error ? error.message : String(error)) });
    }
  };

  const busy = phase.name === "preparing" || phase.name === "running";
  const prepared = phase.name === "confirm" || phase.name === "running" || phase.name === "done" ? phase.prepared : null;
  const high = Boolean(prepared?.high);

  return (
    <div className="run-block" data-run-phase={phase.name}>
      <div className="run-block-top">
        <span>{shellLabel(shell)}</span>
        <span className="run-block-actions">
          {phase.name === "running" && <span className="run-block-live" role="status"><i className="run-block-spin" aria-hidden />{t("실행 중 · {0}초", elapsed)}</span>}
          <button type="button" className="run-btn" onClick={async () => { if (await copyText(command)) flash("code"); }}>
            {copied === "code" ? t("복사됨") : t("복사")}
          </button>
          <button type="button" className="run-btn run-btn-go" disabled={busy || phase.name === "confirm"} onClick={() => void prepare()}>
            {phase.name === "preparing" ? t("준비하는 중…") : t("▶ 실행")}
          </button>
        </span>
      </div>
      <pre className="run-block-code"><code>{command}</code></pre>

      {phase.name === "confirm" && prepared && (
        <section className={`run-confirm${high ? " is-high" : ""}`} aria-label={t("명령 실행 확인")}>
          <h4>
            {high ? t("되돌릴 수 없는 명령일 수 있습니다") : t("이 명령을 실행할까요?")}
            <span className={`run-chip is-${prepared.category}`}>{categoryLabel(prepared.category)}</span>
          </h4>
          <pre className="run-full" tabIndex={0}>{prepared.command}</pre>
          {high && (
            <label className="run-check">
              <input type="checkbox" checked={checked} onChange={(event) => setChecked(event.target.checked)} />
              <span>{t("무엇이 바뀌는지 확인했습니다")}</span>
            </label>
          )}
          <div className="run-confirm-acts">
            <button type="button" className={`run-go${high ? " is-stop" : ""}`} disabled={high && !checked} onClick={() => void execute(prepared)}>{t("지금 실행")}</button>
            <button type="button" className="run-btn" onClick={() => setPhase({ name: "idle" })}>{t("실행 그만두기")}</button>
            <span className="run-note">{t("손자리는 사람이 누를 때만 실행합니다")}</span>
          </div>
        </section>
      )}

      {phase.name === "done" && (
        <div className="run-result" role="status">
          <pre className="run-out">{phase.result.preview_url ? (
            <a href={phase.result.preview_url} target="_blank" rel="noreferrer" onClick={(event) => {
              event.preventDefault();
              void openExternalUrl(event.currentTarget.href);
            }}>{phase.result.preview_url}</a>
          ) : phase.result.output.trim() || t("출력 없음")}</pre>
          <div className="run-result-bar">
            {phase.result.preview_url ? <span className="run-done is-ok">{t("미리보기")}</span> : phase.result.ok
              ? <span className="run-done is-ok">{t("✓ 끝 · 종료 코드 {0} · {1}초", phase.result.exit_code ?? 0, phase.seconds.toFixed(1))}</span>
              : <span className="run-done is-fail">{t("종료 코드 {0} · {1}초", phase.result.exit_code ?? "?", phase.seconds.toFixed(1))}</span>}
            {phase.result.timed_out && <span className="run-note">{t("시간 제한에 걸려 멈췄습니다")}</span>}
            <button type="button" className="run-btn" onClick={() => void prepare()}>{t("다시 실행")}</button>
            <button type="button" className="run-btn" onClick={async () => { if (await copyText(phase.result.output)) flash("output"); }}>
              {copied === "output" ? t("복사됨") : t("결과 복사")}
            </button>
          </div>
        </div>
      )}

      {phase.name === "error" && (
        <p className="run-error" role="alert">
          {phase.message}
          <button type="button" className="run-btn" onClick={() => setPhase({ name: "idle" })}>{t("닫기")}</button>
        </p>
      )}
    </div>
  );
}
