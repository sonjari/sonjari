import { ArrowRight, Download, FileArchive, Mail } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { openExternalUrl, type JarvisClient } from "../backend";
import { t } from "../i18n";
import { MoverReview } from "./MoverReview";
import { moverError, nativeClick, providers, type Provider, type Turn } from "./moverApi";

type TurnAction = "requested" | "acknowledge" | "choose" | "cancel";
const official: Record<Provider, string> = {
  chatgpt: "https://privacy.openai.com/",
  claude: "https://support.claude.com/en/articles/9450526-export-your-claude-data",
  gemini: "https://support.google.com/gemini/answer/16920332",
};

function Scope({ card, plain = false }: { card: Turn; plain?: boolean }) {
  const Tag = plain ? "span" : "p";
  if (card.provider === "claude") return <Tag>{t("업로드한 원본 파일은 제외됩니다.")} {t("프로젝트·지침·메모리는 확인 전입니다.")} {t("조직 계정은 소유자 권한 설정을 확인하세요.")}</Tag>;
  if (card.provider === "chatgpt") return <Tag>{t("첨부는 제외됩니다. 프로젝트·지침·메모리는 확인 전입니다.")}</Tag>;
  if (card.provider === "gemini") return <Tag>{t("ZIP의 관련 폴더만 확인합니다. TGZ·분할 묶음·문서 변환은 지원 전입니다.")}</Tag>;
  return null;
}

export function HumanTurnCard({ card, busy, onAction }: {
  card: Turn; busy: boolean; onAction: (action: TurnAction) => void;
}) {
  const archive = card.signal === "new_archive";
  const link = card.provider ? official[card.provider] : Object.values(official).find(url => url === card.link);
  return <>
    {card.provider && <div className="mover-guide" aria-label={t("수동 내보내기 순서")}>
      <span><Download aria-hidden size={15} />{t("내보내기 요청")}</span><ArrowRight aria-hidden size={13} />
      <span><Mail aria-hidden size={15} />{t("이메일 확인")}</span><ArrowRight aria-hidden size={13} />
      <span><FileArchive aria-hidden size={15} />{t("ZIP 선택")}</span>
    </div>}
    <p>{card.provider ? t(card.instruction) : card.instruction}</p>
    <Scope card={card} />
    {link && <button className="imp-link mover-official" type="button" onClick={() => void openExternalUrl(link)}>
      {t("공식 내보내기 안내 열기")}
    </button>}
    {card.step === "waiting_download" && <p role="status">{t("이메일로 받은 ZIP을 선택하세요.")}</p>}
    <div className="decision-actions three">
      <button className="deny" disabled={busy || card.requested || card.step === "waiting_download"} onClick={() => onAction(archive ? "requested" : "acknowledge")}>
        {archive ? t("요청했어요") : t("마쳤어요")}
      </button>
      {archive && <button className="approve" disabled={busy} onClick={() => onAction("choose")}>{t("받은 파일 선택")}</button>}
      <button className="deny" disabled={busy} onClick={() => onAction("cancel")}>{t("취소")}</button>
    </div>
  </>;
}

function TurnPanel({ id, client, close, other }: { id: string; client: JarvisClient; close: () => void; other?: () => void }) {
  const [card, setCard] = useState<Turn | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  useEffect(() => {
    let alive = true;
    client.getHumanTurn(id).then(next => {
      if (alive && next.kind === "human_turn") setCard(next);
    }).catch(e => { if (alive) setError(moverError(e)); });
    return () => { alive = false; };
  }, [client, id]);

  async function reload() {
    const next = await client.getHumanTurn(id);
    setCard(next);
  }

  async function act(action: TurnAction | "reveal") {
    if (!card || lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      const next = action === "cancel" || action === "requested"
        ? await client.updateHumanTurn(card, action) : await nativeClick<Turn>(card, { action });
      if (next) {
        setCard(next);
        if (next.status === "cancelled") close();
      }
    } catch (e) {
      setError(moverError(e));
      await client.getHumanTurn(id).then(setCard).catch(() => undefined);
    } finally { lock.current = false; setBusy(false); }
  }

  const title = card?.provider ? providers[card.provider] + " · " + t("AI 이사 도우미") : t("사람 차례");
  return <section className="spine-decision mover-card" aria-label={title} aria-busy={busy}>
    <header><strong>{title}</strong></header>
    {card?.status === "waiting" && <HumanTurnCard card={card} busy={busy} onAction={action => void act(action)} />}
    {card?.status === "confirmed" && <>
      {(card.step === "review" || card.step === "review_output") &&
        <MoverReview card={card} onChange={setCard} onReload={reload} onCancel={() => void act("cancel")} busy={busy} />}
      {card.step === "scope" && <>
        <h3>{t("지원 범위")}</h3>
        {card.coverage.map(row => <p key={row.field}>{row.field === "activity" ? t("대화 활동") : row.field === "gemini" ? "Gemini" : t("Gems 지침·파일")} · {
          row.status === "detected" ? t("관련 폴더 발견 · 내용 변환은 지원 전") : t("확인 전")}</p>)}
      </>}
      {card.step === "complete" && <p role="status">{card.output ? t("이사 문서를 저장했습니다.") : t("완료")}</p>}
      {card.output && <div className="decision-actions"><button className="approve" disabled={busy} onClick={() => void act("reveal")}>{t("저장 위치 열기")}</button></div>}
    </>}
    {card?.status === "expired" && <p>{t("카드가 만료되었습니다.")}</p>}
    {card?.status === "cancelled" && <p>{t("취소되었습니다.")}</p>}
    {error && <p role="alert">{error}</p>}
    {(other || !card || ["scope", "complete", "expired", "cancelled"].includes(card.step)) && <div className="mover-foot">
      {other && <button type="button" className="imp-link is-quiet" onClick={other}>{t("다른 사람 차례 보기")}</button>}
      {(!card || ["scope", "complete", "expired", "cancelled"].includes(card.step)) &&
        <button type="button" className="imp-link is-quiet" onClick={close}>{t("닫기")}</button>}
    </div>}
  </section>;
}

