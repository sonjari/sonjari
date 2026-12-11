import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { t } from "../i18n";
import type { ByokProvider, ByokStatus, OpenRouterLoginState, Recommendation, SetupApi } from "./setupApi";
import "./startPaths.css";

/**
 * 첫 실행 「모델」 단계의 갈림길 — 시안 A (docs/design/onboarding_cloud_first_1209 · 12-09 대표 결정).
 *
 * 이 PC 가 로컬 모델을 못 올리거나(그래픽카드 없음 · 너무 작음) 작은 것만 올리면(카드 등급 8GB 이하) 그 사실을 먼저 한 문장으로
 * 말하고, 길 셋을 권하는 순서대로 세운다: ① 무료로 바로 시작(Kilo · 키 없음) ② 내 API 키 ③ 작은 모델을 이 PC 에.
 * 12GB 이상은 지금 흐름(엔진 · 모델 받기) 그대로이고, 받는 동안 무료로 먼저 쓰는 한 줄(`WarmFreeLine`)만 더한다.
 *
 * 지키는 것
 * - 판정은 이미 있는 값만 쓴다: `rec.mode` · `rec.tier_gb` · `rec.card`. 새 값을 지어내지 않는다.
 * - 무료 동의는 설정 › 모델(`ByokSection`)과 **같은 문장**을, 누른 길 바로 밑에 따로 보인다. 동의 단추를 누르기 전에는 아무것도 켜지 않는다.
 * - 켜는 호출은 설정과 같은 `byokSet` 하나다(사슬 + consent + free_consent). 화면이 따로 규칙을 만들지 않는다.
 */

export type CloudReason = "no_gpu" | "too_small" | "small_card" | "local_failed";

/** 카드 등급이 이만큼 이하면 「작은 모델만」 — 무료 먼저를 권한다. 큰 엔진은 12GB 등급부터 돈다(`engine_runtime.profiles_for`). */
export const SMALL_CARD_TIER_GB = 8;

/** 갈림길을 보일 PC 인가 — 아니면 `null`(지금 흐름 그대로). 맥은 카드 등급이 통합 메모리 몫이라 작은 카드 규칙을 걸지 않는다. */
export function cloudReason(rec: Recommendation | null | undefined, mac: boolean): CloudReason | null {
  if (!rec) return null;
  if (rec.mode === "no_gpu") return "no_gpu";
  if (rec.mode === "too_small") return "too_small";
  if (rec.mode === "local" && !mac) {
    const tier = rec.tier_gb ?? null;
    if (tier !== null && tier <= SMALL_CARD_TIER_GB) return "small_card";
  }
  return null;
}

/** 설정 › 모델(`ByokSection`)과 같은 문장 — 바꾸면 두 곳이 갈린다. `t("…")` 글자 그대로 둬야 영어 사전 검사가 잡는다. */
export function freeConsentText(): string {
  return t("무료 모델은 작업 글과 읽은 페이지·파일 내용을 외부 공급자로 보내며, 공급자가 이를 기록하고 학습에 쓸 수 있습니다. 로그인된 사이트 · 개인 · 회사 자료 작업에는 쓰지 마세요.");
}
function paidConsentText(): string {
  return t("API 모델을 켜면 작업 글과 읽은 페이지·파일 내용이 선택한 외부 API로 전송됩니다. 요금은 API 제공자가 청구합니다.");
}

const KEY_ERRORS: Record<string, string> = {
  auth: "API 키를 확인해 주세요.",
  credits: "API 잔액을 확인해 주세요.",
  rate_limited: "무료 사용 한도를 다 썼습니다. 잠시 뒤 다시 해 주세요.",
  key_required: "쓸 수 있는 API 키를 입력해 주세요.",
  consent_required: "전송 안내에 동의해 주세요.",
  free_consent_required: "무료 모델 안내에 동의해 주세요.",
  invalid_settings: "API 주소와 모델 이름을 확인해 주세요.",
};

function errorText(cause: unknown): string {
  const code = String(cause).match(/"detail"\s*:\s*"([a-z_]+)"/)?.[1] ?? "";
  return t(KEY_ERRORS[code] ?? "API 모델에 연결하지 못했습니다.");
}

