import { t } from "../i18n";
import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, Check, Loader2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { JarvisClient } from "../backend";
import type { SelfCheckOrgan, SelfCheckStatus, SelfHealPlan } from "../types";
import { OllamaReinstallLink } from "../setup/OllamaReinstallLink";
import { BUSY_PHASES, outcomeText, planText, progressText } from "./healCopy";

/**
 * **켤 때 스스로 점검한 결과** — 고장일 때만 한 줄 (2026-09-18).
 *
 * ## 왜
 *
 * 노트북 온텔릭은 서버는 켜지고 목록도 답하는데 모델을 하나도 못 올리는 채로 있었다. 점검 도구는 있었지만
 * 사람이 「너 괜찮아?」라고 물을 때만 돌았다. 그래서 켤 때 엔진·모델을 한 번 보고(`boot_check`), 여기서는
 * **고장이 있을 때만** 그 한 줄을 보여 준다 — 늘 떠 있는 상태 표시는 사람이 읽는 법을 잊는다(업데이트 줄과 같은 규칙).
 *
 * ## 고치기
 *
 * 백엔드가 「이 버튼으로 고칠 수 있다」고 말한 것(`healer`)만 누를 수 있다. 고쳤다는 말은 증거가 아니라서,
 * 누른 뒤 백엔드가 **다시 점검한 결과**로 줄을 바꾼다.
 */
const POLL_MS = 15_000;
const QUIET_AFTER_MS = 10 * 60 * 1000;
const PROGRESS_MS = 2_000;

const HEALER_LABEL: Record<string, string> = {
  repair_ollama: t("Ollama 고치기"),
  reload_model: t("모델 다시 올리기"),
  restart_tts: t("음성 다시 켜기"),
  restart_browser: t("브라우저 다시 켜기"),
};

