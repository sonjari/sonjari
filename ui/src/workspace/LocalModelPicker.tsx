import { appliedModelSpeed, appliedModelSpill } from "../setup/setupApi";
/**
 * 머리에 적힌 모델 이름 — **누르면 바꾸는 버튼** (2026-09-21 제품 요청).
 *
 * 예전 이 자리는 글씨였다. 모델을 바꾸려면 설정 › 모델까지 들어가야 했고, 거기 목록에는
 * 우리 카탈로그만 있었다. 사용자가 `ollama pull` 로 직접 받아 둔 모델은 아예 안 보여서
 * 「온텔릭에서는 못 쓰는구나」로 읽혔다 — 쓸 수 있다.
 *
 *   ✓ Qwen 3.6 35B-A3B    Alibaba    사슬 벤치 10/10 실측     23.0GB
 *     Qwen 3.5 9B         Alibaba    사슬 벤치 9/10 실측       6.1GB
 *     ─ 이 PC 에 직접 받아 두신 것 ─
 *     mistral-small3.2:24b           능력을 잰 적 없음         14.0GB
 *     translategemma:4b              도구를 부를 수 없어 …     (못 누름)
 *
 * ## 세 가지를 지킨다
 *
 * 1. **「검증됨」과 「능력을 쟀다」를 섞지 않는다.** 목록에 있다는 건 이 PC 메모리에
 *    들어간다는 뜻이지 일을 잘한다는 뜻이 아니다. 능력은 `grade` 가 따로 말한다.
 * 2. **못 고르는 것도 이유를 적어 보인다.** 그냥 빼면 사용자는 왜 안 보이는지 모른 채
 *    같은 벽에 계속 부딪친다.
 * 3. **역할마다 따로.** Code 탭에서 고른 것은 Code 탭 모델만 바꾼다.
 *
 * ## 왜 미리 읽어 두나
 *
 * 처음 부를 때 0.8초가 든다(PC 진단 + Ollama 묻기). 눌러 놓고 0.8초를 기다리면 「안
 * 눌렸나?」가 된다 — 화면이 뜰 때 한 번 미리 읽어 두고, 열면 바로 그린다.
 */
import { t } from "../i18n";
import { Check, ChevronDown, Cloud, Loader2 } from "lucide-react";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import type { CodeUpgrade, ModelPickerView, ModelRole, PickerModel, SetupApi } from "../setup/setupApi";
import { ContextCeilingPanel } from "./ContextCeilingPanel";
import { ModelPlaceBar, PlaceMark, placeKind, statusKind, useModelPlace } from "../setup/ModelPlace";
import type { ReadinessProblem } from "./readiness";
import { ReadinessStatus, readinessTitle } from "./ReadinessBanner";
import { isMac } from "../platform";
import { ctxShort, friendlyModelName } from "../setup/modelNames";
import type { ClaudeAgentStatus } from "../types";
import { CLAUDE_AGENT, CLAUDE_MODELS, claudeButtonLabel, isClaudeBrain, type Brain } from "../claudeAgent/brain";
import { useByokActive } from "./useByokActive";
import { ModelChipFace } from "./ModelChipFace";
import "./modelChipFace.css";

/**
 * 모델 칸의 두 번째 무리 — **Claude Agent · 내 API 키** (2026-10-26 · ADR 고침 3 「갈림은 모델 칸 하나」).
 * 이 대화의 두뇌만 바꾼다. 내 PC 모델 목록 · 바꾸기는 그대로다. 「Claude Code」 글자 · 공식 로고는 쓰지 않는다 — 주황 점만.
 */
export interface ClaudeChoice {
  brain: Brain;
  status: ClaudeAgentStatus | null;
  onPick: (brain: Brain) => void;
  /** 「키 넣기」 — 복사해 둔 키를 본체가 클립보드에서 읽는다. 실패면 사람이 읽을 까닭을 돌려준다. */
  onKeyIn: () => Promise<string>;
  /** 메뉴를 열 때 상태를 다시 읽는다. */
  onOpen?: () => void;
}

