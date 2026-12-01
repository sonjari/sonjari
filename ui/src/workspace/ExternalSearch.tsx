/**
 * 바깥 검색 — 설정 › 사용자 지정 › 바깥 검색 (`ExternalSearchSection`).
 *
 * 12-01 밤 대표 결정: 키 없는 무료 연결(Exa · Parallel)은 배포 기본값에서 뺀다(업체 문서가 「시험용」 · 약관 위험).
 * 기본은 크롬 검색이고, 바깥 검색은 사용자가 **자기 열쇠**를 넣을 때만 켠다. 그래서
 *   - 업체 목록은 `-key` 업체만 그린다(백엔드가 옛 무료 업체를 돌려줘도 고를 수 없다).
 *   - 업데이트 뒤 한 번 뜨던 권유 카드(`ExternalSearchOffer`)는 걷었다 — 기본값이 크롬이니 권하지 않는다.
 *
 * ## 규율
 * - 「떠나는 것 / 남는 것」 장부가 고지다. 단추 글이 동의를 말한다(「동의하고 켜기」) — 누르는 것이 곧 동의.
 * - 켜짐 여부는 **백엔드가 돌려준 상태로만** 그린다. 누른 대로 그리지 않는다.
 * - 열쇠는 보내고 나면 화면에 다시 안 보인다(백엔드 자격 증명 저장소).
 * - 회사 관리(`hidden`)면 아무것도 안 그린다.
 */
import { t } from "../i18n";
import { ArrowUpRight, Globe2, KeyRound, Loader2, MonitorSmartphone } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { JarvisClient } from "../backend";
import type { ExternalSearchStatus } from "../types";
import "./externalSearch.css";

/** 자기 열쇠 업체만 — 키 없는 무료 연결은 고를 수 없다(12-01 밤). */
export function keyProviders(status: ExternalSearchStatus) {
  return status.providers.filter((row) => row.id.endsWith("-key"));
}

/** 처음 고를 업체: Tavily 가 있으면 그것, 없으면 첫 열쇠 업체. */
function firstChoice(status: ExternalSearchStatus): string {
  const rows = keyProviders(status);
  return rows.find((row) => row.id === "tavily-key")?.id ?? rows[0]?.id ?? "";
}

export function stateLine(status: ExternalSearchStatus): { tone: "ok" | "hold" | "off"; text: string } {
  const name = status.providers.find((row) => row.id === status.provider)?.name ?? "";
  if (status.state === "ready") return { tone: "ok", text: t("켜짐 · {0}", name) };
  if (status.state === "cooldown") return { tone: "hold", text: t("{0} 이 잠시 막혀 크롬으로 검색하는 중", name) };
  if (status.state === "needs_setup") return { tone: "hold", text: t("열쇠를 넣어야 켜집니다") };
  return { tone: "off", text: t("꺼짐 · 크롬으로 검색") };
}

/**
 * 「떠나는 것 / 남는 것」 장부 — 손자리 화면의 고지는 이 두 칸으로 쓴다(바깥 검색 · 위임 훅 · AI 이사 …).
 * 왼쪽 선은 signal(사람이 알고 눌러야 한다), 오른쪽 선은 ok. 글은 그 기능이 실제로 하는 사실만.
 */
export function PcLedger({ label, outHead, out, stayHead, stay }: {
  label: string; outHead: string; out: string[]; stayHead: string; stay: string[];
}) {
  return (
    <div className="xs-ledger" role="group" aria-label={label}>
      <div className="xs-col xs-out">
        <span className="xs-col-head"><ArrowUpRight size={13} aria-hidden /> {outHead}</span>
        <ul>{out.map((line) => <li key={line}>{line}</li>)}</ul>
      </div>
      <div className="xs-col xs-stay">
        <span className="xs-col-head"><MonitorSmartphone size={13} aria-hidden /> {stayHead}</span>
        <ul>{stay.map((line) => <li key={line}>{line}</li>)}</ul>
      </div>
    </div>
  );
}

/** 바깥 검색의 장부 — 백엔드 고지(NOTICE)와 같은 사실만. */
export function Ledger() {
  return <PcLedger label={t("바깥 검색을 켜면")} outHead={t("이 PC를 떠나는 것")} out={[t("검색어"), t("접속 IP (업체가 볼 수 있음)")]}
    stayHead={t("이 PC에 남는 것")} stay={[t("결과 페이지 열기 · 읽기 — 내 크롬"), t("로그인 · 화면 · 파일")]} />;
}