/** 설정 › AI 이사 — 공급자를 고르면 이사 카드를 만들고 대화 화면으로 돌아간다(카드는 대화에 뜬다). */
export const MOVER_REFRESH = "sonjari:mover-refresh";

export function MoverStart({ client, onStarted }: { client: JarvisClient; onStarted: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function start(provider: Provider) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const next = await client.startMover(provider);
      try { localStorage.setItem("sonjari.mover.card", next.id); } catch { /* 서버가 카드를 다시 찾는다 */ }
      window.dispatchEvent(new Event(MOVER_REFRESH));
      onStarted();
    } catch (e) { setError(moverError(e)); }
    finally { setBusy(false); }
  }
  return <div className="settings-block">
    <p className="settings-note">{t("다른 AI에서 쓰던 대화 · 지침을 다른 AI에 붙일 문서로 정리합니다. 내보내기는 그 AI의 공식 화면에서 직접 하고, 손자리는 받은 ZIP만 이 PC에서 읽습니다.")}</p>
    <ul className="settings-rows">
      {(Object.keys(providers) as Provider[]).map(provider => <li key={provider} className="settings-row">
        <div className="settings-row-text"><label>{providers[provider]}</label>
          <small><Scope card={{ provider } as Turn} plain /></small></div>
        <div className="settings-row-control">
          <button type="button" className="setup-btn-quiet" disabled={busy} onClick={() => void start(provider)}>{t("이사 시작")}</button>
        </div>
      </li>)}
    </ul>
    {error && <p className="settings-error" role="alert">{error}</p>}
  </div>;
}

/** 대화 화면 — **진행 중인 이사 카드가 있을 때만** 보인다(12-01 대표: 입력창 위에 늘 떠 있던 단추를 걷음). */
export function Mover({ client }: { client: JarvisClient }) {
  const [ids, setIds] = useState<string[]>([]);
  const [chosen, setChosen] = useState<string | null>(() => {
    try { return localStorage.getItem("sonjari.mover.card"); } catch { return null; }
  });
  useEffect(() => {
    try {
      if (chosen) localStorage.setItem("sonjari.mover.card", chosen);
      else localStorage.removeItem("sonjari.mover.card");
    } catch { /* The server still restores pending cards. */ }
  }, [chosen]);
  const listRequest = useRef(0);
  const refresh = useCallback(async () => {
    const request = ++listRequest.current;
    const result = await client.pendingHumanTurns();
    if (request !== listRequest.current) return;
    setIds(result.ids);
    let saved: string | null = null;
    try { saved = localStorage.getItem("sonjari.mover.card"); } catch { /* 없음 */ }
    setChosen(current => (saved && result.ids.includes(saved) ? saved
      : current && result.ids.includes(current) ? current : result.ids[0] ?? null));
  }, [client]);
  useEffect(() => {
    const update = () => { void refresh().catch(() => undefined); };
    update();
    window.addEventListener("focus", update);
    window.addEventListener(MOVER_REFRESH, update);
    const timer = window.setInterval(() => { if (!document.hidden) update(); }, 30000);
    return () => {
      window.removeEventListener("focus", update);
      window.removeEventListener(MOVER_REFRESH, update);
      window.clearInterval(timer);
    };
  }, [refresh]);
  const active = chosen && ids.includes(chosen) ? chosen : ids[0];
  if (!active) return null;
  function close() {
    setIds(current => current.filter(id => id !== active));
    setChosen(null);
    void refresh().catch(() => undefined);
  }
  return <div className="message-column mover">
    <TurnPanel key={active} id={active} client={client} close={close}
      other={ids.length > 1 ? () => setChosen(ids[(ids.indexOf(active!) + 1) % ids.length]) : undefined} />
  </div>;
}
