import { useEffect, useRef, useState, type ReactNode } from "react";
import { locale, t } from "../i18n";
import type { EngineAssets, EngineProgress, EngineStatus, EngineTuning, SetupApi } from "../setup/setupApi";
import "./engine-settings.css";

const count = (n: number) => n.toLocaleString(locale());
const mib = (n: number) => count(n) + " MiB";
const gb = (n: number) => (n / 1_000_000_000).toLocaleString(locale(), {maximumFractionDigits:1});
const receiving = (status?: EngineAssets["status"]) =>
  status === "downloading" || status === "retrying" || status === "verifying" || status === "unpacking" || status === "cancelling";

function downloadLabel(assets: EngineAssets, percent: number) {
  if (assets.status === "cancelling") return t("받기 취소 중");
  if (assets.status === "retrying") return t("연결이 끊겼습니다. {0}초 뒤 이어 받습니다.", assets.retry_in_sec ?? 0);
  if (assets.status === "verifying") return t("받은 파일 확인 중");
  if (assets.status === "unpacking") return t("실행 파일 푸는 중");
  return t("받는 중 {0}%", percent);
}

/** 엔진을 바꾸는 동안의 단계를 사람 말로(12-05 · `GET /v1/engine/progress`). 실제로 실행된 단계만 온다 — 모르는 값은 그대로. */
export function progressText(p: EngineProgress | null): string {
  if (!p) return "";
  switch (p.stage) {
    case "off": case "ready": return "";
    case "starting": return t("엔진 시작하는 중");
    case "pause_watchdog": return t("감시 잠시 멈추는 중");
    case "unload_ollama": return t("Ollama 모델 내리는 중");
    case "stop_ollama": return t("Ollama 끄는 중");
    case "verify_model":
      // 바이트는 파일을 읽은 양이다 — 그래픽카드에 올라간 양과 다르다.
      return p.total_bytes ? t("모델 파일 확인 중 {0}%", Math.floor(100 * (p.read_bytes ?? 0) / p.total_bytes))
        : t("모델 파일 확인 중");
    case "measure_engine": return "";
    case "load_engine": return t("엔진에 모델 올리는 중");
    case "prepare_slots": return t("슬롯 준비하는 중");
    case "restoring_ollama": return t("Ollama 로 되돌리는 중");
    case "failed": return t("엔진 시작 실패");
    case "paused": return t("굽는 동안 쉬는 중");
    case "retry_wait": return t("엔진 재시도 대기 중");
    default: return p.stage;
  }
}

const requirementLabels: Record<string, string> = {
  physical_ram: "RAM이 32GB보다 적어 기존 방식인 Ollama를 씁니다.",
  gpu_memory: "지원되는 NVIDIA 그래픽카드가 필요합니다.",
  gpu_generation: "현재 NVIDIA 카드 세대는 이 엔진에서 지원하지 않습니다.",
  driver_unknown: "NVIDIA 드라이버 버전을 확인하지 못했습니다.",
  driver_old: "NVIDIA 드라이버를 업데이트한 뒤 다시 확인하세요.",
  ram: "큰 앱을 닫아 메모리를 확보한 뒤 다시 시도하세요.",
  commit: "Windows 커밋 여유가 부족합니다. 다른 앱을 닫거나 페이지 파일 설정을 확인하세요.",
  disk_space: "받기에 필요한 디스크 공간이 부족합니다.",
  runtime_integrity: "엔진 실행 파일 검증에 실패했습니다.",
  model_integrity: "엔진 모델 파일 검증에 실패했습니다.",
  files_missing: "엔진을 쓰려면 먼저 파일을 받아 주세요.",
  ollama_model_location_unavailable: "기존 Ollama의 모델 위치를 읽을 수 없어 엔진을 바꾸지 않았습니다. Ollama로 계속 쓰거나, Ollama를 시작한 계정에서 다시 시도하세요.",
};

