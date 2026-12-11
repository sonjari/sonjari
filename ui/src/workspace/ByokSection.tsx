import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { t } from "../i18n";
import type { ByokChoice, ByokProvider, ByokStatus, OpenRouterLoginState, SetupApi } from "../setup/setupApi";
import "./externalSearch.css";
import "./byok.css";

const keyErrors: Record<string, string> = {
  auth: "API 키를 확인해 주세요.",
  credits: "API 잔액을 확인해 주세요.",
  rate_limited: "무료 사용 한도를 다 썼습니다. 잠시 뒤 다시 해 주세요.",
  key_required: "쓸 수 있는 API 키를 입력해 주세요.",
  consent_required: "전송 안내에 동의해 주세요.",
  free_consent_required: "무료 모델 안내에 동의해 주세요.",
  invalid_settings: "API 주소와 모델 이름을 확인해 주세요.",
};

export function byokNotice(reason: string) {
  if (reason === "free_not_enabled") return t("맡긴 AI 가 무료 모델을 골랐지만 설정에서 무료 모델이 켜져 있지 않아 이 PC 모델로 했습니다.");
  if (reason === "private_local") return t("원래 폴더의 코드를 바로 고치는 일이라 무료 모델 대신 이 PC 모델로 했습니다.");
  if (reason === "free_switched") return t("무료 한도가 차서 다음 무료 모델로 이어 갑니다.");
  if (reason === "bridge_not_enabled") return t("무료로 메우는 설정이 꺼져 있어 이 PC 모델로 했습니다.");
  if (reason === "free_all_limited") return t("무료 모델이 모두 한도에 걸려 이 PC 모델로 했습니다.");
  if (reason === "tools") return t("이 모델은 손자리 도구를 잘 못 부릅니다. 추천 모델로 바꾸시겠어요?");
  if (reason === "auth") return t("API 키 오류로 기존 모델로 돌아갔습니다.");
  if (reason === "credits") return t("API 잔액이 부족해 기존 모델로 돌아갔습니다.");
  if (reason === "rate_limited") return t("무료 사용 한도를 다 써서 기존 모델로 돌아갔습니다.");
  if (reason === "unavailable") return t("API에 연결할 수 없어 기존 모델로 돌아갔습니다.");
  // 12-07: 모르는 까닭에 「연결할 수 없다」를 띄우면 틀린 말이 된다(새 본체 + 옛 화면). 중립 문장으로.
  return t("이번 일은 이 PC 모델로 했습니다.");
}

/** 한도가 풀리는 때 — 「14시 05분」 (영어 화면은 14:05). */
function clockText(epochSec: number) {
  const at = new Date(epochSec * 1000);
  return t("{0}시 {1}분", at.getHours(), String(at.getMinutes()).padStart(2, "0"));
}

const REVOKE_URL = "openrouter.ai/settings/keys";