const CLAUDE_NOTE: Record<string, string> = {
  "claude-haiku-5-5": t("빠르고 쌈"),
  "claude-sonnet-5-5": t("권장 · 계획과 판단"),
  "claude-opus-5-5": t("어려운 판단"),
};

function keyLine(status: ClaudeAgentStatus | null): string {
  if (!status) return t("키 상태를 읽는 중입니다");
  if (!status.claude_found) return t("Claude Agent 를 돌릴 앤트로픽 프로그램이 이 PC 에 없습니다");
  switch (status.key_state) {
    case "ok": return t("API 키 연결됨 · 이 PC 에만 암호화해 둠");
    case "subscription_token": return t("구독 로그인 토큰은 쓸 수 없습니다 — Claude Console 의 API 키를 넣어 주세요");
    case "admin_key": return t("관리자 키는 쓸 수 없습니다 — 일반 API 키를 넣어 주세요");
    case "unreadable": return t("넣어 둔 키를 읽지 못했습니다 — 다시 넣어 주세요");
    default: return t("API 키가 없습니다 — Claude Console 에서 만든 키를 복사한 뒤 「키 넣기」");
  }
}

function sizeLabel(gb: number): string {
  return gb > 0 ? `${gb.toFixed(1)}GB` : "";
}

/** 지금 쓰는 것 → 검증된 것 → 아직 안 잰 것(받아 둔 것 먼저) → 못 고르는 것. */
function order(row: PickerModel): number {
  if (row.current) return 0;
  if (row.blocked) return 9;
  if (row.grade.measured) return row.installed ? 1 : 2;
  return row.installed ? 3 : 4;
}