export interface FreeStart {
  status: ByokStatus | null;
  /** 이 백엔드가 마법사에서 켤 수 있나(옛 백엔드면 갈림길의 ① ② 를 그리지 않는다). */
  available: boolean;
  busy: boolean;
  error: string;
  login: OpenRouterLoginState | null;
  /** 지금 밖의 모델로 일하나 — 무료 사슬이든 내 키든. 마법사 「다음」과 마지막 줄이 이것을 본다. */
  cloudOn: boolean;
  /** 화면에 적을 이름 — 「무료 자동 · Kilo」 · 「오픈라우터」 · 내 키의 모델 이름. 꺼져 있으면 "". */
  cloudName: string;
  warmOn: boolean;
  enableFree: (add: ByokProvider, warm?: boolean) => Promise<boolean>;
  loginOpenRouter: () => Promise<void>;
  cancelLogin: () => void;
  enableKey: (key: string, model: string) => Promise<boolean>;
}

/** 무료 · 내 키 상태 하나를 마법사가 나눠 쓴다(갈림길 · 받는 동안 줄 · 「다음」 단추 · 마지막 줄). */
export function useFreeStart(api: SetupApi | null): FreeStart {
  const [status, setStatus] = useState<ByokStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [login, setLogin] = useState<OpenRouterLoginState | null>(null);
  const poll = useRef<number | null>(null);
  const stopPoll = () => {
    if (poll.current) window.clearInterval(poll.current);
    poll.current = null;
  };

  useEffect(() => {
    let live = true;
    api?.byokStatus?.().then((next) => { if (live) setStatus(next); }).catch(() => {});
    return () => { live = false; stopPoll(); };
  }, [api]);

  const chain = status?.enabled ? status.free_chain ?? [] : [];
  const freeName = (id: ByokProvider) => id === "kilo"
    ? t(status?.free_models?.find((row) => row.provider === "kilo")?.name ?? "무료 자동 · Kilo")
    : t("오픈라우터");
  const cloudOn = Boolean(status?.enabled);
  const cloudName = !cloudOn ? "" : chain.length ? chain.map(freeName).join(" → ") : status?.selection?.model ?? "";

  // 사슬에 덧붙여 켠다 — 설정의 `enableChain` 과 같은 호출. 동의는 이 함수를 부른 단추 바로 위 문장을 읽고 누른 것이다.
  const enableFree = useCallback(async (add: ByokProvider, warm = false, from?: ByokStatus): Promise<boolean> => {
    const base = from ?? status;
    if (!api?.byokSet || !base) return false;
    const current = base.enabled ? base.free_chain ?? [] : [];
    const next = current.includes(add) ? current : [...current, add];
    setBusy(true);
    setError("");
    try {
      let reply = await api.byokSet({ enabled: true, chain: next, consent: true, version: base.version, free_consent: true });
      // 「받는 동안만」은 무료가 켜진 뒤에만 켤 수 있다(백엔드도 같은 검사). 옛 백엔드(필드 없음)면 건너뛴다.
      if (warm && reply.warm_bridge !== undefined) reply = await api.byokSet({ warm_bridge: true });
      setStatus(reply);
      window.dispatchEvent(new Event("ontelic:model-changed"));
      return true;
    } catch (cause) {
      setError(errorText(cause));
      return false;
    } finally {
      setBusy(false);
    }
  }, [api, status]);

  const loginOpenRouter = useCallback(async () => {
    if (!api?.openrouterLogin || !api.openrouterLoginStatus) return;
    setError("");
    try {
      setLogin(await api.openrouterLogin());
    } catch {
      setError(t("오픈라우터 로그인을 시작하지 못했습니다."));
      return;
    }
    stopPoll();
    poll.current = window.setInterval(async () => {
      const next = await api.openrouterLoginStatus?.().catch(() => null);
      if (!next) return;
      setLogin(next);
      if (next.state === "waiting" || next.state === "exchanging") return;
      stopPoll();
      if (next.state !== "done") return;
      const fresh = await api.byokStatus?.().catch(() => null);
      if (fresh) {
        setStatus(fresh);
        await enableFree("openrouter", false, fresh);
      }
    }, 1500);
  }, [api, enableFree]);

  const cancelLogin = useCallback(() => {
    stopPoll();
    setLogin(null);
    setError("");
  }, []);

  const enableKey = useCallback(async (key: string, model: string): Promise<boolean> => {
    if (!api?.byokSet || !status) return false;
    setBusy(true);
    setError("");
    try {
      const reply = await api.byokSet({ enabled: true, consent: true, version: status.version, model, custom: false, key });
      setStatus(reply);
      window.dispatchEvent(new Event("ontelic:model-changed"));
      return true;
    } catch (cause) {
      setError(errorText(cause));
      return false;
    } finally {
      setBusy(false);
    }
  }, [api, status]);

  return {
    status, available: Boolean(status && api?.byokSet), busy, error, login, cloudOn, cloudName,
    warmOn: cloudOn && status?.warm_bridge === true,
    enableFree: (add, warm) => enableFree(add, warm), loginOpenRouter, cancelLogin, enableKey,
  };
}