export function ByokSection({ api }: { api: SetupApi }) {
  const [status, setStatus] = useState<ByokStatus | null>(null);
  /** 저울 방울을 끄는 중이면 막대 위 자리(0~1), 아니면 null. */
  const [drag, setDrag] = useState<number | null>(null);
  const dragging = useRef(false);
  const [key, setKey] = useState("");
  const [model, setModel] = useState("");
  const [custom, setCustom] = useState(false);
  const [endpoint, setEndpoint] = useState("");
  const [customModel, setCustomModel] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ text: boolean; tools: boolean } | null>(null);
  const [error, setError] = useState("");
  const [login, setLogin] = useState<OpenRouterLoginState | null>(null);
  const [more, setMore] = useState(false);
  // 한 번에 시작하기 — 경고를 보여 주고 「동의하고 시작」 한 번으로 동의 + 켜짐. 무엇을 시작하려는지(kilo | openrouter) 들고 있다.
  const [pending, setPending] = useState<ByokProvider | null>(null);
  const [disconnected, setDisconnected] = useState(false);
  const poll = useRef<number | null>(null);
  // 오픈라우터 로그인이 「done」이 되면 사람이 돌아와 누르지 않아도 사슬에 넣고 켠다 — 「동의하고 시작」으로 시작한 로그인만.
  const autoEnable = useRef(false);
  const askedInfo = useRef(false);

  const refresh = () => api.byokStatus?.().then(setStatus).catch(() => {});

  useEffect(() => {
    let live = true;
    api.byokStatus?.().then((next) => {
      if (!live) return;
      setStatus(next);
      // 무료 사슬로 켜져 있으면 선택(selection)은 그 사슬의 첫 모델이다 — 유료 추천 칸에 미리 고르지 않는다.
      const paid = next.enabled && !(next.free_chain?.length) && next.selection && !next.selection.custom ? next.selection.model : "";
      setModel(paid || next.recommendations[0]?.id || "");
      if (next.selection?.custom) {
        setCustom(true);
        setMore(true);
        setEndpoint(next.selection.endpoint);
        setCustomModel(next.selection.model);
      } else if (paid) {
        setMore(true);
      }
    }).catch(() => {});
    return () => { live = false; if (poll.current) window.clearInterval(poll.current); };
  }, [api]);

  // 오픈라우터 키가 있으면 한도 · 무료 계정 여부를 한 번 묻는다(백엔드가 5분 캐시). 실패하면 다시 묻지 않는다.
  useEffect(() => {
    if (!status?.has_openrouter_key) { askedInfo.current = false; return; }
    if (status.openrouter_key_info || askedInfo.current || !api.openrouterKeyInfo) return;
    askedInfo.current = true;
    api.openrouterKeyInfo().then((next) => { if (next) setStatus(next); }).catch(() => {});
  }, [status, api]);

  if (!status || !api.byokSet || !api.byokTest) return null;
  const chain = status.free_chain ?? [];
  const freeOn = status.enabled && chain.length > 0;
  const targetModel = custom ? customModel.trim() : model;
  const sameEndpoint = status.selection?.custom === custom && (!custom || endpoint.trim() === status.selection.endpoint);
  const haveKey = Boolean(key.trim()) || (!custom && Boolean(status.has_openrouter_key)) || sameEndpoint;
  const ready = consent && Boolean(targetModel) && (!custom || Boolean(endpoint.trim())) && haveKey;
  const waiting = login?.state === "waiting" || login?.state === "exchanging";
  const freeName = (id: ByokProvider) => id === "kilo"
    ? t(status.free_models?.find((row) => row.provider === "kilo")?.name ?? "무료 자동 · Kilo")
    : t("오픈라우터");

  function pick(id: string) {
    if (custom) setKey("");
    setModel(id); setCustom(false); setConsent(false); setResult(null); setError("");
  }

  function startPoll(onDone: () => void) {
    if (poll.current) window.clearInterval(poll.current);
    poll.current = window.setInterval(async () => {
      const next = await api.openrouterLoginStatus?.().catch(() => null);
      if (!next) return;
      setLogin(next);
      if (next.state !== "waiting" && next.state !== "exchanging") {
        if (poll.current) window.clearInterval(poll.current);
        poll.current = null;
        if (next.state === "done") onDone();
        else autoEnable.current = false;
      }
    }, 1500);
  }

  async function startLogin() {
    if (!api.openrouterLogin || !api.openrouterLoginStatus) return;
    setError("");
    try {
      setLogin(await api.openrouterLogin());
    } catch {
      autoEnable.current = false;
      setError(t("오픈라우터 로그인을 시작하지 못했습니다."));
      return;
    }
    startPoll(() => void afterLogin());
  }

  // 사슬에 공급자를 덧붙여 켠다 — 지금 켜진 사슬이 있으면 그 뒤에(먼저 켠 것이 먼저). 동의는 이 단추의 경고를 읽고 누른 것이다.
  async function enableChain(add: ByokProvider, from: ByokStatus) {
    const current = from.enabled ? from.free_chain ?? [] : [];
    const next = current.includes(add) ? current : [...current, add];
    setBusy(true);
    setError("");
    try {
      const reply = await api.byokSet?.({ enabled: true, chain: next, consent: true, version: from.version, free_consent: true });
      if (reply) setStatus(reply);
      setPending(null);
      setLogin(null);
      setDisconnected(false);
    } catch (cause) {
      const code = String(cause).match(/"detail"\s*:\s*"([a-z_]+)"/)?.[1] ?? "";
      setError(t(keyErrors[code] ?? "API 모델에 연결하지 못했습니다."));
      setPending(null);
    } finally {
      setBusy(false);
    }
  }

  async function afterLogin() {
    const fresh = await api.byokStatus?.().catch(() => null);
    if (fresh) setStatus(fresh);
    if (!autoEnable.current || !fresh) return;
    autoEnable.current = false;
    await enableChain("openrouter", fresh);
  }

  function agree() {
    if (!status || busy || !pending) return;
    if (pending === "kilo" || status.has_openrouter_key) {
      void enableChain(pending, status);
      return;
    }
    autoEnable.current = true;
    void startLogin();
  }

  function giveUp() {
    autoEnable.current = false;
    if (poll.current) window.clearInterval(poll.current);
    poll.current = null;
    setPending(null);
    setLogin(null);
    setError("");
  }

  async function turnOff() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const reply = await api.byokSet?.({ enabled: false });
      if (reply) setStatus(reply);
      window.dispatchEvent(new Event("ontelic:model-changed"));
    } catch {
      setError(t("API 모델에 연결하지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }

  // 「로컬 모델을 데우는 동안만 무료로」 스위치 — 이미 저장된 무료 동의가 있을 때만 켠다(백엔드도 같은 검사). 동의를 대신 하지 않는다.
  async function setBridge(next: boolean) {
    await setSwitch({ warm_bridge: next });
  }

  // 무료 위에 얹는 따로 스위치(메우기 · 긴 페이지 구간 고르기 12-08). 보내는 것은 그 스위치 하나 — 동의 · 무료 켜기는 안 보낸다.
  async function setSwitch(body: { warm_bridge: boolean } | { section_helper: boolean }) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const reply = await api.byokSet?.(body);
      if (reply) setStatus(reply);
      window.dispatchEvent(new Event("ontelic:model-changed"));
    } catch (cause) {
      const code = String(cause).match(/"detail"\s*:\s*"([a-z_]+)"/)?.[1] ?? "";
      setError(t(keyErrors[code] ?? "API 모델에 연결하지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }

  async function disconnect() {
    if (busy || !api.openrouterDisconnect) return;
    setBusy(true);
    setError("");
    try {
      setStatus(await api.openrouterDisconnect());
      setDisconnected(true);
      setLogin(null);
    } catch {
      setError(t("API 모델에 연결하지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }

  async function submit(action: "test" | "enable" | "disable") {
    if (!status || busy || (action !== "disable" && !ready)) return;
    const choice: ByokChoice = { consent, version: status.version, model: targetModel, custom,
      ...(custom ? { endpoint: endpoint.trim() } : {}), ...(key.trim() ? { key: key.trim() } : {}) };
    setBusy(true);
    setError("");
    setResult(null);
    try {
      if (action === "test") {
        const reply = await api.byokTest?.(choice);
        if (reply) setResult(reply);
      } else {
        const next = await api.byokSet?.(action === "enable" ? { ...choice, enabled: true } : { enabled: false });
        if (next) {
          setStatus(next);
          // 머리의 모델 칩이 곧바로 실제로 일하는 모델을 적게 한다(12-07).
          window.dispatchEvent(new Event("ontelic:model-changed"));
          setKey("");
          setConsent(false);
          if (next.selection?.custom) setEndpoint(next.selection.endpoint);
        }
      }
    } catch (cause) {
      const code = String(cause).match(/"detail"\s*:\s*"([a-z_]+)"/)?.[1] ?? "";
      setError(t(keyErrors[code] ?? "API 모델에 연결하지 못했습니다."));
    } finally {
      setBusy(false);
    }
  }

  const loginText = waiting ? t("브라우저에서 구글로 로그인하고 「허용」을 눌러 주세요.")
    : login?.state === "done" ? t("로그인 키를 받아 안전하게 저장했습니다.")
    : login?.state === "failed" ? t("키를 받지 못했습니다. 다시 눌러 주세요.")
    : login?.state === "expired" ? t("10분이 지나 로그인이 끝났습니다. 다시 눌러 주세요.")
    : "";
  const loginFailed = login?.state === "failed" || login?.state === "expired";

  const info = status.openrouter_key_info;
  const orLimit = info?.is_free_tier === true ? t("오픈라우터 무료 하루 50번")
    : info?.is_free_tier === false ? t("오픈라우터 충전 계정 · 무료 하루 1,000번")
    : t("오픈라우터 무료 하루 50번(충전 계정 1,000번)");
  const now = Date.now() / 1000;
  const resting = chain.filter((id) => (status.free_cooldowns?.[id] ?? 0) > now);

  // 「데우는 동안 무료가 메우기」(12-07) — 무료 모델 쓰기에 이미 동의해 무료가 켜져 있을 때만 켤 수 있다. 꺼져 있으면 까닭과 함께 비활성.
  const bridgeOn = freeOn && status.warm_bridge === true;
  // 12-07 대표 「수평계처럼」: 세 칸 저울 — 내 PC만(무료 꺼짐) · 자동(데우는 동안만 무료 = warm_bridge) · 무료 우선(늘 무료).
  // 가운데 · 오른쪽은 무료 동의가 저장돼 켜진 뒤에만 — 저울이 동의를 대신 하지 않는다(보내는 것은 enabled:false 또는 { warm_bridge } 하나).
  const level = !freeOn ? 0 : bridgeOn ? 1 : 2;
  const stops = [
    { name: t("내 PC만"), sub: t("밖으로 안 나감"), say: t("모든 판을 이 PC 모델로 합니다. 아무것도 밖으로 나가지 않습니다.") },
    { name: t("자동"), sub: t("데우는 동안만 무료"), say: t("평소엔 이 PC 모델로 하고, 이 PC 모델이 아직 준비되지 않은 때 들어온 판만 무료 모델로 합니다. 준비되면 다음 판부터 이 PC 모델입니다.") },
    { name: t("무료 우선"), sub: t("공개 자료는 무료 먼저"), say: t("판을 먼저 무료 모델로 하고, 무료 한도가 다 차면 이 PC 모델로 넘어갑니다.") },
  ];
  function moveTo(next: number) {
    if (busy || next === level || (next > 0 && !freeOn)) return;
    if (next === 0) void turnOff();
    else void setBridge(next === 1);
  }
  // 12-09 나래 「막대기를 끌어당기니 안 된다」 — 끌기(놓으면 가까운 칸) · 막대 아무 곳 누르기도 칸 글자 누르기와 같게.
  const STOP_AT = [0.07, 0.5, 0.93];
  function nearest(fraction: number) {
    const reach = freeOn ? 2 : 0;
    let best = 0;
    STOP_AT.forEach((at, index) => { if (index <= reach && Math.abs(at - fraction) < Math.abs(STOP_AT[best] - fraction)) best = index; });
    return best;
  }
  function fractionOf(event: ReactPointerEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    return box.width > 0 ? Math.min(1, Math.max(0, (event.clientX - box.left) / box.width)) : STOP_AT[level];
  }
  const bridgeSwitch = status.warm_bridge !== undefined && <div className="byok-level" role="group" aria-label={t("어디서 일할까")}>
    <p className="byok-head">{t("어디서 일할까")}<small>{t("판마다 정합니다 · 한 판 도중에는 안 바뀝니다")}</small></p>
    <div className="byok-vial" data-level={level} data-dragging={drag !== null || undefined}
      onPointerDown={(event) => {
        if (busy) return;
        if (event.pointerId !== undefined) event.currentTarget.setPointerCapture?.(event.pointerId);
        dragging.current = true;
        setDrag(fractionOf(event));
      }}
      onPointerMove={(event) => { if (dragging.current) setDrag(fractionOf(event)); }}
      onPointerUp={(event) => {
        if (!dragging.current) return;
        dragging.current = false;
        setDrag(null);
        moveTo(nearest(fractionOf(event)));
      }}
      onPointerCancel={() => { dragging.current = false; setDrag(null); }}>
      <span className="byok-tick" style={{ left: "7%" }} /><span className="byok-tick mid" style={{ left: "50%" }} /><span className="byok-tick" style={{ left: "93%" }} />
      <span className="byok-bubble" role="slider" tabIndex={0}
        style={drag !== null ? { left: `${Math.round(Math.min(STOP_AT[freeOn ? 2 : 0], Math.max(STOP_AT[0], drag)) * 1000) / 10}%` } : undefined} aria-valuemin={0} aria-valuemax={2} aria-valuenow={level}
        aria-valuetext={stops[level].name} aria-label={t("어디서 일할까")}
        onKeyDown={(event) => {
          if (event.key === "ArrowLeft") moveTo(Math.max(0, level - 1));
          if (event.key === "ArrowRight") moveTo(Math.min(freeOn ? 2 : 0, level + 1));
        }} />
    </div>
    <div className="byok-stops">
      {stops.map((stop, index) => <button key={index} type="button" className="byok-stop" aria-pressed={index === level}
        disabled={busy || (index > 0 && !freeOn)} onClick={() => moveTo(index)}>
        <b>{stop.name}</b><small>{stop.sub}</small>
      </button>)}
    </div>
    <p className="byok-level-say">{stops[level].say}</p>
    <p className="settings-note">{freeOn
      ? t("원래 폴더의 코드를 바로 고치는 일은 저울과 상관없이 늘 이 PC 모델로 합니다. 무료 모델은 받은 글을 기록 · 학습에 쓸 수 있으니, 로그인된 사이트 · 개인 · 회사 자료 일은 「내 PC만」을 권합니다.")
      : t("무료 모델을 먼저 켜야 가운데 · 오른쪽 칸을 쓸 수 있습니다. 위에서 「무료로 바로 시작」을 눌러 주세요.")}</p>
  </div>;

  // 12-08 하이브리드: 긴 페이지는 무료 모델이 목차에서 필요한 구간 번호만 고르고, 읽기 · 숫자는 이 PC 모델이 한다(기본 꺼짐).
  // 저울 밑 한 줄 — 새 장식 없이 동의 체크와 같은 꼴. 저울이 「자동」일 때만 보인다(12-09 대표 확인 중 발견):
  // 「무료 우선」은 무료 모델이 페이지를 통째로 읽으니 고를 일이 없고, 「내 PC만」은 밖으로 안 나간다.
  const pickSwitch = bridgeOn && status.section_helper !== undefined && <label className="byok-consent byok-pick">
    <input type="checkbox" checked={status.section_helper === true} disabled={busy}
      onChange={(event) => void setSwitch({ section_helper: event.target.checked })} />
    <span><b>{t("긴 페이지는 무료 모델이 필요한 부분만 골라 주기")}</b>
      <small>{t("무료 모델에는 요청과 페이지 목차(구간마다 첫 줄)만 갑니다. 본문을 읽고 숫자를 뽑는 일은 이 PC 모델이 합니다. 코드 · 파일 · 개인 자료 일에는 쓰지 않습니다.")}</small></span>
  </label>;

  const startButton = (id: ByokProvider, primary: boolean, label: string, sub?: string) =>
    <button type="button" className={`byok-start-btn${primary ? "" : " quiet"}`} disabled={busy || pending !== null}
      onClick={() => { setPending(id); setError(""); setDisconnected(false); }}>
      <strong>{label}</strong>{sub && <small>{sub}</small>}
    </button>;

  return <section className="settings-block xs-section">
    <h3>{t("내 API 키로 빠르게")}</h3>
    {freeOn ? <div className="byok-on" role="status">
      <p className="byok-on-line">{bridgeOn
        ? t("내 PC 모델이 준비되는 동안만 무료 모델로 일하는 중 · {0}", chain.map(freeName).join(" → "))
        : t("무료 모델로 일하는 중 · {0}", chain.map(freeName).join(" → "))}</p>
      <ol className="byok-chain">
        {chain.map((id, index) => <li key={id}><small>{index === 0 ? t("먼저") : t("다음")}</small>{freeName(id)}</li>)}
      </ol>
      {chain.length > 1 && <p className="settings-note">{t("한도가 차면 다음 무료 모델로 넘어갑니다")}</p>}
      {resting.map((id) => <p key={id} className="byok-cool">{t("{0} 한도 · {1}에 풀림", freeName(id), clockText(status.free_cooldowns![id]!))}</p>)}
      {status.has_openrouter_key && <p className="settings-note">{orLimit}
        {info?.free_daily && ` · ${t("오늘 {0}번 남음", info.free_daily.remaining)}`}
        {typeof info?.limit_remaining === "number" && ` · ${t("키 한도 남음 ${0}", info.limit_remaining.toFixed(2))}`}</p>}
      <div className="settings-actions">
        <button type="button" className="setup-btn-quiet" disabled={busy} onClick={() => void turnOff()}>{t("끄기")}</button>
        {status.has_openrouter_key && api.openrouterDisconnect && <button type="button" className="setup-btn-quiet" disabled={busy}
          onClick={() => void disconnect()}>{t("오픈라우터 연결 끊기")}</button>}
      </div>
      {bridgeSwitch}
      {pickSwitch}
      {(!chain.includes("kilo") || !chain.includes("openrouter")) && <div className="byok-add">
        {!chain.includes("kilo") && startButton("kilo", false, t("무료 자동 · Kilo 추가"))}
        {!chain.includes("openrouter") && api.openrouterLogin && startButton("openrouter", false, t("구글 계정으로 오픈라우터 연결"))}
      </div>}
    </div> : <>
      <p className="settings-note">{status.enabled ? t("API 모델 켜짐") : t("API 모델 꺼짐")}</p>
      <div className="byok-start">
        {startButton("kilo", true, t("무료로 바로 시작"), t("키 없이 · 시간당 200번까지"))}
        {api.openrouterLogin && startButton("openrouter", true, t("구글 계정으로 오픈라우터 연결"), t("오픈라우터 무료 하루 50번(충전 계정 1,000번)"))}
      </div>
      {bridgeSwitch}
    </>}
    {disconnected && <p role="status" className="settings-note byok-revoke">
      {t("이 PC 에 저장된 오픈라우터 키를 지웠습니다. 오픈라우터 쪽 키는 그대로 있어, 완전히 없애려면 직접 폐기해 주세요:")} <code>{REVOKE_URL}</code>
    </p>}
    {pending && <div className="byok-confirm" role="group" aria-label={t("무료 모델 안내")}>
      <p className="byok-consent warn">{t("무료 모델은 작업 글과 읽은 페이지·파일 내용을 외부 공급자로 보내며, 공급자가 이를 기록하고 학습에 쓸 수 있습니다. 로그인된 사이트 · 개인 · 회사 자료 작업에는 쓰지 마세요.")}</p>
      {waiting || loginFailed ? <>
        <p role="status" className="settings-note">{loginText}</p>
        {/* 12-07 대표 실사용: 구글 로그인 뒤 오픈라우터가 「허용」 화면 대신 첫 화면으로 보내 돌아오지 못했다 — 이미 로그인된 채 다시 열면 바로 「허용」이 뜬다. */}
        {waiting && <p className="settings-note">{t("로그인한 뒤 「허용(Authorize)」 화면이 안 나오면 아래 단추로 한 번 더 여세요.")}</p>}
        <div className="settings-actions">
          {waiting && login?.state === "waiting" && <button type="button" className="setup-btn-go" onClick={() => void startLogin()}>{t("브라우저 다시 열기")}</button>}
          {loginFailed && <button type="button" className="setup-btn-go" onClick={() => void startLogin()}>{t("다시 시도")}</button>}
          <button type="button" className="setup-btn-quiet" onClick={giveUp}>{t("취소")}</button>
        </div>
      </> : <div className="settings-actions">
        <button type="button" className="setup-btn-go" disabled={busy} onClick={agree}>{t("동의하고 시작")}</button>
        <button type="button" className="setup-btn-quiet" disabled={busy} onClick={giveUp}>{t("취소")}</button>
      </div>}
    </div>}
    {error && <p role="alert" className="settings-error">{error}</p>}

    <button type="button" className="byok-adv" aria-expanded={more} onClick={() => setMore(!more)}>{t("다른 모델 · 직접 키")}</button>
    {more && <>
      <fieldset className="byok-body" disabled={busy}>
        <div className="byok-group">
          <p className="byok-head">{t("OpenRouter 추천 모델")}</p>
          <div className="byok-options">
            {status.recommendations.map((row) => <label key={row.id} className={`byok-option${!custom && model === row.id ? " on" : ""}`}>
              <input type="radio" name="byok-model" checked={!custom && model === row.id} onChange={() => pick(row.id)} />
              <span>{row.name}<small> {t("입력 ${0} · 캐시 읽기 ${1} · 출력 ${2} / 100만 토큰", row.input, row.cached, row.output)}</small></span>
            </label>)}
          </div>
          <p className="settings-note">{t("2026-12-07 참고 단가입니다. 실제 요금은 제공자에 따라 달라집니다.")}</p>
        </div>
        <button type="button" className="byok-adv" aria-expanded={custom} onClick={() => {
          setCustom(!custom); setKey(""); setConsent(false); setResult(null);
        }}>{t("고급")}</button>
        {custom && <div className="byok-fields">
          <p className="settings-note">{t("검증 안 됨 · 도구 부르기가 깨질 수 있음")}</p>
          <label className="byok-field"><span>{t("OpenAI 호환 API 주소")}</span>
            <input autoComplete="off" spellCheck={false} value={endpoint} onChange={(event) => {
              setEndpoint(event.target.value); setKey(""); setConsent(false); setResult(null);
            }} placeholder="https://example.com/v1" />
          </label>
          <label className="byok-field"><span>{t("API 모델 이름")}</span>
            <input autoComplete="off" spellCheck={false} value={customModel}
              onChange={(event) => { setCustomModel(event.target.value); setResult(null); }} />
          </label>
        </div>}
        {!custom && api.openrouterLogin && <div className="byok-login">
          <button type="button" className="setup-btn-quiet" disabled={busy || waiting}
            onClick={() => void startLogin()}>{t("오픈라우터 로그인으로 키 받기")}</button>
          <small className="settings-note">{status.has_openrouter_key ? t("저장된 오픈라우터 키가 있습니다.") : t("구글 계정으로도 로그인할 수 있습니다.")}</small>
        </div>}
        {!pending && loginText && <p role="status" className="settings-note">{loginText}</p>}
        <label className="byok-field"><span>{!custom ? t("또는 키 붙여 넣기") : t("내 API 키")}</span>
          <input type="password" autoComplete="off" spellCheck={false} value={key}
            onChange={(event) => { setKey(event.target.value); setResult(null); }}
            placeholder={t("붙여 넣기 — 저장 뒤엔 다시 안 보입니다")} />
        </label>
        <label className="byok-consent">
          <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
          <span>{t("API 모델을 켜면 작업 글과 읽은 페이지·파일 내용이 선택한 외부 API로 전송됩니다. 요금은 API 제공자가 청구합니다.")}</span>
        </label>
      </fieldset>
      <div className="settings-actions">
        <button type="button" className="setup-btn-quiet" disabled={!ready || busy} onClick={() => void submit("test")}>{t("API 시험")}</button>
        <button type="button" className="setup-btn-go" disabled={!ready || busy} onClick={() => void submit("enable")}>{t("API 모델 켜기")}</button>
        {status.enabled && !freeOn && <button type="button" className="setup-btn-quiet" disabled={busy} onClick={() => void submit("disable")}>{t("API 모델 끄기")}</button>}
      </div>
      {result && <p role="status" className="settings-note">{t(result.text ? "짧은 응답 성공" : "짧은 응답 실패")}
        {" · "}{t(result.tools ? "도구 부르기 성공" : "도구 부르기 실패")}</p>}
    </>}
  </section>;
}