// 12-10: 「커밋 여유 부족」일 때 가상 메모리 상태에 맞춘 다음 한 걸음(지인 PC · 램 64GB · RTX 5080).
const pagefileHints: Record<"off" | "fixed" | "auto", string> = {
  off: "이 PC는 가상 메모리(페이지 파일)가 꺼져 있습니다. 자동 관리로 켜면 엔진을 쓸 수 있습니다.",
  fixed: "이 PC는 가상 메모리 크기가 작게 고정되어 있습니다. 자동 관리로 바꾸면 엔진을 쓸 수 있습니다.",
  auto: "가상 메모리는 자동 관리입니다. 디스크 여유가 모자라거나 다른 앱이 메모리를 많이 잡고 있습니다. 큰 앱을 닫고 다시 눌러 보세요.",
};

function tuningReason(tuning: EngineTuning) {
  switch (tuning.reason) {
    case "interrupted": return t("측정을 멈췄습니다. 기본 설정을 씁니다.");
    case "only_safe_profile": return t("메모리 여유 안에서 실측에 성공한 설정을 골랐습니다.");
    case "noisy_or_failed": return t("자원 변동 또는 측정 실패로 현재 설정을 유지합니다.");
    case "within_noise": return t("측정 편차보다 큰 개선이 없었습니다.");
    case "faster": return t("같은 PC에서 반복 측정한 결과 더 빠른 설정을 골랐습니다.");
    case "saved_profile_unavailable": return t("현재 여유 메모리로는 저장한 설정을 쓸 수 없습니다.");
    default: return "";
  }
}

function StatusCard({ data, off, toggleEyes, busy }: { data: EngineStatus; off: () => void; toggleEyes: () => void; busy: boolean }) {
  const { total_mib: total, used_mib: used, threshold_mib: limit } = data;
  const missing = t("아직 기록 없음");
  return <div className="engine-card">
    <div className="engine-line"><div><strong>{t("llama.cpp 켜짐")}</strong>{" "}
      <span className="engine-pill">{data.running ? t("돌아가는 중") : data.state === "failed" ? t("엔진 시작 실패")
        : data.state === "paused" ? t("굽는 동안 쉬는 중") : t("시작하는 중")}</span>
      <small>{[data.card, data.profile, data.slots !== null && t("슬롯 {0}개", data.slots),
        data.window !== null && t("슬롯마다 {0}토큰", count(data.window))].filter(Boolean).join(" · ")}</small></div>
      <button type="button" className="model-row-btn" onClick={off} disabled={busy}>{t("끄기")}</button></div>
    {data.running && data.eyes?.can_switch && <div className="engine-line">
      <strong>{t("그림 읽기")}</strong>
      <button type="button" className="model-row-btn" role="switch" aria-label={t("그림 읽기")}
        aria-checked={data.eyes.reads_pictures} onClick={toggleEyes} disabled={busy}>
        {data.eyes.reads_pictures ? t("켜짐") : t("꺼짐")}
      </button>
    </div>}
    <div className="engine-memory"><div>{t("그래픽카드 메모리")} <b>{used !== null && total !== null ? mib(used) + " / " + mib(total) : t("측정값 없음")}</b></div>
      {total !== null && total > 0 && used !== null && limit !== null && <>
        <div className="engine-track" role="meter" aria-label={t("그래픽카드 메모리")}
          aria-valuemin={0} aria-valuemax={total} aria-valuenow={used} aria-valuetext={mib(used)}>
          <i style={{width: Math.min(100, 100*used/total)+"%"}}/><span style={{left: 100*limit/total+"%"}}/>
        </div><small className="engine-limit">{t("넘침 문턱 {0}", mib(limit))}</small>
        <small className="engine-legend">{t("사용 중 {0} · 남은 메모리 {1}", mib(used), mib(Math.max(0,total-used)))}</small></>}
    </div>
    <div className="engine-receipts">
      <div><b>{data.first_chunk_s === null ? missing : t("{0}초", data.first_chunk_s.toFixed(2))}</b><small>{t("첫 조각까지 · 최근 10줄 중앙값")}</small></div>
      <div><b>{data.cache_ratio === null ? missing : Math.round(data.cache_ratio*100)+"%"}</b><small>{t("프롬프트 토큰 재사용률")}</small></div>
      <div><b>{t("{0}벌", data.saved)}</b><small>{t("디스크에 저장한 상태 · {0}", mib(Math.round(data.saved_bytes/1048576)))}</small></div>
    </div></div>;
}