function headline(reason: CloudReason, rec: Recommendation | null): { title: string; lead: string } {
  const gb = rec?.card?.vram_total_gb;
  if (reason === "no_gpu") {
    return {
      title: t("그래픽카드 없이 바로 시작합니다"),
      lead: t("무료 모델이나 내 API 키로 시작할 수 있습니다. 이 PC에서 Ollama를 쓰려면 시스템 램으로 실행하며 느릴 수 있습니다."),
    };
  }
  if (reason === "local_failed") {
    return {
      title: t("무료 모델로 시작하기"),
      lead: t("Kilo 또는 오픈라우터를 고르세요. 동의한 뒤에만 외부 모델을 켭니다."),
    };
  }
  if (reason === "too_small") {
    return {
      title: t("이 PC 는 모델을 올리기 빠듯합니다"),
      lead: gb
        ? t("그래픽카드 메모리가 {0}GB 입니다. Sonjari가 권하는 가장 작은 모델도 여유 있게 안 들어갑니다. 무료로 먼저 시작하세요.", gb.toFixed(0))
        : t("Sonjari가 권하는 가장 작은 모델도 여유 있게 안 들어갑니다. 무료로 먼저 시작하세요."),
    };
  }
  return {
    title: t("이 PC는 그래픽카드 메모리가 적습니다"),
    lead: gb
      ? t("그래픽카드 메모리가 {0}GB 입니다. Sonjari의 큰 엔진은 12GB 이상에서 돕니다. 무료로 먼저 시작하고, 원하면 작은 모델도 이 PC 에 받아 두세요.", gb.toFixed(0))
      : t("Sonjari의 큰 엔진은 그래픽카드 12GB 이상에서 돕니다. 무료로 먼저 시작하고, 원하면 작은 모델도 이 PC 에 받아 두세요."),
  };
}

function smallSub(reason: CloudReason, rec: Recommendation | null): string {
  if (reason === "no_gpu") return t("그래픽카드 없이 시스템 램으로 시험합니다");
  if (reason === "too_small") return t("시스템 램을 함께 쓸 수 있습니다. 모델을 직접 고르세요.");
  const pick = rec?.picks?.[0];
  return pick
    ? t("{0} · {1}GB 받기 · 짧은 일 · 큰 조사는 버거움", pick.name, pick.download_gb.toFixed(1))
    : t("짧은 일 · 큰 조사는 버거움");
}

type PathId = "free" | "key" | "small";