export function LocalModelPicker({ api, role, label, context, contextLength, onChanged, claude, readiness, onOpenSettings }: {
  api: SetupApi | null;
  role: ModelRole;
  /** 칩에 적을 이름 — 이미 예쁘게 다듬은 것이 들어온다. */
  label: string;
  context: string;
  /** 지금 창 크기(토큰) — 칩이 아니라 창 안 머리에 「창 128K」로 적는다(11-04 대표). */
  contextLength?: number;
  onChanged?: () => void;
  /** 있으면 메뉴에 「Claude Agent」 무리가 생긴다(앱 안 · 대화마다). */
  claude?: ClaudeChoice;
  /** 부탁 전 준비 상태(`useReadiness`) — 칩의 자리 그림과 창 맨 위 한 줄이 말한다(11-08 · 노란 카드 대신). */
  readiness?: ReadinessProblem | null;
  /** 「설정 › 모델 열기」 — 클라우드 모델이 켜져 있을 때 팝업 맨 위 단추. 없으면 단추를 안 그린다. */
  onOpenSettings?: () => void;
}) {
  const claudeOn = Boolean(claude && isClaudeBrain(claude.brain));
  // 「내 API 키로 빠르게」(12-07): 켜져 있으면 일은 그 클라우드 모델로 돈다 — 칩이 내 PC 모델 이름을 적으면 거짓이다.
  const byok = useByokActive(api);
  const cloudOn = byok.on && !claudeOn;
  const [keyBusy, setKeyBusy] = useState(false);
  const [keyError, setKeyError] = useState("");
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<ModelPickerView | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [applyNotice, setApplyNotice] = useState("");
  // 30분 감시(백엔드)가 「잴 때와 카드 사정이 바뀌었다」고 하면 칩에 작은 점 — 깜빡이지 않는다(제품 결정).
  const [cardChanged, setCardChanged] = useState(false);
  const shell = useRef<HTMLDivElement>(null);
  // 모델 자리(Mac / Satellite) — 칩의 작은 표시와 창 안 자리 막대가 같은 답을 나눠 쓴다.
  const place = useModelPlace(api);
  const [pairing, setPairing] = useState(false);

  const load = useCallback(async () => {
    if (!api) return;
    try {
      setView(await api.modelPicker(role));
      // ★ 11-11 맥: 손자리를 다시 켜는 사이 한 번 끊긴 「Load failed」가 다음에 잘 읽혀도 칸에 그대로 남았다 — 성공하면 지운다.
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }, [api, role]);

  // 화면이 뜰 때 · 역할이 바뀔 때 미리 한 번. 누르는 순간의 0.8초를 없앤다.
  useEffect(() => { void load(); }, [load]);

  // 모델이나 모델 자리가 바뀌면(설정 › 모델 · 마법사 · 다른 창 · 백엔드 사건) 다시 읽는다 — 칩이 옛 판정에 굳지 않게.
  useEffect(() => {
    const reload = () => { void load(); void place.load(); };
    window.addEventListener("ontelic:model-changed", reload);
    return () => window.removeEventListener("ontelic:model-changed", reload);
  }, [load, place.load]);

  useEffect(() => {
    if (!api || role !== "chat") return;
    const check = () => {
      void api.contextStatus().then((status) => setCardChanged(status.watch?.state === "changed")).catch(() => undefined);
    };
    check();
    window.addEventListener("ontelic:context-watch", check);
    return () => window.removeEventListener("ontelic:context-watch", check);
  }, [api, role]);

  useEffect(() => {
    if (!open) return;
    void load();
    claude?.onOpen?.();
    const closeOutside = (event: PointerEvent) => {
      if (!shell.current?.contains(event.target as Node)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("pointerdown", closeOutside);
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      window.removeEventListener("pointerdown", closeOutside);
      window.removeEventListener("keydown", closeOnEscape);
    };
  }, [open, load]);

  const choose = async (row: PickerModel) => {
    // Claude Agent 대화에서 지금 쓰는 내 PC 모델을 누르면 — 모델은 그대로, 이 대화만 내 PC 모델로 돌아온다.
    if (row.current && claudeOn) {
      claude?.onPick("local");
      setOpen(false);
      return;
    }
    if (!api || row.blocked || row.current) return;
    setBusy(row.tag);
    setError("");
    setApplyNotice("");
    try {
      const done = await api.selectModel(row.tag, role, row.num_ctx ?? 0);
      if (!done.ok) throw new Error(reasonText(done.error, row));
      await load();
      onChanged?.();
      claude?.onPick("local");
      const notice = [appliedModelSpeed(done), appliedModelSpill(done)].filter(Boolean).join(" · ");
      setApplyNotice(notice);
      if (!notice) setOpen(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy("");
    }
  };

  // ★ 2026-11-04 대표(맥미니 스크린샷): 위쪽 칩이 「Qwen3.5 · 9B · 128K」 글자뿐이라 모델을 못 바꿨다 — 판정을 화면이 뜰 때 한 번만
  //   읽었다. 이제 모델 · 자리가 바뀌면 다시 읽고, Satellite 여도 칩은 단추다.
  // ★ 같은 날 대표 설계: 칩엔 이름만(「9B · 128K」 숫자는 창 안으로) · 앞에 자리 표시 ● / ●━● / ●┄○ · 「이 맥」 대신 Mac.
  // Claude Agent 가 일하는 대화는 로컬 모델 상태와 상관없다 — 그때는 그림을 바꾸지 않는다.
  // 클라우드로 도는 동안 내 PC 모델 준비 상태(「모델이 안 떠 있음」 등)는 이 일과 상관없다 — 칩에 걱정을 달지 않는다.
  const problem = claudeOn || cloudOn ? null : readiness ?? null;
  const kind = statusKind(placeKind(place.view), problem?.kind);
  const satellite = Boolean(view?.satellite) || kind !== "here";
  // 이 기기 목록 · 창 크기 재기 · 「그래픽카드에 다 올라갔을 때만」 안내는 Satellite(짝짓는 중 포함)에선 숨긴다 — 이 기기 이야기다.
  const thisDeviceHidden = satellite || pairing;
  const currentRow = view?.models.find((row) => row.current);
  const name = satellite && place.view?.chat_model
    ? friendlyModelName(place.view.chat_model)
    : currentRow?.name || label;
  const chipName = claudeOn && claude && isClaudeBrain(claude.brain) ? claudeButtonLabel(claude.brain) : name || t("모델 확인 중");
  const ctx = satellite ? ctxShort(place.view?.num_ctx ?? 0) : ctxShort(contextLength ?? 0);
  const facts = [ctx && t("창 {0}", ctx), !satellite && view && view.budget_gb > 0 ? t("{0}GB 가용", view.budget_gb.toFixed(1)) : ""].filter(Boolean);

  // 칩의 얼굴 — 일하는 곳(내 PC · 클라우드 · Claude Agent)이 바뀔 때만 연출이 돈다(ModelChipFace).
  const cloudName = cloudOn ? t(byok.name) : "";
  const cloudTag = cloudOn ? byok.tag : "";
  const faceKey = claudeOn ? "claude" : cloudOn ? "cloud" : "local";
  const faceMark = claudeOn ? <i className="brain-dot claude" aria-hidden />
    : cloudOn ? <Cloud size={13} className="chip-cloud-mark" aria-hidden />
    : <PlaceMark kind={kind} />;
  const faceText = cloudOn ? cloudName : chipName;
  const chipTitle = cloudOn
    ? (byok.kind === "free"
      ? t("작업은 이 클라우드 모델로 돕니다(설정 › 모델 › 내 API 키로 빠르게). 무료 모델은 공급자가 기록 · 학습할 수 있습니다.")
      : t("작업은 이 API 모델로 돕니다(설정 › 모델 › 내 API 키로 빠르게)."))
    : readinessTitle(problem) || context;

  if (!api) {
    return <span className="model-chip" title={context}>{chipName}</span>;
  }

  // 지금 쓰는 것 → 검증된 것 → 「아직 안 잰 모델」 → 「지금은 고를 수 없는 모델」.
  // ★ 11-04 대표: 줄마다 붙은 ⚠ 「능력을 잰 적 없음」을 소제목 하나로 묶는다. 잰 줄은 짧은 「검증됨」 표시.
  const rows = [...(view?.models ?? [])].sort((a, b) => order(a) - order(b));
  const firstUntested = rows.findIndex((row) => !row.current && !row.blocked && !row.grade.measured);
  const firstBlocked = rows.findIndex((row) => Boolean(row.blocked));

  return (
    <div className="pilot-model-picker local-model-picker" ref={shell}>
      <button
        type="button"
        className={`model-chip pilot-model-trigger ${open ? "open" : ""}${problem ? " has-attention" : ""}${cloudOn ? " is-cloud" : ""}`}
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-label={problem ? `${chipName} · ${problem.title}` : undefined}
        title={chipTitle}
      >
        <ModelChipFace faceKey={faceKey} mark={faceMark} text={faceText} tag={cloudTag} />
        {!claudeOn && !cloudOn && cardChanged && <i className="model-chip-dot" title={t("잰 뒤로 그래픽카드 사정이 바뀌었습니다 — 눌러서 다시 재 보세요")} />}
        <ChevronDown size={12} aria-hidden />
      </button>
      {open && (
        <div className="pilot-model-popover local-model-popover" role="listbox"
             aria-label={role === "code" ? t("코드 모델 선택") : t("대화 모델 선택")}>
          <div className="pilot-model-popover-head">
            <div>
              <strong>{claude ? t("이 대화의 두뇌") : role === "code" ? t("코드 작업 모델") : t("대화 모델")}</strong>
              <small>
                {claude
                  ? (satellite ? t("Satellite 모델은 앱 전체에 · Claude Agent 는 이 대화에만") : isMac ? t("Mac 모델은 앱 전체에 · Claude Agent 는 이 대화에만") : t("내 PC 모델은 앱 전체에 · Claude Agent 는 이 대화에만"))
                  : role === "code"
                    ? t("Code 탭에서만 씁니다 — 대화 모델은 그대로입니다")
                    : t("대화와 일반 작업에 씁니다")}
              </small>
            </div>
            {facts.length > 0 && <span>{facts.join(" · ")}</span>}
          </div>
          {problem && <ReadinessStatus problem={problem} />}
          <div className="local-model-body">
          {cloudOn && (
            <div className="chip-cloud-note" role="note">
              <div>
                <strong>{t("지금은 클라우드 모델로 일합니다")}</strong>
                <small>{t("아래 로컬 모델은 「내 API 키로 빠르게」를 끄면 다시 쓰입니다.")}</small>
              </div>
              {onOpenSettings && (
                <button type="button" onClick={() => { setOpen(false); onOpenSettings(); }}>{t("설정 › 모델 열기")}</button>
              )}
            </div>
          )}
          {/* 모델 자리 [Mac | Satellite] — Satellite 면 연결 띠와 집 PC 모델이 여기 나오고 아래 Mac 목록은 숨는다. */}
          <ModelPlaceBar api={api} place={place} onSatellite={setPairing} onChanged={() => { void load(); onChanged?.(); }} />
          {role === "code" && view?.suggestion && !satellite && (
            <CodeUpgradeOffer api={api} offer={view.suggestion} budget={view.budget_gb}
              pull={view.pulls[view.suggestion.tag]} onDone={async () => { await load(); onChanged?.(); }} onPoll={load} />
          )}
          {!view ? (
            <p className="local-model-loading"><Loader2 size={13} className="spin" /> {isMac ? t("Mac 모델을 읽는 중입니다") : t("이 PC 의 모델을 읽는 중입니다")}</p>
          ) : thisDeviceHidden ? null : (
            <div className="pilot-model-options local-model-options">
              {claude && (
                <p className="local-model-divider brain-group"><span>{isMac ? t("Mac 모델 · 무료") : t("내 PC 모델 · 무료")}</span><em>{isMac ? t("일은 전부 이 Mac") : t("일은 전부 이 PC")}</em></p>
              )}
              {/* ★ 2026-09-21: 여기를 `<div>` 로 감쌌더니 줄이 가로로 겹쳐 쏟아졌다.
                  `.pilot-model-options > button` 규칙이 **직계 자식**만 보는데 버튼이
                  손자가 돼 버려 `display:flex; width:100%` 가 통째로 안 걸린 것이다.
                  Fragment 는 DOM 을 안 만들어 버튼이 직계 자식으로 남는다. */}
              {rows.map((row, index) => (
                <Fragment key={row.tag}>
                  {index === firstUntested && firstUntested >= 0 && (
                    <p className="local-model-divider" title={t("능력을 잰 적 없는 모델 — 써 볼 수는 있습니다")}>{t("아직 안 잰 모델")}</p>
                  )}
                  {index === firstBlocked && firstBlocked >= 0 && (
                    <p className="local-model-divider">{t("지금은 고를 수 없는 모델")}</p>
                  )}
                  <button
                    type="button"
                    role="option"
                    aria-selected={row.current && !claudeOn && !cloudOn}
                    disabled={Boolean(row.blocked) || busy !== "" || (row.current && !claudeOn)}
                    className={`${row.current && !claudeOn && !cloudOn ? "selected" : ""} ${row.blocked ? "unavailable" : ""}`}
                    onClick={() => void choose(row)}
                    title={row.blocked || row.grade.detail || row.grade.label}
                  >
                    <span className="pilot-model-copy">
                      <strong>
                        {row.listed || row.name !== row.tag ? row.name : friendlyModelName(row.tag) || row.name}
                        {!row.listed && <em className="local-model-tag">{t("내 모델")}</em>}
                        {row.grade.measured && !row.blocked && (
                          <em className="local-model-verified" title={row.grade.label}><Check size={10} aria-hidden />{t("검증됨")}</em>
                        )}
                      </strong>
                      {row.blocked && <small>{row.blocked}</small>}
                      {!row.blocked && row.note && <small>{row.note}</small>}
                      {!row.blocked && row.spill_possible && <small>{t("CPU 램과 나눠 쓸 수 있습니다.")}</small>}
                    </span>
                    <span className="pilot-model-meta">
                      {busy === row.tag
                        ? <Loader2 size={14} className="spin" />
                        : <small>{row.installed ? sizeLabel(row.size_gb) : t("받기 {0}", sizeLabel(row.size_gb))}</small>}
                      {row.current && !claudeOn && !cloudOn && <Check size={15} aria-label={t("쓰는 중")} />}
                    </span>
                  </button>
                </Fragment>
              ))}
            </div>
          )}
          {claude && (
            <div className="pilot-model-options brain-claude-options">
              <p className="local-model-divider brain-group"><span>{CLAUDE_AGENT} · {t("내 API 키")}</span><em>{t("무거운 일은 손자리에게")}</em></p>
              {CLAUDE_MODELS.map((model) => {
                const on = claude.brain === model.id;
                return (
                  <button key={model.id} type="button" role="option" aria-selected={on}
                    className={`brain-claude-option${on ? " selected" : ""}`}
                    disabled={!claude.status?.ready}
                    onClick={() => { claude.onPick(model.id); setOpen(false); }}>
                    <span className="pilot-model-copy">
                      <strong><i className="brain-dot claude" aria-hidden />{model.label}</strong>
                      <small>{CLAUDE_NOTE[model.id] ?? ""}</small>
                    </span>
                    <span className="pilot-model-meta">{on && <Check size={15} aria-label={t("쓰는 중")} />}</span>
                  </button>
                );
              })}
              <div className={`brain-key-row${claude.status?.ready ? " ok" : ""}`}>
                <span>{keyError || keyLine(claude.status)}</span>
                {claude.status?.claude_found !== false && (
                  <button type="button" disabled={keyBusy} onClick={async () => {
                    setKeyBusy(true);
                    setKeyError(await claude.onKeyIn());
                    setKeyBusy(false);
                  }}>
                    {keyBusy ? <Loader2 size={12} className="spin" /> : claude.status?.ready ? t("키 바꾸기") : t("키 넣기")}
                  </button>
                )}
              </div>
            </div>
          )}
          {applyNotice && <p role="status">{applyNotice}</p>}
          {error && <p className="local-model-error">{error}</p>}
          {/* 머리의 「· 128K」를 누른 자리에서 그 숫자를 잰다(2026-09-23). Code 탭은 같은 모델이면 대화와 같은
              컨텍스트를 쓴다(`num_ctx_for`) — 두 곳에서 따로 재면 러너가 둘이 된다.
              ★ 09-29: 대표가 연 것은 Code 탭 고르개였고 거기엔 칸이 없었다. 이제 양쪽에 보이되 **한 값**이다 —
              같은 모델이면 코드 쪽에서 골라도 대화와 같이 바뀌고(패널이 그렇게 적는다), 다른 모델이면 그렇다고만 적는다. */}
          {view && view.current && !claudeOn && !thisDeviceHidden && (
            <ContextCeilingPanel api={api} model={view.current} onApplied={onChanged} role={role} />
          )}
          {!thisDeviceHidden && <p className="local-model-footnote">
            {t("바꾸면 실제로 한 번 돌려 보고, 그래픽카드에 다 올라갔을 때만 바꿉니다.")}
            {role === "code" && t(" 이어받기·폴더 쓰기 같은 센 권한은 능력을 잰 모델에만 열립니다.")}
          </p>}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * 코드 일 추천 (2026-10-01 밤 대표 전략) — 대화·브라우저는 작은 모델 그대로, **코드 역할만** 큰 모델로.
 * 우리가 잰 것이 아니라 규칙이면 그렇다고 적는다(`basis`). 받기·적용은 사람이 누를 때만.
 */
function CodeUpgradeOffer({ api, offer, budget, pull, onDone, onPoll }: {
  api: SetupApi;
  offer: CodeUpgrade;
  budget: number;
  pull?: { status: string; completed?: number; total?: number; error?: string };
  onDone: () => Promise<void>;
  onPoll: () => Promise<void>;
}) {
  const [asked, setAsked] = useState(false);
  const [error, setError] = useState("");
  const pulling = pull?.status === "pulling";
  useEffect(() => {
    if (!pulling) return;
    const timer = window.setInterval(() => void onPoll(), 1500);
    return () => window.clearInterval(timer);
  }, [pulling, onPoll]);
  useEffect(() => {
    if (asked && pull && pull.status === "done") void onDone();
  }, [asked, pull?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  const pct = pull?.total ? Math.round(((pull.completed ?? 0) / pull.total) * 100) : 0;
  const start = async () => {
    setAsked(true);
    setError("");
    try {
      const started = await api.pullTag(offer.tag, 65536, "code");
      if (!started.ok) throw new Error(started.error || t("받기를 시작하지 못했습니다"));
      await onPoll();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  };
  return (
    <div className="code-upgrade" role="note">
      <p className="code-upgrade-head">
        <strong>{t("코드 일에 더 큰 모델을 써 볼 수 있습니다")}</strong>
        <small>{t("지금")} {offer.current_params_b}{t("B · 이 카드")} {budget.toFixed(1)}{t("GB 에")} {offer.name}({offer.size_gb.toFixed(1)}{t("GB)가 들어갑니다")}</small>
      </p>
      <p className="code-upgrade-basis">{offer.basis} {t("대화·브라우저 모델은 그대로 두고 코드 탭만 바꿉니다.")}</p>
      {pulling ? (
        <p className="code-upgrade-progress"><Loader2 size={13} className="spin" /> {t("받는 중")} {pct}{t("% — 다 받으면 실제로 한 번 돌려 보고 코드 모델로 바꿉니다")}</p>
      ) : (
        <button type="button" className="code-upgrade-go" onClick={() => void start()}>
          {offer.installed ? t("{0} 코드 모델로 쓰기", offer.name) : t("받고 코드 모델로 쓰기 · {0}GB", offer.size_gb.toFixed(1))}
        </button>
      )}
      {(error || pull?.error) && <p className="local-model-error">{error || pull?.error}</p>}
    </div>
  );
}

/** 백엔드가 준 까닭을 사람 말로. 모르는 값은 그대로 보여 준다 — 삼키면 진단이 사라진다. */
function reasonText(error: string | undefined, row: PickerModel): string {
  switch (error) {
    case "no_tool_calling":
      return t("{0} 은(는) 도구를 부를 수 없어 Sonjari가 일을 못 합니다", row.name);
    case "model_not_installed":
      return t("{0} 이(가) 이 PC 에 없습니다", row.name);
    case "model_not_fully_on_gpu":
      return t("{0} 이(가) 그래픽카드에 다 올라가지 않아 바꾸지 않았습니다", row.name);
    case "split_too_slow":
      return t("{0} 을(를) 램과 나눠 돌려 봤는데 너무 느려 바꾸지 않았습니다", row.name);
    case "model_did_not_generate":
      return t("{0} 이(가) 글자를 만들지 못해 바꾸지 않았습니다", row.name);
    case "model_load_timeout":
      return t("{0} 을(를) 올리는 데 시간이 너무 오래 걸렸습니다", row.name);
    case "model_out_of_memory":
      return t("그래픽카드 메모리와 시스템 램에 모델을 올리지 못했습니다. 메모리를 쓰는 앱을 닫고 다시 시도하거나 다른 모델을 고르세요.");
    case "model_load_failed":
      return t("{0} 을(를) 올리다 Ollama 가 멈췄습니다", row.name);
    case "ollama_runner_missing":
      return t("Ollama 가 반쪽만 깔려 있습니다 — 설정 › 모델에서 고칠 수 있습니다");
    case "ollama_too_old":
      return t("{0} 은(는) 더 새 Ollama 가 필요합니다 — Ollama 를 최신으로 올린 뒤 다시 받아 주세요", row.name);
    case "satellite_uses_brain_models":
      return t("지금은 집 PC 의 모델을 씁니다 — 설정 › 모델에서 「집 PC」 목록으로 고르거나 「이 맥 · 이 PC」로 바꿔 주세요");
    default:
      return error || t("바꾸지 못했습니다");
  }
}