export function EngineSection({ api, children, onChanged, onStatus, wizard = false }: {
  api: SetupApi; children: (enabled: boolean, modelRow?: ReactNode) => ReactNode; onChanged?: () => void;
  onStatus?: (value: EngineStatus | null) => void;
  wizard?: boolean;
}) {
  const [data, setData] = useState<EngineStatus | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [confirmRemoval, setConfirmRemoval] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [receiveAndStart, setReceiveAndStart] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error,setError] = useState("");
  const [progress, setProgress] = useState<EngineProgress | null>(null);
  const [downloadPending, setDownloadPending] = useState(false);
  const [downloadError, setDownloadError] = useState(false);
  const [skipping, setSkipping] = useState(false);
  const wizardTarget = useRef<string | null>(null);
  const present = useRef(true);
  const accept = useRef<HTMLButtonElement>(null);
  const cancelRemovalButton = useRef<HTMLButtonElement>(null);
  const removalTrigger = useRef<HTMLButtonElement>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const revision = useRef(0);
  const assets = data?.assets;
  const downloading = receiving(assets?.status);
  const deleteBytes = assets?.delete_bytes ?? 0;
  const cannotRemove = busy || removing || downloading || downloadPending || data?.enabled || data?.running;
  useEffect(() => { onStatus?.(data); }, [data, onStatus]);
  useEffect(() => {
    present.current = true;
    return () => {
      present.current = false;
      if (wizardTarget.current) void api.engineSkipWizard?.(wizardTarget.current).catch(() => {});
    };
  }, [api]);
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      const before = revision.current;
      let delay = 30000;
      try {
        const next = await api.engineStatus?.();
        if (live && next && before === revision.current) {
          setData(previous => next.assets === undefined && previous?.assets
            ? {...next, assets:previous.assets} : next);
          delay = receiving(next.assets?.status) || downloading || next.tuning?.state === "measuring" ? 1000 : next.enabled ? 3000 : 30000;
          setError("");
        }
      } catch {
        if (live && before === revision.current) setError(t("엔진 상태를 읽지 못했습니다."));
      } finally {
        if (live) timer = setTimeout(load, delay);
      }
    }
    void load();
    return () => { live = false; clearTimeout(timer); revision.current++; };
  }, [api, data?.enabled, downloading]);
  useEffect(() => { if (confirm) accept.current?.focus(); }, [confirm]);
  useEffect(() => { if (confirmRemoval) cancelRemovalButton.current?.focus(); }, [confirmRemoval]);
  // 바꾸는 중(단추를 누른 뒤 · 엔진이 시작하는 중)에만 단계를 읽는다. 진행 API 는 전환 잠금을 기다리지 않는다.
  const switching = busy || data?.state === "starting";
  useEffect(() => {
    if (!switching || !api.engineProgress) { setProgress(null); return; }
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try { const next = await api.engineProgress!(); if (live) setProgress(next); } catch { /* 다음에 다시 읽는다 */ }
      finally { if (live) timer = setTimeout(poll, 700); }
    }
    void poll();
    return () => { live = false; clearTimeout(timer); };
  }, [api, switching]);
  const stepText = switching ? progressText(progress) : "";
  function ask(button: HTMLButtonElement, afterReceive = false) {
    trigger.current = button; setReceiveAndStart(afterReceive); setConfirm(true);
  }
  function cancel() { setConfirm(false); trigger.current?.focus(); }
  function cancelRemoval() {
    setConfirmRemoval(false);
    removalTrigger.current?.focus();
  }
  async function removeFiles() {
    if (cannotRemove || !api.engineDeleteAssets) return;
    ++revision.current;
    setRemoving(true); setError("");
    try {
      setData(await api.engineDeleteAssets());
      setConfirmRemoval(false);
      setDownloadError(false);
      onChanged?.();
    } catch (e) {
      setError(String(e).includes("engine_busy")
        ? t("실행 중이거나 다운로드 중인 엔진 파일은 삭제할 수 없습니다.")
        : t("엔진 파일을 삭제하지 못했습니다."));
    } finally {
      ++revision.current;
      setRemoving(false);
    }
  }
  async function download(action: "start" | "cancel") {
    if (!api.engineAssets || downloadPending || removing || confirmRemoval) return;
    ++revision.current;
    setDownloadPending(true);
    setDownloadError(false);
    try {
      const next = await api.engineAssets(action);
      setData(previous => previous && {...previous, assets:next});
    } catch {
      setDownloadError(true);
    } finally {
      setDownloadPending(false);
    }
  }
  async function startWizardPull() {
    if (!data?.model.key || !data.planned_window || busy) return;
    setBusy(true); setError("");
    try {
      const key = data.model.key;
      wizardTarget.current = key;
      const result = await api.pull(key, data.planned_window, undefined, undefined, true);
      if (!present.current) { void api.engineSkipWizard?.(key).catch(() => {}); return; }
      if (!result.ok) {
        setError(t(requirementLabels[result.error ?? ""] ?? "엔진 파일을 받지 못했습니다."));
        return;
      }
      const updated = await api.engineStatus?.();
      if (updated) setData(updated);
      setConfirm(false);
    } catch {
      setError(t("엔진 파일을 받지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }
  async function skipWizard() {
    if (!data?.model.key || !api.engineSkipWizard || skipping) return;
    setSkipping(true);
    try {
      const result = await api.engineSkipWizard(data.model.key);
      if (result.ok) {
        wizardTarget.current = null;
        setData(previous => previous && {...previous, tuning:result});
      }
    } catch {
      setError(t("측정을 건너뛰지 못했습니다."));
    } finally {
      setSkipping(false);
    }
  }

  async function toggleEyes() {
    if (busy || !data?.eyes?.can_switch) return;
    const operation = ++revision.current;
    setBusy(true); setError("");
    try {
      const reply = await api.applyTag(data.eyes.source_tag, data.window ?? undefined, !data.eyes.reads_pictures);
      if (!reply.ok) throw new Error();
      const next = await api.engineStatus?.();
      if (next && revision.current === operation) setData(next);
    } catch { if (revision.current === operation) setError(t("그림 읽기 설정을 바꾸지 못했습니다.")); }
    finally { if (revision.current === operation) { revision.current++; setBusy(false); } }
  }
  async function change(enabled: boolean) {
    if (!api.setEngine || busy || removing || confirmRemoval) return;
    const operation = ++revision.current;
    setBusy(true); setError("");
    try {
      const key = wizard && enabled ? data?.model.key : undefined;
      if (key) wizardTarget.current = key;
      const next = wizard && enabled ? await api.setEngine(true, true) : await api.setEngine(enabled);
      if (!present.current && key) { void api.engineSkipWizard?.(key).catch(() => {}); return; }
      if (revision.current === operation) { setData(next); setConfirm(false); onChanged?.(); }
    } catch (e) {
      if (revision.current === operation) setError(String(e).includes('"busy"')
        ? t("작업이 끝난 뒤 엔진을 바꿔 주세요.") : t("엔진을 바꾸지 못했습니다. 설치 파일과 엔진 상태를 확인하세요."));
    } finally {
      if (revision.current === operation) { revision.current++; setBusy(false); }
    }
  }
  if (!data || !data.supported) return <>{error && <p role="alert" className="settings-error">{error}</p>}{children(false)}</>;
  const model = data.model;
  const requirements = data.requirements;
  const physicalBlocked = requirements?.blockers.includes("physical_ram") ?? false;
  const blocked = (requirements?.blockers.length ?? 0) > 0;
  const blockedStart = requirements?.blockers.some(reason => reason !== "disk_space") ?? false;
  const integrityError = data.fallback_error === "runtime_integrity" || data.fallback_error === "model_integrity";
  const cannotStart = busy || removing || confirmRemoval || downloading || blockedStart || !data.installed || !data.executable || integrityError || data.planned_window === null;
  const needsFiles = !data.installed || !data.executable || integrityError || downloading;
  const tuning = data.tuning;
  const measuring = wizard && (tuning?.state === "waiting" || tuning?.state === "measuring");
  const measuredCard = (data.total_mib ?? 0) >= 24000 && /\bRTX 3090$/i.test(data.card ?? "")
    || (data.total_mib ?? 0) >= 11700 && /\bRTX 3060$/i.test(data.card ?? "");
  const percent = assets?.total ? Math.min(100, Math.floor(100 * assets.completed / assets.total)) : 0;
  return <><section className="engine-settings">
    <h3>{t("엔진")}</h3>
    <div className="engine-card engine-line"><div><strong>{t("글 엔진")}</strong>
      <small>{t(physicalBlocked ? requirementLabels.physical_ram : "llama.cpp는 읽은 앞부분을 슬롯에 보관해 다음 요청에 다시 씁니다.")}</small>
      {physicalBlocked && requirements?.physical_ram_gib != null && <small>
        {t("설치된 RAM · 이 PC {0}GiB · 32GB급 필요", count(requirements.physical_ram_gib))}
      </small>}</div>
      <div role="group" className="engine-segment" aria-label={t("글 엔진")}>
        <button type="button" aria-pressed={!data.enabled} disabled={busy || removing || confirmRemoval}
          onClick={()=>data.enabled || data.fallback_error ? void change(false) : cancel()}>Ollama</button>
        <button type="button" aria-pressed={data.enabled} disabled={cannotStart || data.enabled} hidden={blockedStart && !data.enabled}
          onClick={e=>ask(e.currentTarget)}>llama.cpp</button>
      </div></div>
    {confirm && <div className="engine-confirm" role="alertdialog" aria-labelledby="engine-confirm-title"
      onKeyDown={e=>{if(e.key==="Escape" && !busy) cancel();}}>
      <strong id="engine-confirm-title">{t("llama.cpp를 켜면 Ollama를 내립니다")}</strong>
      <ul>{data.paused_features.map(f=><li key={f}>{t(f)}</li>)}</ul>
      {wizard && <p>{t("후보를 하나씩 재고 가장 빠른 설정으로 시작합니다. 측정을 건너뛸 수 있습니다.")}</p>}
      <button ref={accept} type="button" disabled={receiveAndStart ? busy || blocked : cannotStart} className="model-row-btn"
        onClick={()=> receiveAndStart ? void startWizardPull() : void change(true)}>
        {receiveAndStart ? t("받고 llama.cpp 켜기") : t("llama.cpp 켜기")}</button>{" "}
      <button type="button" disabled={busy} className="model-row-btn" onClick={cancel}>{t("그대로 두기")}</button>
    </div>}
    {!wizard && deleteBytes > 0 && api.engineDeleteAssets && <div className="engine-card engine-line">
      <small>{t("삭제할 엔진 파일 {0}GB", gb(deleteBytes))}</small>
      <button ref={removalTrigger} type="button" className="model-row-btn" disabled={cannotRemove || confirm}
        onClick={()=>setConfirmRemoval(true)}>{t("엔진 파일 삭제")}</button>
    </div>}
    {confirmRemoval && <div className="engine-confirm" role="alertdialog" aria-labelledby="engine-remove-title"
      onKeyDown={e=>{if(e.key==="Escape" && !removing) cancelRemoval();}}>
      <strong id="engine-remove-title">{t("엔진 파일 {0}GB를 삭제할까요?", gb(deleteBytes))}</strong>
      <p>{t("삭제하면 Ollama를 사용합니다. llama.cpp를 다시 쓰려면 엔진과 모델을 다시 받으세요.")}</p>
      <button ref={cancelRemovalButton} type="button" className="model-row-btn" disabled={removing}
        onClick={cancelRemoval}>{t("그대로 두기")}</button>{" "}
      <button type="button" className="model-row-btn" disabled={cannotRemove || deleteBytes === 0}
        onClick={()=>void removeFiles()}>{t("파일 삭제")}</button>
    </div>}
    {stepText && <p role="status" className="engine-progress">{stepText}</p>}
    {error && <p role="alert" className="settings-error">{error}</p>}
    {data.enabled && <StatusCard data={data} off={()=>void change(false)} toggleEyes={()=>void toggleEyes()} busy={busy}/>}
    {data.ollama_recovery_pending && <p role="status">{t("Ollama를 복구하는 중입니다. 복구가 끝나면 모델 응답을 확인하세요.")}</p>}
    {data.fallback_error && !physicalBlocked && <p role="status">{t("llama.cpp를 사용할 수 없습니다. Ollama에서 모델 응답을 확인하세요.")}
      {requirementLabels[data.fallback_error] ? " " + t(requirementLabels[data.fallback_error]) : ""}</p>}
    {measuring && tuning && <div className="engine-card">
      <p role="status">{tuning.state === "waiting" ? t("PC 성능 측정을 준비하고 있습니다.")
        : t("PC 성능 측정 중 · 표본 {0}/{1}", tuning.completed ?? 0, tuning.total ?? 0)}</p>
      {tuning.profile && <small>{tuning.profile}</small>}
      <button type="button" className="model-row-btn" disabled={skipping} onClick={()=>void skipWizard()}>
        {t("측정 건너뛰고 기본 설정 쓰기")}
      </button>
    </div>}
    {data.running && tuning && tuning.state !== "disabled" && <div className="engine-card">
      <p role="status">{tuningReason(tuning)}</p>
      {tuning.selected && <small>{t("고른 설정 {0}", tuning.selected)}</small>}
    </div>}
    </section>{children(data.enabled, physicalBlocked ? undefined : <li className="engine-settings engine-card engine-model"><div className="engine-line"><div><strong>{model.name}</strong>
      <small>{model.vendor} · {model.license}</small></div><span className="engine-pill">{t("llama.cpp 전용")}</span>
      {!measuredCard && <span className="engine-warn">{t("이 PC 모양은 시험")}</span>}
      {model.primary && <span className="engine-pill">{t("주력")}</span>}
      {/* 12-05: 고정 「과제 비교 전」 대신 카드 API 의 status — 손자리 과제로 잰 모델만 「검증됨」. */}
      {model.status === "verified" ? <span className="engine-pill">{t("검증됨")}</span>
        : <span className="engine-warn">{t("과제 비교 전")}</span>}</div>
      <div className="engine-facts">{model.measurements.map(([n,label])=><div key={label}><b>{n}</b><small>{t(label)}</small></div>)}</div>
      <p className="engine-warn">{t(model.caution)}</p>
      {assets?.total ? <small>{t("받기 합계 {0}GB", gb(assets.total))}
        {needsFiles && assets.required_free > 0 && <> · {t("디스크 여유 {0}GB 필요", gb(assets.required_free))}</>}</small> : null}
      {!!data.planned_window && <small>{t("슬롯마다 {0}토큰", count(data.planned_window))}
        {(!requirements || data.enabled) && !!data.min_free_ram_gib && <> · {t("여유 RAM {0}GiB 필요", data.min_free_ram_gib)}</>}</small>}
      {data.planned_window === null && !requirements && <small>{t("지원되는 NVIDIA 그래픽카드가 필요합니다.")}</small>}
      {requirements && !data.enabled && <>
        <small>{t("그래픽카드 {0}MiB 필요 · 이 PC {1}", count(requirements.gpu_mib), data.total_mib == null ? t("확인 못 함") : t("{0}MiB", count(data.total_mib)))}
          {" · "}{requirements.gpu_generations.join(" / ")}</small>
        <small>{t("NVIDIA 드라이버 · 이 PC {0} · {1} 이상 필요", requirements.driver ?? t("확인 못 함"), requirements.min_driver)}</small>
        <small>{t("여유 RAM · 이 PC {0} · {1}GiB 필요", requirements.free_ram_gib == null ? t("확인 못 함") : t("{0}GiB", count(requirements.free_ram_gib)), count(requirements.min_ram_gib))}</small>
        <small>{t("커밋 여유 · 이 PC {0} · {1}GiB 필요", requirements.free_commit_gib == null ? t("확인 못 함") : t("{0}GiB", count(requirements.free_commit_gib)), count(requirements.min_commit_gib))}</small>
        {needsFiles && <small>{t("현재 디스크 여유 {0}GB", gb(requirements.disk_free))}</small>}
        {requirements.blockers.map(reason => <small key={reason} className="engine-warn">{t(requirementLabels[reason] ?? reason)}</small>)}
        {requirements.blockers.includes("commit") && <>
          {requirements.pagefile && <small>{t(pagefileHints[requirements.pagefile])}</small>}
          {api.enginePagefileSettings && <button type="button" className="model-row-btn" onClick={() => {
            void api.enginePagefileSettings?.().then(result => {
              if (!result.opened) setError(t("가상 메모리 설정을 열지 못했습니다. 아래 순서로 직접 열어 주세요."));
            }).catch(() => setError(t("가상 메모리 설정을 열지 못했습니다. 아래 순서로 직접 열어 주세요.")));
          }}>{t("가상 메모리 설정 열기")}</button>}
          <small>{t("성능 옵션 → 고급 → 가상 메모리 「변경」에서 「모든 드라이브에 대한 페이징 파일 크기 자동 관리」를 켜고 다시 시작하세요.")}</small>
        </>}
      </>}
      {/* 12-10: 「측정 출처」(개발 PC 경로 · 내부 문서 이름)는 손님 화면에 그리지 않는다 — 지인 PC 사진에서 드러남. */}
      {needsFiles && api.engineAssets && <details><summary>{t("다운로드 라이선스")}</summary>
        <small>
          <a href="https://github.com/ggml-org/llama.cpp/blob/59b716523/LICENSE" target="_blank" rel="noreferrer">llama.cpp MIT</a>
          {" · "}<a href={assets?.variant === "cuda13" ? "https://docs.nvidia.com/cuda/eula/index.html"
            : "https://docs.nvidia.com/cuda/archive/12.4.0/eula/index.html"} target="_blank" rel="noreferrer">CUDA EULA</a>
          {" · "}<a href="https://huggingface.co/Qwen/Qwen4-35B-A3B/blob/main/LICENSE" target="_blank" rel="noreferrer">Qwen4 Apache 2.0</a>
        </small>
      </details>}
      {assets && downloading && <span className="model-row-progress" role="progressbar"
        aria-label={t("모델 받기")} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <i style={{width: percent + "%"}}/><em className="num">{downloadLabel(assets, percent)}</em>
      </span>}
      {(downloadError || assets?.status === "failed") && <small role="alert">{assets?.error === "disk_space"
        ? t("받기에 필요한 디스크 공간이 부족합니다.")
        : assets?.error === "checksum_mismatch" ? t("받은 파일의 해시가 다릅니다. 다시 받아 주세요.")
        : assets?.error === "network_retries_exhausted" ? t("여러 번 연결했지만 받기를 마치지 못했습니다. 연결을 확인하면 이어 받을 수 있습니다.")
        : assets?.error === "engine_busy" ? t("실행 중인 엔진을 끈 뒤 다시 받아 주세요.")
        : t("엔진 파일을 받지 못했습니다.")}</small>}
      <div className="engine-actions">{!needsFiles && <small>{t("받아 둠")}</small>}
        {needsFiles && api.engineAssets ? <button type="button" className="model-row-btn" hidden={!downloading && blocked}
          disabled={busy || removing || confirmRemoval || downloadPending || assets?.status === "cancelling" || (!downloading && blocked)}
          onClick={event=> wizard && !downloading ? ask(event.currentTarget, true) : void download(downloading ? "cancel" : "start")}>
          {downloading ? t("취소") : (assets?.completed ?? 0) > 0 ? t("이어 받기") : t("받기")}
        </button> : <button type="button" className="model-row-btn" disabled={cannotStart || data.enabled}
          hidden={!data.enabled && (!data.installed || !data.executable || blockedStart)}
          onClick={e=>ask(e.currentTarget)}>{!data.installed ? t("받기는 다음 판") : !data.executable ? t("실행 파일 없음")
          : data.running ? t("사용 중") : data.enabled ? t("선택됨") : t("llama.cpp 켜고 쓰기")}</button>}
      </div></li>)}</>;
}