/** 갈림길 — 왼쪽 칸. 길을 누르면 그 길만 펼친다. ③ 을 누르면 마법사가 지금의 모델 고르기(오른쪽 목록 · 받기 단추)를 연다. */
export function StartPaths({ reason, rec, free, localOpen, onSmall }: {
  reason: CloudReason;
  rec: Recommendation | null;
  free: FreeStart;
  /** ③ 을 눌러 지금의 모델 고르기가 열려 있나. */
  localOpen: boolean;
  onSmall: () => void;
}) {
  const [open, setOpen] = useState<PathId | null>(localOpen ? "small" : null);
  const [asking, setAsking] = useState<"kilo" | "openrouter" | null>(null);
  const [pasting, setPasting] = useState(false);
  const [key, setKey] = useState("");
  const [model, setModel] = useState("");
  const [paidConsent, setPaidConsent] = useState(false);
  const { title, lead } = headline(reason, rec);
  const status = free.status;
  const chain = status?.enabled ? status.free_chain ?? [] : [];
  const waiting = free.login?.state === "waiting" || free.login?.state === "exchanging";
  const loginFailed = free.login?.state === "failed" || free.login?.state === "expired";
  const models = status?.recommendations ?? [];
  const pickedModel = model || models[0]?.id || "";

  useEffect(() => { if (localOpen) setOpen("small"); }, [localOpen]);

  function choose(id: PathId) {
    setOpen(id);
    setAsking(id === "free" ? "kilo" : null);
    setPasting(false);
    if (id === "small") onSmall();
  }

  const consent = (provider: "kilo" | "openrouter") => (
    <div className="start-consent" role="group" aria-label={t("무료 모델 안내")}>
      <p>{freeConsentText()}</p>
      {provider === "openrouter" && (waiting || loginFailed) ? (
        <>
          <p role="status" className="start-note">{waiting ? t("브라우저에서 구글로 로그인하고 「허용」을 눌러 주세요.")
            : free.login?.state === "expired" ? t("10분이 지나 로그인이 끝났습니다. 다시 눌러 주세요.") : t("키를 받지 못했습니다. 다시 눌러 주세요.")}</p>
          <div className="start-row">
            <button type="button" className="setup-btn-go" onClick={() => void free.loginOpenRouter()}>
              {waiting ? t("브라우저 다시 열기") : t("다시 시도")}</button>
            <button type="button" className="setup-btn-quiet" onClick={() => { free.cancelLogin(); setAsking(null); }}>{t("취소")}</button>
          </div>
        </>
      ) : (
        <div className="start-row">
          <button type="button" className="setup-btn-go" disabled={free.busy}
            onClick={() => (provider === "kilo" ? void free.enableFree("kilo") : void free.loginOpenRouter())}>
            {t("동의하고 시작")}
          </button>
          <button type="button" className="setup-btn-quiet" disabled={free.busy}
            onClick={() => { setAsking(null); if (provider === "kilo") setOpen("key"); }}>
            {provider === "kilo" ? t("다른 길 보기") : t("취소")}
          </button>
        </div>
      )}
    </div>
  );

  const path = (id: PathId, order: number, name: string, sub: string, out: string, outLocal: boolean, body: ReactNode) => (
    <li className={`start-path${open === id ? " is-open" : ""}`}>
      <button type="button" className="start-path-head" aria-expanded={open === id} onClick={() => choose(id)}>
        <span className="start-ord" aria-hidden="true">{order}</span>
        <span className="start-name"><b>{name}{order === 1 && <em className="start-badge">{t("권함")}</em>}</b><small>{sub}</small></span>
        <span className={`start-out${outLocal ? " is-local" : ""}`}>{out}</span>
      </button>
      {open === id && <div className="start-body">{body}</div>}
    </li>
  );

  const onLine = free.cloudOn && (
    <p role="status" className="start-on">
      {chain.length ? t("무료 모델로 일하는 중 · {0}", free.cloudName) : t("API 모델로 일하는 중 · {0}", free.cloudName)}
      <small>{t("설정 › 모델의 「어디서 일할까」에서 언제든 바꿉니다.")}</small>
    </p>
  );

  return (
    <div className="setup-say start-paths">
      <h1>{title}</h1>
      <p className="setup-lead">{lead}</p>
      {onLine}
      <ol className="start-list">
        {free.available && path("free", 1, t("무료로 바로 시작"), t("키 없이 · Kilo · 지금 바로"), t("밖으로 감"), false, <>
          {chain.includes("kilo") ? <p className="start-note">{t("켜져 있습니다.")}</p> : asking === "kilo" ? consent("kilo") : (
            <button type="button" className="setup-btn-go" onClick={() => setAsking("kilo")}>{t("무료로 바로 시작")}</button>
          )}
          <p className="start-note">{t("키 · 가입 없이 됩니다. 한 인터넷 주소에서 한 시간에 200번까지라, 회사처럼 여럿이 한 주소를 쓰면 그 200번을 같이 씁니다.")}</p>
        </>)}
        {free.available && path("key", 2, t("내 API 키로"), t("OpenRouter 구글 로그인 · 또는 가진 키 붙여 넣기"), t("내 계정으로"), false, <>
          {asking === "openrouter" ? consent("openrouter") : !pasting && (
            <div className="start-row">
              {free.status && !chain.includes("openrouter") && (
                <button type="button" className="setup-btn-go" onClick={() => setAsking("openrouter")}>{t("구글 계정으로 오픈라우터 연결")}</button>
              )}
              <button type="button" className="setup-btn-quiet" onClick={() => setPasting(true)}>{t("키 붙여 넣기")}</button>
            </div>
          )}
          {pasting && (
            <div className="start-paste">
              <label className="start-field"><span>{t("모델")}</span>
                <select value={pickedModel} onChange={(event) => setModel(event.target.value)}>
                  {models.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
                </select>
              </label>
              <label className="start-field"><span>{t("내 API 키")}</span>
                <input type="password" autoComplete="off" spellCheck={false} value={key} onChange={(event) => setKey(event.target.value)}
                  placeholder={t("붙여 넣기 — 저장 뒤엔 다시 안 보입니다")} />
              </label>
              <label className="start-check">
                <input type="checkbox" checked={paidConsent} onChange={(event) => setPaidConsent(event.target.checked)} />
                <span>{paidConsentText()}</span>
              </label>
              <div className="start-row">
                <button type="button" className="setup-btn-go" disabled={!key.trim() || !pickedModel || !paidConsent || free.busy}
                  onClick={async () => { if (await free.enableKey(key.trim(), pickedModel)) { setKey(""); setPasting(false); } }}>
                  {t("API 모델 켜기")}</button>
                <button type="button" className="setup-btn-quiet" onClick={() => setPasting(false)}>{t("취소")}</button>
              </div>
            </div>
          )}
          <p className="start-note">{t("오픈라우터 무료 하루 50번(충전 계정 1,000번) · 유료 모델은 쓴 만큼 내 계정에서 나갑니다.")}</p>
        </>)}
        {reason !== "local_failed" && path("small", free.available ? 3 : 1,
          reason === "no_gpu" ? t("이 PC에서 Ollama 시험하기") : t("작은 모델을 이 PC 에"), smallSub(reason, rec), t("안 나감"), true,
          <p className="start-note">{t("오른쪽에서 모델을 고르고 아래 단추로 받습니다. 무료 길과 같이 켜 두면, 무료 한도가 찬 때와 원래 폴더의 코드를 바로 고치는 일은 이 PC 모델이 맡습니다.")}</p>)}
      </ol>
      {free.error && <p role="alert" className="settings-error">{free.error}</p>}
    </div>
  );
}

/** 오른쪽 칸 — 길마다 무엇이 밖으로 나가나. 약속을 부풀리지 않는다. */
export function StartPathsFacts({ localAvailable = true }: { localAvailable?: boolean }) {
  return (
    <dl className="setup-facts start-facts">
      <div><dt>{t("무료로 바로 시작")}</dt><dd>{t("작업 글 · 읽은 페이지 · 파일 내용이 Kilo 로 갑니다. 기록 · 학습될 수 있습니다")}</dd></div>
      <div><dt>{t("내 API 키로")}</dt><dd>{t("고른 공급자로 갑니다. 요금은 내 계정에서 나갑니다")}</dd></div>
      {localAvailable && <div><dt>{t("작은 모델")}</dt><dd>{t("아무것도 밖으로 안 나갑니다")}</dd></div>}
      <div><dt>{t("나중에")}</dt><dd>{t("설정 › 모델에서 언제든 바꿉니다")}</dd></div>
    </dl>
  );
}

/** 12GB 이상 PC — 엔진 · 모델을 받는 동안 무료로 먼저 쓰는 한 줄. 동의 뒤 저울 「자동」(받는 동안만 무료)으로 켠다. */
export function WarmFreeLine({ free }: { free: FreeStart }) {
  const [asking, setAsking] = useState(false);
  if (!free.available || !free.status) return null;
  if (free.cloudOn) {
    return (
      <p role="status" className="start-on start-warm">
        {free.warmOn
          ? t("내 PC 모델이 준비되는 동안만 무료 모델로 일하는 중 · {0}", free.cloudName)
          : t("무료 모델로 일하는 중 · {0}", free.cloudName)}
        <small>{t("설정 › 모델의 「어디서 일할까」에서 언제든 바꿉니다.")}</small>
      </p>
    );
  }
  return (
    <div className="start-warm">
      {!asking ? (
        <p className="start-note">
          {t("받는 데 시간이 걸립니다. 그동안 써 보려면")}{" "}
          <button type="button" className="imp-link" onClick={() => setAsking(true)}>{t("받는 동안 무료로 먼저 쓰기")}</button>
        </p>
      ) : (
        <div className="start-consent" role="group" aria-label={t("무료 모델 안내")}>
          <p>{freeConsentText()}</p>
          <div className="start-row">
            {/* 이 화면의 노란 단추는 아래 「받고 적용하기」 하나 — 받는 동안 줄은 보조 길이라 조용한 단추로 둔다. */}
            <button type="button" className="setup-btn-quiet" disabled={free.busy}
              onClick={async () => { if (await free.enableFree("kilo", true)) setAsking(false); }}>
              {t("동의하고 받는 동안만 무료로")}</button>
            <button type="button" className="setup-btn-quiet" disabled={free.busy} onClick={() => setAsking(false)}>{t("안 함")}</button>
          </div>
        </div>
      )}
      {free.error && <p role="alert" className="settings-error">{free.error}</p>}
    </div>
  );
}