function ProviderChoice({ status, value, onChange, keyText, onKey }: {
  status: ExternalSearchStatus; value: string; onChange: (id: string) => void;
  keyText: string; onKey: (text: string) => void;
}) {
  const rows = keyProviders(status);
  if (!rows.length) return null;
  return (
    <div className="xs-choice">
      <fieldset>
        <legend>{t("내 열쇠로")}</legend>
        <div className="xs-options">
          {rows.map((row) => (
            <label key={row.id} className={`xs-option${value === row.id ? " on" : ""}`}>
              <input type="radio" name="xs-provider" value={row.id} checked={value === row.id} onChange={() => onChange(row.id)} />
              <span>{row.name}</span>
              <KeyRound size={12} aria-hidden />
            </label>
          ))}
        </div>
      </fieldset>
      {value && (
        <label className="xs-key">
          <span>{t("{0} 열쇠", rows.find((row) => row.id === value)?.name ?? "")}</span>
          <input type="password" autoComplete="off" spellCheck={false} value={keyText}
            onChange={(event) => onKey(event.target.value)} placeholder={t("붙여 넣기 — 저장 뒤엔 다시 안 보입니다")} />
        </label>
      )}
    </div>
  );
}

function useExternalSearch(client: JarvisClient | null) {
  const [status, setStatus] = useState<ExternalSearchStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!client) return;
    let alive = true;
    client.getExternalSearch().then((next) => alive && setStatus(next)).catch(() => undefined);
    return () => { alive = false; };
  }, [client]);
  const turnOn = useCallback(async (provider: string, key: string) => {
    if (!client || !status) return false;
    if (provider.endsWith("-key") && !key.trim()) { setError(t("열쇠를 넣어 주세요.")); return false; }
    setBusy(true); setError("");
    try {
      const next = await client.configureExternalSearch({
        enabled: true, consent: true, version: status.version, provider, ...(provider.endsWith("-key") ? { key: key.trim() } : {}),
      });
      setStatus(next);
      return next.state === "ready" || next.state === "cooldown";
    } catch (reason) {
      setError(searchErrorText(reason instanceof Error ? reason.message : String(reason)));
      return false;
    } finally { setBusy(false); }
  }, [client, status]);
  const turnOff = useCallback(async () => {
    if (!client) return;
    setBusy(true); setError("");
    try { setStatus(await client.configureExternalSearch({ enabled: false })); }
    catch (reason) { setError(searchErrorText(reason instanceof Error ? reason.message : String(reason))); }
    finally { setBusy(false); }
  }, [client]);
  return { status, busy, error, turnOn, turnOff };
}

export function searchErrorText(message: string): string {
  if (message.includes("invalid_search_key")) return t("열쇠 모양이 맞지 않습니다. 업체 화면에서 다시 복사해 주세요.");
  if (message.includes("managed_search_disabled") || message.includes("403")) return t("회사에서 관리하는 설정이라 바꿀 수 없습니다.");
  if (message.includes("search_consent_required")) return t("고지가 바뀌었습니다. 다시 열어 확인해 주세요.");
  return t("저장하지 못했습니다. 손자리 본체가 켜져 있는지 확인해 주세요.");
}

/** 설정 › 사용자 지정 › 바깥 검색. */
export function ExternalSearchSection({ client }: { client: JarvisClient }) {
  const { status, busy, error, turnOn, turnOff } = useExternalSearch(client);
  const [provider, setProvider] = useState("");
  const [key, setKey] = useState("");
  // 지금 켜진 업체가 열쇠 업체면 그것을, 아니면(꺼짐 · 옛 무료 연결) 첫 열쇠 업체를 고른 채로 연다.
  useEffect(() => {
    if (!status) return;
    setProvider(status.provider?.endsWith("-key") ? status.provider : firstChoice(status));
  }, [status]);
  if (!status) return <p className="settings-note"><Loader2 size={14} className="spin" /> {t("상태를 읽는 중입니다")}</p>;
  if (status.hidden) return <p className="settings-note">{t("회사에서 관리하는 PC라 바깥 검색을 쓰지 않습니다.")}</p>;
  const line = stateLine(status);
  const on = status.state !== "off";
  const changed = on && !!provider && provider !== status.provider;
  return (
    <div className="settings-block xs-section">
      <p className={`xs-state ${line.tone}`}><Globe2 size={14} aria-hidden /> {line.text}</p>
      <p className="settings-note">{t("기본은 이 PC의 크롬으로 검색합니다. 내 열쇠를 넣으면 검색만 그 업체에 맡기고, 결과 페이지는 지금처럼 크롬에서 엽니다. 업체가 막히면 크롬 검색으로 돌아갑니다.")}</p>
      <Ledger />
      <ProviderChoice status={status} value={provider} onChange={setProvider} keyText={key} onKey={setKey} />
      {error && <p className="settings-error" role="alert">{error}</p>}
      <div className="settings-actions">
        {(!on || changed || status.state === "needs_setup") && (
          <button type="button" className="setup-btn-go" disabled={busy || !provider} onClick={() => void turnOn(provider, key).then((ok) => ok && setKey(""))}>
            {busy ? <Loader2 size={14} className="spin" /> : null} {on ? t("동의하고 바꾸기") : t("동의하고 켜기")}
          </button>
        )}
        {on && <button type="button" className="setup-btn-quiet" disabled={busy} onClick={() => void turnOff()}>{t("끄기 — 크롬으로 검색")}</button>}
      </div>
    </div>
  );
}
