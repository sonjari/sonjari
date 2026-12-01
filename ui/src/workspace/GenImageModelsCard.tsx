/**
 * 그림 모델 받기 카드 (2026-11-25 · 대표 「그림 만들기는 숨기지 않는다 — 모델이 없는 PC 에서 누르면 받을까요 카드」).
 *
 * - 그림 모델은 팩이 아니라 기본 기능이다. 받는 장치 · 상태 모양은 팩과 같다(`PackModelsStatus` · `/v1/genimage/models`).
 * - **누른 것이 동의**: 받기 전에 줄마다 크기 · 라이선스(원문 링크) · 받는 자리 · 남은 디스크가 먼저 보인다. 저절로 받지 않는다.
 * - 막대는 백엔드가 준 받은 바이트로만 채운다(시간으로 채우지도, 남은 시간을 말하지도 않는다) — `PackModels` 와 같은 규칙.
 * - 다른 운영체제용 줄은 숨긴다(손님에게 쓸데없는 줄). 영상 팩 등으로 이미 있는 줄은 「이미 있음」.
 * - 다 받으면 `onReady` 를 한 번 부른다 — 부른 쪽이 바로 그림 만들기로 잇는다.
 */
import { t } from "../i18n";
import { CheckCircle2, Circle, CircleDashed, Download, ExternalLink, ImagePlus, Loader2, Square, TriangleAlert, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import type { JarvisClient } from "../backend";
import type { PackModelRow, PackModelsStatus } from "../types";
import { formatBytes, modelsProblem, packFetchProgress, receivedPercent } from "./PackModels";

const POLL_MS = 1000;

/** 줄 이름 — 모델 id 대신 사람 말. 모르는 id 는 그대로. */
export function genImageRowName(id: string): string {
  if (id.startsWith("sdcpp-cudart")) return t("CUDA 런타임");
  if (id.startsWith("sdcpp")) return t("실행기(stable-diffusion.cpp)");
  if (id === "klein-4b-q8") return t("그림 모델 FLUX.2 klein 4B");
  if (id === "klein-text-q8") return t("글 읽기 모델 Qwen3-4B");
  if (id === "klein-vae") return t("그림 풀기 FLUX.2 small decoder");
  return id;
}

export interface GenImageModelsCardProps {
  client: JarvisClient;
  /** 다 받아 바로 그릴 수 있게 됐을 때 한 번. */
  onReady?: () => void;
  /** 「나중에」 · 닫기. 없으면 닫기 단추를 안 그린다. */
  onClose?: () => void;
}

function RowIcon({ state }: { state: PackModelRow["state"] }) {
  if (state === "ready") return <CheckCircle2 size={16} className="pm-ok" aria-label={t("받음")} />;
  if (state === "downloading") return <Loader2 size={16} className="pm-work spin" aria-label={t("받는 중")} />;
  if (state === "failed") return <TriangleAlert size={16} className="pm-bad" aria-label={t("실패")} />;
  if (state === "partial") return <CircleDashed size={16} className="pm-todo" aria-label={t("일부 받음")} />;
  return <Circle size={16} className="pm-todo" aria-label={t("안 받음")} />;
}

export function GenImageModelsCard({ client, onReady, onClose }: GenImageModelsCardProps) {
  const [status, setStatus] = useState<PackModelsStatus | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  const announced = useRef(false);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const take = useCallback((next: PackModelsStatus) => {
    if (!alive.current) return;
    setStatus(next);
    if (next.all_ready && !announced.current) {
      announced.current = true;
      onReady?.();
    }
  }, [onReady]);

  const refresh = useCallback(async () => {
    try {
      take(await client.genImageModels());
    } catch (reason) {
      if (alive.current) setProblem(modelsProblem(reason));
    }
  }, [client, take]);

  useEffect(() => { void refresh(); }, [refresh]);

  const running = status?.state === "running";
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [running, refresh]);

  const act = async (call: () => Promise<PackModelsStatus>) => {
    setBusy(true);
    setProblem("");
    try {
      take(await call());
    } catch (reason) {
      if (alive.current) setProblem(modelsProblem(reason, status));
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const rows = (status?.models ?? []).filter((row) => row.state !== "not_for_this_machine");
  const progress = status ? packFetchProgress(status) : null;
  const ready = Boolean(status?.all_ready);
  const anyPartial = rows.some((row) => row.state === "partial");
  const failedText = !problem && status && (status.state === "failed") && status.error ? modelsProblem(status.error, status) : "";
  const diskShort = Boolean(status && status.needs_fetch && !status.disk_ok);

  return (
    <section className="genimage-card" data-testid="genimage-models-card" aria-live="polite">
      <header className="genimage-card-head">
        <ImagePlus size={18} aria-hidden="true" />
        <strong>{ready ? t("그림 모델이 준비됐습니다") : t("그림 모델이 아직 없습니다 — 받을까요?")}</strong>
        {onClose && (
          <button type="button" className="setup-btn-quiet genimage-card-close" onClick={onClose} aria-label={t("닫기")}>
            <X size={14} aria-hidden="true" />
          </button>
        )}
      </header>
      {!status && !problem && <p className="genimage-card-line">{t("확인하는 중…")}</p>}
      {status && !ready && (
        <p className="genimage-card-line">
          {status.to_download_bytes > 0
            ? t("그림을 만들려면 이 PC 에 그림 모델을 한 번 받아야 합니다. 약 {0} · 남은 자리 {1}",
              formatBytes(status.to_download_bytes), formatBytes(status.disk_free_bytes))
            : t("그림을 만들려면 이 PC 에 그림 모델을 한 번 들여야 합니다.")}
          {status.root ? <span className="genimage-card-where" title={status.root}> · {t("받는 자리 {0}", status.root)}</span> : null}
        </p>
      )}
      {ready && <p className="genimage-card-line">{t("이제 그림을 만들 수 있습니다.")}</p>}
      {rows.length > 0 && (
        <ul className="pm-list">
          {rows.map((row) => {
            const percent = receivedPercent(row);
            return (
              <li key={row.id} className={`pm-row is-${row.state}`} data-state={row.state}>
                <RowIcon state={row.state} />
                <span className="pm-name">{genImageRowName(row.id)}</span>
                {row.configured
                  ? <span className="pm-foreign" title={row.path}>{t("이미 있음 · 받지 않아도 됨")}</span>
                  : <span className="pm-size">{formatBytes(row.size)}</span>}
                <a className="pm-license" href={row.license_url} target="_blank" rel="noreferrer" title={row.license}>
                  <ExternalLink size={12} aria-hidden="true" /> {row.license.split("(")[0].trim()}
                </a>
                {row.state === "downloading" && (
                  <>
                    {percent === null
                      ? <span className="pm-bar is-unknown" role="progressbar" aria-label={t("받는 중")}><i /></span>
                      : <span className="pm-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
                          <i style={{ width: `${percent}%` }} />
                        </span>}
                    <span className="pm-bytes">{formatBytes(row.received)} / {formatBytes(row.size)}</span>
                  </>
                )}
                {row.state === "partial" && <span className="pm-bytes">{formatBytes(row.received)} / {formatBytes(row.size)}</span>}
              </li>
            );
          })}
        </ul>
      )}
      {running && progress && progress.total > 0 && (
        <p className="genimage-card-line" data-testid="genimage-progress">
          {t("{0} / {1} 받음", formatBytes(progress.received), formatBytes(progress.total))}
        </p>
      )}
      {(problem || failedText) && <p className="pm-error" role="alert">{problem || failedText}</p>}
      {diskShort && !problem && (
        <p className="pm-error" role="alert">
          {t("디스크 빈 공간이 모자랍니다. {0} 필요, {1} 남음. 자리를 비운 뒤 다시 눌러 주세요.",
            formatBytes(status!.disk_needed_bytes), formatBytes(status!.disk_free_bytes))}
        </p>
      )}
      {status && !ready && (
        <div className="genimage-card-actions">
          {running ? (
            <button type="button" className="setup-btn-quiet" onClick={() => void act(() => client.cancelGenImageModels())} disabled={busy}>
              <Square size={13} aria-hidden="true" /> {t("멈추기")}
            </button>
          ) : (
            <button type="button" className="setup-btn" onClick={() => void act(() => client.fetchGenImageModels())} disabled={busy || diskShort}>
              <Download size={14} aria-hidden="true" /> {anyPartial ? t("이어 받기") : t("받기")}
            </button>
          )}
          {onClose && !running && (
            <button type="button" className="setup-btn-quiet" onClick={onClose}>{t("나중에")}</button>
          )}
          <span className="genimage-card-consent">{t("받기를 누르면 위 라이선스에 동의하고 받습니다. 받은 뒤 파일마다 원본과 같은지 확인합니다.")}</span>
        </div>
      )}
    </section>
  );
}

export default GenImageModelsCard;
