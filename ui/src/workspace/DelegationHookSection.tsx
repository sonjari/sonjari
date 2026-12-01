/**
 * 위임 훅 (12-01 · 백엔드 aa26426d `delegate_hook` · `delegate_install`).
 *
 * 클로드가 일하다 바깥 페이지를 두 장 넘게 읽으면 그 대화에 「이건 손자리에 맡기면 본문이 대화에 안 실린다」 한 줄을 덧붙인다. 막지 않는다.
 * 기본 꺼짐 · 사람이 켤 때만. Claude Code 는 훅, Codex 는 AGENTS.md 한 칸.
 *
 * ## 규율
 * - 켜짐은 **백엔드가 돌려준 상태로만** 그린다(누른 대로 그리지 않는다).
 * - Claude Code 는 「이 PC 에 설치됨」과 「이 프로젝트에서 실제로 돈다」를 나눠 말한다(`effective` · `project_allows_hooks`).
 */
import { t } from "../i18n";
import { Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { ConnectScan, DelegationHookStatus, SetupApi } from "../setup/setupApi";
import { PcLedger } from "./ExternalSearch";
import "./externalSearch.css";

type Target = "claude_code" | "codex";

export function hookLine(target: Target, status: DelegationHookStatus | undefined): string {
  if (!status) return t("이 PC에서 찾지 못했습니다");
  if (status.reason === "config_not_json" || status.reason === "config_unreadable") return t("설정 파일을 읽지 못해 바꾸지 않았습니다");
  if (status.reason === "partial_install") return t("반쯤 설치된 흔적이 있습니다 — 껐다 다시 켜 주세요");
  if (!status.enabled) return target === "codex" ? t("꺼짐 · AGENTS.md 에 안내 한 칸을 넣습니다") : t("꺼짐");
  if (target === "codex") return t("켜짐 · AGENTS.md 에 안내 한 칸");
  if (status.effective === false || status.project_allows_hooks === false) return t("켜짐 · 이 PC 전체 · 이 프로젝트에서는 훅이 꺼져 있음");
  if (status.effective === true) return t("켜짐 · 이 프로젝트에서도 돎");
  return t("켜짐 · 이 PC 전체 (첫 사용 때 확인)");
}

export function DelegationHookSection({ api }: { api: SetupApi | null }) {
  const [scan, setScan] = useState<ConnectScan | null>(null);
  const [busy, setBusy] = useState<Target | "">("");
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    if (!api) return;
    try { setScan(await api.connectScan()); } catch (reason) { setError(String(reason instanceof Error ? reason.message : reason)); }
  }, [api]);
  useEffect(() => { void refresh(); }, [refresh]);

  const status = (target: Target) => scan?.clients.find((row) => row.id === target)?.delegation_hook;
  const toggle = async (target: Target, enabled: boolean) => {
    if (!api) return;
    setBusy(target); setError("");
    try {
      const result = await api.connectDelegationHook(target, enabled);
      if (!result.ok) setError(t("바꾸지 못했습니다: {0}", result.error || result.detail || ""));
      await refresh();
    } catch (reason) {
      setError(t("바꾸지 못했습니다: {0}", reason instanceof Error ? reason.message : String(reason)));
    } finally { setBusy(""); }
  };

  if (!api) return null;
  return (
    <section className="settings-block dh-section" aria-labelledby="dh-title">
      <h3 id="dh-title">{t("웹을 여러 장 읽을 땐 손자리에 넘기라고 알려 주기")}</h3>
      <p className="settings-note">{t("클로드가 일하다 바깥 페이지를 두 장 넘게 읽으면, 그 대화에 「이건 손자리에 맡기면 본문이 대화에 안 실린다」 한 줄을 덧붙입니다. 막지는 않습니다.")}</p>
      {!scan && !error && <p className="settings-note"><Loader2 size={14} className="spin" /> {t("상태를 읽는 중입니다")}</p>}
      {scan && (
        <ul className="settings-rows">
          {(["claude_code", "codex"] as const).map((target) => {
            const row = status(target);
            const on = !!row?.enabled;
            return (
              <li key={target} className="settings-row">
                <div className="settings-row-text">
                  <label htmlFor={`dh-${target}`}>{target === "codex" ? "Codex" : "Claude Code"}</label>
                  <small>{hookLine(target, row)}</small>
                </div>
                <div className="settings-row-control">
                  {busy === target && <Loader2 size={14} className="spin" />}
                  {/* 12-01 대표 「버튼이 제각각」: 설정의 다른 스위치와 같은 부품(settings-switch). */}
                  <button id={`dh-${target}`} type="button" role="switch" aria-checked={on}
                    className={`settings-switch${on ? " is-on" : ""}`}
                    disabled={!row || busy !== ""} onClick={() => void toggle(target, !on)}><span /></button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <PcLedger label={t("위임 훅을 켜면")} outHead={t("클로드에게 가는 것")} out={[t("안내 한 줄 · 요청당 1번")]}
        stayHead={t("이 PC에 남는 것")} stay={[t("읽은 주소 (해시만)"), t("내 다른 훅 · 설정 그대로")]} />
      <p className="settings-note">{t("끄면 넣은 줄만 빠집니다 · 업데이트로 위치가 바뀌어도 클로드를 막지 않습니다")}</p>
      {error && <p className="settings-error" role="alert">{error}</p>}
    </section>
  );
}