export function HealthBar({ client }: { client: JarvisClient | null }) {
  const [status, setStatus] = useState<SelfCheckStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [busyAction, setBusyAction] = useState("");
  // 누르기 전 확인(「Ollama 고치기」만 — 몇 분짜리 다시 받기다) · 고치는 동안의 진행 · 끝난 뒤의 말(12-10).
  const [confirm, setConfirm] = useState<{ action: string; plan: SelfHealPlan | null; loading: boolean } | null>(null);
  const [progress, setProgress] = useState<{ line: string; percent: number | null } | null>(null);
  const [outcome, setOutcome] = useState<ReturnType<typeof outcomeText> | null>(null);
  const seenBusy = useRef(false);
  // 진단 파일 안내는 고장 설명과 **다른 말**이다 — 본문 뒤에 이어 붙이면 「너무 느립니다 … — 진단 파일을 …」처럼
  // 한 문장으로 읽혀 무엇이 고장이고 무엇이 안내인지 갈리지 않았다(2026-09-18 노트북). 그래서 따로 쥐고 따로 그린다.
  const [diagnostics, setDiagnostics] = useState("");
  const [dismissed, setDismissed] = useState(false);
  const alive = useRef(true);
  const started = useRef(Date.now());

  // ★ 켤 때 true 로 **되돌려야** 한다. 개발 모드(StrictMode)는 붙였다 떼었다 다시 붙이는데, 떼면서 false 가 된 채로
  //   남아 점검 결과를 영영 안 그렸다(2026-09-18 리허설에서 발견). 릴리스에서는 안 보이지만 한 번 떼었다 붙는 순간 같은 일이다.
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const read = useCallback(async () => {
    if (!client) return;
    try {
      const next = await client.getSelfCheck();
      if (alive.current) setStatus(next);
    } catch {
      // 본체가 꺼져 있는 것은 흔한 일이다 — 그때마다 빨간 것을 띄우면 무시하는 법을 배운다.
    }
  }, [client]);

  // 켤 때 점검은 몇십 초 뒤에 끝난다 — 결과가 올 때까지만 자주 묻고, 받고 나면 가끔 묻는다.
  // ★ `status` 를 의존성에 넣으면 안 된다. 결과가 올 때마다 효과가 다시 돌며 **즉시 또 묻고**, 그 답이 또 새 결과라
  //   요청이 요청을 불렀다 — 리허설 실측 5초에 232번(2026-09-18). 타이머는 최신 결과를 ref 로만 본다.
  const statusRef = useRef<SelfCheckStatus | null>(null);
  statusRef.current = status;
  useEffect(() => {
    void read();
    const timer = window.setInterval(() => {
      const last = statusRef.current;
      // ★ 고장이 떠 있으면 10분이 지나도 계속 묻는다(2026-09-29 밤 AWS). 새 PC 는 마법사가 10분을 넘기기도 하는데,
      //   그 뒤에 묻기를 멈추면 백엔드가 「이제 괜찮다」고 해도 빨간 줄이 안 사라진다.
      const stillDown = Boolean(last?.organs?.some((organ) => organ.state === "down"));
      if (last && !last.pending && !stillDown && Date.now() - started.current > QUIET_AFTER_MS) return;
      void read();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [read]);

  // 고치는 동안 진행을 묻는다(12-10 노트북: 몇 분 동안 「고치는 중입니다」 한 줄뿐이었다). 고치기 요청은 끝날 때까지 붙잡혀 있으니
  // 진행은 따로 묻는다 — 설치기의 단계 · 받은 바이트. 「Ollama 고치기」일 때만(다른 고치기는 몇 초다).
  useEffect(() => {
    if (!busy || busyAction !== "repair_ollama" || !client) return;
    seenBusy.current = false;
    let stopped = false;
    const poll = async () => {
      try {
        const next = await client.getHealProgress();
        if (stopped || !alive.current) return;
        if (BUSY_PHASES.has(String(next.phase || ""))) seenBusy.current = true;
        setProgress(progressText(next, seenBusy.current));
      } catch {
        // 진행을 못 읽어도 고치기는 계속된다 — 마지막 줄을 그대로 둔다.
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), PROGRESS_MS);
    return () => { stopped = true; window.clearInterval(timer); };
  }, [busy, busyAction, client]);

  const down: SelfCheckOrgan[] = (status?.organs ?? []).filter((organ) => organ.state === "down");
  if (dismissed || (!busy && !down.length && !outcome && !confirm)) return null;

  const exportDiagnostics = async () => {
    if (!client) return;
    try {
      await client.exportDiagnostics();
      await client.openFolder("diagnostics");
      setDiagnostics(t("진단 파일을 만들고 폴더를 열었습니다 — 그 파일을 보내 주시면 원인을 볼 수 있습니다."));
    } catch (reason) {
      setDiagnostics(t("진단 파일을 만들지 못했습니다 — {0}", reason instanceof Error ? reason.message : String(reason)));
    }
  };

  const heal = async (action: string) => {
    if (!client) return;
    setConfirm(null);
    setOutcome(null);
    setProgress(null);
    setBusyAction(action);
    setBusy(true);
    try {
      const result = await client.healSelf(action);
      const after = await client.getSelfCheck();
      if (alive.current) setStatus(after);
      const stillDown = (after?.organs ?? []).some((organ) => organ.state === "down");
      setOutcome(outcomeText(action, result, stillDown));
    } catch (reason) {
      setOutcome({ kind: "failed", head: t("Sonjari 점검에서 문제가 보입니다"),
        body: reason instanceof Error ? reason.message : t("고치지 못했습니다") });
    } finally {
      setBusy(false);
      setProgress(null);
    }
  };

  // 「Ollama 고치기」는 몇 분짜리 다시 받기일 수 있다 — 무엇을 하는지(크기 · 판 바뀜)를 먼저 보이고 한 번 더 누르게 한다(12-10).
  const askFirst = async (action: string) => {
    if (action !== "repair_ollama" || !client) {
      void heal(action);
      return;
    }
    setConfirm({ action, plan: null, loading: true });
    let plan: SelfHealPlan | null = null;
    try {
      plan = await client.getHealPlan(action);
    } catch {
      plan = null; // 계획을 못 읽어도 「다시 받을 수 있다 · 크기 모름」으로 묻는다
    }
    if (alive.current) setConfirm((now) => (now && now.action === action ? { action, plan: plan ?? { action, downloads: true }, loading: false } : now));
  };

  const finished = !busy && !confirm && outcome !== null;
  const fixedNow = finished && outcome.kind !== "failed" && !down.length;
  const asking = !busy && confirm !== null;
  const confirmText = confirm && !confirm.loading ? planText(confirm.plan) : null;
  // 두 번째 줄 — 고치기 결과(아직 그대로면)와 진단 파일 안내. 본문과 섞지 않는다.
  const followUp = [!busy && !asking && !fixedNow && outcome ? outcome.body : "", !busy && !asking && !fixedNow ? diagnostics : ""].filter(Boolean);
  const head = busy
    ? progress?.line ?? t("고치는 중입니다 — 끝나면 다시 점검합니다")
    : asking ? t("Ollama를 다시 받아 고칩니다")
    : fixedNow ? outcome.head : t("Sonjari 점검에서 문제가 보입니다");
  return (
    <AnimatePresence>
      <motion.div
        className={`update-bar health-bar${fixedNow ? " good" : " bad"}`}
        role="status"
        initial={{ opacity: 0, y: -8 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -8 }}
      >
        {busy || confirm?.loading ? <Loader2 size={14} className="spin" /> : fixedNow ? <Check size={14} /> : <AlertTriangle size={14} />}
        <b>{head}</b>
        {busy && progress?.percent != null && (
          <progress className="health-bar-progress" max={100} value={progress.percent} aria-label={t("받은 정도")} />
        )}
        {asking && <span>{confirm.loading ? t("무엇을 할지 확인하는 중입니다") : confirmText?.lines.join(" ")}</span>}
        {asking && !confirm.loading && confirmText && (
          <div className="health-bar-actions">
            <button onClick={() => void heal(confirm.action)}>{confirmText.confirm}</button>
            <button onClick={() => setConfirm(null)}>{t("취소")}</button>
          </div>
        )}
        {!busy && !asking && <span>{fixedNow ? outcome.body : down.map((organ) => organ.detail).join(" · ")}
          {!fixedNow && down.some(organ => ["repair_ollama", "reinstall_external_ollama"].includes(organ.healer)) &&
            <> {t("파일이 격리됐다면 Windows 보안의 보호 기록을 확인해 주세요.")}</>}
        </span>}
        {!busy && !asking && (
          <div className="health-bar-actions">
            {!fixedNow && down.some(organ => organ.healer === "reinstall_external_ollama") && <OllamaReinstallLink />}
            {!fixedNow && down.filter((organ) => organ.healer && organ.healer !== "reinstall_external_ollama").slice(0, 1).map((organ) => (
              <button key={organ.healer} onClick={() => void askFirst(organ.healer)}>
                {HEALER_LABEL[organ.healer] ?? t("고치기")}
              </button>
            ))}
            {/* 고칠 버튼이 없거나 고쳐도 그대로면 — 원인이 보이는 파일을 만들어 폴더를 연다(설정 화면의 그 기능).
                오늘 노트북 진단은 PowerShell 명령 여덟 번이었다. 그 여덟 번이 이 파일 하나에 들어 있다. */}
            {!fixedNow && (
              <button onClick={() => void exportDiagnostics()}>
                {diagnostics ? t("진단 파일 다시 만들기") : t("진단 파일 만들기")}
              </button>
            )}
            {(fixedNow || !down.some((organ) => organ.healer)) && (
              <button onClick={() => setDismissed(true)}>{t("알겠습니다")}</button>
            )}
          </div>
        )}
        {followUp.length > 0 && (
          <p className="health-bar-note">{followUp.join(" ")}</p>
        )}
      </motion.div>
    </AnimatePresence>
  );
}
