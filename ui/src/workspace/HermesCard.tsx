/**
 * 헤르메스 잇기 · 모델 맞추기 (12-01 시안 3 · W4 첫 조각 f6bfb9a5).
 *
 * `POST /v1/setup/connect/hermes/preview` → 계획(plan_id)과 `model_overlap` → 사람이 고른 뒤 `…/plans/{id}/connect {match_model}`.
 * B1 실측(12-01): 이 PC 는 모델을 한 번에 하나만 올려(OLLAMA_MAX_LOADED_MODELS=1) 다른 모델이면 헤르메스가 15분 멈췄고, 같은 모델이면 57초에 끝났다.
 * 모델 맞추기는 **기본 꺼짐** — 사람이 그 단추를 누를 때만, 백업한 뒤 헤르메스 설정의 모델 줄만 바꾼다.
 * 표시는 「연결 확인」까지 — 공식 연동이라 쓰지 않는다.
 */
import { t } from "../i18n";
import { Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import type { SetupApi } from "../setup/setupApi";
import "./externalSearch.css";

export interface HermesOverlap {
  hermes: { name: string; context_length: number | null };
  sonjari: { name: string; context_length: number | null };
  max_loaded_models: string | null;
  warning: string;
}
export interface HermesPreview {
  ok: boolean; status: string; error?: string; can_connect: boolean; plan_id?: string;
  model_overlap?: HermesOverlap | null; receipt_id?: string | null; path?: string;
}

export function HermesCard({ api }: { api: SetupApi | null }) {
  const [preview, setPreview] = useState<HermesPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    if (!api) return;
    try { setPreview(await api.hermesPreview()); } catch { setPreview(null); }
  }, [api]);
  useEffect(() => { void load(); }, [load]);

  if (!api || !preview || preview.status === "not_installed") return null;
  const overlap = preview.model_overlap ?? null;
  const connect = async (matchModel: boolean) => {
    if (!preview.plan_id) return;
    setBusy(true); setError("");
    try {
      const result = await api.hermesConnect(preview.plan_id, matchModel);
      if (result.ok) setDone(matchModel ? t("연결 확인 · 손자리와 같은 모델로 맞춤") : t("연결 확인"));
      else setError(t("잇지 못했습니다: {0}", result.error ?? ""));
      await load();
    } catch (reason) {
      setError(t("잇지 못했습니다: {0}", reason instanceof Error ? reason.message : String(reason)));
    } finally { setBusy(false); }
  };

  return (
    <section className="settings-block hm-card" aria-labelledby="hm-title">
      <h3 id="hm-title">{t("Hermes 에 손자리 잇기")}</h3>
      {done && <p className="xs-state ok">{done}</p>}
      {preview.status === "conflict" && <p className="settings-error">{t("Hermes 설정에 같은 이름의 다른 서버가 있어 건드리지 않았습니다. 설정 파일을 직접 확인해 주세요.")}</p>}
      {overlap && !done && (
        <>
          <div className="hm-warn">
            <b>{t("모델이 달라 멈출 수 있습니다.")}</b>{" "}
            {t("이 PC는 모델을 한 번에 하나만 올립니다. Hermes({0})와 손자리({1})가 서로 밀어내면 Hermes가 결과를 기다리다 멈춥니다.", overlap.hermes.name, overlap.sonjari.name)}
          </div>
          <div className="hm-diff" aria-label={t("Hermes 설정에서 바뀌는 줄")}>
            <span className="hm-old">model: {overlap.hermes.name}</span>
            <span className="hm-new">model: {overlap.sonjari.name}</span>
          </div>
        </>
      )}
      {error && <p className="settings-error" role="alert">{error}</p>}
      {preview.can_connect && !done && (
        <div className="settings-actions">
          {overlap ? (
            <>
              <button type="button" className="setup-btn-go" disabled={busy} onClick={() => void connect(true)}>
                {busy ? <Loader2 size={14} className="spin" /> : null} {t("손자리와 같은 모델로 맞추고 잇기")}
              </button>
              <button type="button" className="setup-btn-quiet" disabled={busy} onClick={() => void connect(false)}>{t("모델은 그대로 두고 잇기")}</button>
            </>
          ) : (
            <button type="button" className="setup-btn-go" disabled={busy} onClick={() => void connect(false)}>{t("잇기")}</button>
          )}
        </div>
      )}
      <p className="settings-note">{t("바꾸기 전 설정은 백업합니다 · 「풀기」로 손자리 줄만 뺍니다")}</p>
    </section>
  );
}
