/**
 * 그림 무대 — 「현상」 (2026-11-26 대표 「현상으로 가자 · 실제 그림이랑 연결」 · 설계 docs/설계_그림무대_현상_2026-11-26.ko.md).
 *
 * 굽는 동안 엔진이 걸음마다 내주는 중간 그림(`--preview proj` · 128px)이 뿌연 빛에서 또렷해지고, 다 그리면 완성 그림이 그 위로 떠오른다.
 * 중간 그림이 없는 판(옛 실행기 · preview_on=false)은 흉내 내지 않는다 — 그림 칸은 어둡게 숨 쉬고, 끝 그림만 0.8초에 흐림→또렷.
 * 색은 tokens.css 의 뜻만: 보라(brand) = 손자리가 일하는 중 · 초록(ok) = 다 됐다. 칸은 선이 아니라 기계 쪽 찬 흑연으로 나눈다.
 * 같은 자리에서 + 「그림」으로 열면 대기 무대(설명 · 크기 · 참고 사진 · 그리기) — 3D · 영상 무대와 같은 자리를 다시 쓴다(11-16 대표).
 * (오로라 연출은 대표가 현상을 고른 뒤 뺐다 — 시안 커밋 aa0e269c 에 남아 있다.)
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { t } from "../i18n";
import { GEN_IMAGE_SHAPES, type GenImageShape, type GenImageView } from "./genImageState";
import "./genImageStage.css";

/** 판 폴더 안 파일 하나 → 화면에 띄울 주소(열쇠가 필요해 받아서 blob 으로 · 3D 무대의 `Gen3dLoad` 와 같은 모양). */
export type GenImageLoad = (genId: string, name: string) => Promise<string>;

export type GenImageDrawRequest = { prompt: string; shape: GenImageShape; refs: File[] };

export type GenImageActions = { onDownload?: () => void; onReveal?: () => void; onRedo?: () => void };

export const GEN_IMAGE_MAX_REFS = 3;
const REF_MAX_BYTES = 15 * 1024 * 1024;

function useFileUrl(load: GenImageLoad | undefined, genId: string | undefined, name: string | undefined) {
  const [url, setUrl] = useState<{ key: string; url: string } | null>(null);
  const key = genId && name ? `${genId}/${name}` : "";
  useEffect(() => {
    if (!load || !genId || !name) return;
    let alive = true;
    void load(genId, name).then((value) => { if (alive) setUrl({ key: `${genId}/${name}`, url: value }); }).catch(() => null);
    return () => { alive = false; };
  }, [load, genId, name]);
  // 다른 판 · 다른 걸음의 주소는 쓰지 않되, 새 걸음 그림이 오기 전까지는 앞 걸음 그림을 그대로 둔다(칸이 깜빡이지 않게).
  return url && (url.key === key || (key && url.key.startsWith(`${genId}/`))) ? url.url : undefined;
}

/** 굽는 동안 지난 초를 화면에서 흘린다 — 본체가 마지막에 잰 초 + 그 뒤 흐른 시간. 남은 시간은 만들지 않는다. */
function useLiveSec(view: GenImageView): number {
  const working = view.phase === "loading" || view.phase === "drawing";
  const [, tick] = useState(0);
  useEffect(() => {
    if (!working) return;
    const id = window.setInterval(() => tick((n) => n + 1), 200);
    return () => window.clearInterval(id);
  }, [working]);
  return working ? view.sec + Math.max(0, Date.now() - view.at) / 1000 : view.sec;
}

export function GenImageStage({ view, load, actions, onDraw, onShape, notice, rehearsal }: {
  view: GenImageView;
  load?: GenImageLoad;
  actions?: GenImageActions;
  /** 대기 무대의 「그리기」. 없으면 대기 무대를 그리지 않는다. */
  onDraw?: (request: GenImageDrawRequest) => void;
  onShape?: (shape: GenImageShape) => void;
  /** 단추 결과 · 시작 실패 한 줄(「다운로드 폴더에 저장했습니다」 등). */
  notice?: string;
  /** 리허설 조종(개발 모드에서만) — 다시 재생 · 「숫자는 예시」 표시. */
  rehearsal?: { onReplay: () => void; note: string };
}) {
  if (view.phase === "idle") return <GenImageIdle view={view} onDraw={onDraw} onShape={onShape} notice={notice} />;
  return <GenImageDevelop view={view} load={load} actions={actions} notice={notice} rehearsal={rehearsal} />;
}

function GenImageDevelop({ view, load, actions, notice, rehearsal }: {
  view: GenImageView; load?: GenImageLoad; actions?: GenImageActions; notice?: string;
  rehearsal?: { onReplay: () => void; note: string };
}) {
  const done = view.phase === "done";
  const failed = view.phase === "failed";
  const previewUrl = useFileUrl(load, view.genId, view.previewOn ? view.preview : undefined);
  const imageUrl = useFileUrl(load, view.genId, done ? view.image : undefined);
  const sec = useLiveSec(view);
  const p = view.total > 0 ? Math.min(1, view.step / view.total) : 0;
  const shown = done ? 1 : p;
  const previewStyle = useMemo(() => {
    // 앞 걸음일수록 흐리고 빛이 빠져 있다. 중간 그림은 128px 라 마지막 걸음에도 조금 흐리게 둔다(네모 화소가 보이지 않게).
    const k = 1 - p;
    return {
      filter: `blur(${(3 + Math.pow(k, 1.3) * 20).toFixed(1)}px) saturate(${(0.45 + 0.55 * p).toFixed(2)}) brightness(${(0.72 + 0.28 * p).toFixed(2)})`,
      opacity: 0.6 + 0.4 * p,
    };
  }, [p]);
  // 중간 그림이 하나도 없으면(아직 첫 걸음 전 · 미리보기 없는 판) 그림 칸은 어둡게 숨 쉰다.
  const waiting = !done && !failed && !previewUrl;
  const status = done ? t("다 그렸습니다") : failed ? t("그리지 못했습니다") : view.phase === "loading" ? t("그림 모델을 올리는 중") : t("그리는 중");
  return (
    <section className="gis" aria-label={t("그림 무대")} style={{ "--gis-w": view.width, "--gis-h": view.height } as React.CSSProperties}>
      <div className={`gis-frame${waiting ? " gis-frame--wait" : ""}`}>
        {previewUrl && !failed && <img className="gis-img gis-preview" src={previewUrl} alt="" style={previewStyle} data-done={done || undefined} />}
        {imageUrl && <img className="gis-img gis-final" src={imageUrl} alt={view.prompt} />}
        <div className="gis-status" role="status">
          <span className={`gis-dot ${done ? "done" : failed ? "fail" : "work"}`} />
          <span>{status}</span>
        </div>
        {rehearsal && (
          <div className="gis-rehearsal" role="group" aria-label={t("리허설")}>
            <button type="button" onClick={rehearsal.onReplay}>{t("다시 재생")}</button>
            <small>{rehearsal.note}</small>
          </div>
        )}
        {failed && view.error && <p className="gis-error" title={view.error}>{view.error}</p>}
        {(done || failed) && actions && (
          <div className="gis-acts">
            {done && actions.onDownload && <button type="button" className="gis-act primary" onClick={actions.onDownload}>{t("내려받기")}</button>}
            {done && actions.onReveal && <button type="button" className="gis-act" onClick={actions.onReveal}>{t("폴더에서 보기")}</button>}
            {actions.onRedo && <button type="button" className="gis-act" onClick={actions.onRedo}>{t("다시 그리기")}</button>}
          </div>
        )}
        {!failed && <div className="gis-line" style={{ transform: `scaleX(${shown})` }} data-done={done || undefined} />}
      </div>
      {notice && <p className="gis-notice" role="status">{notice}</p>}
      <div className="gis-facts">
        <p className="gis-prompt" title={view.prompt}>{view.prompt}</p>
        <span>{done ? t("{0}걸음", view.total) : t("걸음 {0}/{1}", view.step, view.total)}</span>
        <span>{t("{0}초", sec.toFixed(1))}</span>
        <span>{`${view.width}×${view.height}`}</span>
        {view.model && <span>{view.model}</span>}
      </div>
    </section>
  );
}

const SHAPE_ORDER: GenImageShape[] = ["square", "wide", "tall"];

function shapeLabel(shape: GenImageShape): string {
  return shape === "square" ? t("정사각") : shape === "wide" ? t("가로") : t("세로");
}

/** 대기 무대 — 빈 칸이 고른 크기의 비율 그대로 서 있다(그려질 그림의 모양을 미리 보인다). */
function GenImageIdle({ view, onDraw, onShape, notice }: {
  view: GenImageView; onDraw?: (request: GenImageDrawRequest) => void; onShape?: (shape: GenImageShape) => void; notice?: string;
}) {
  const [prompt, setPrompt] = useState(view.prompt);
  const [refs, setRefs] = useState<File[]>([]);
  const [refProblem, setRefProblem] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);
  const thumbs = useMemo(() => refs.map((file) => URL.createObjectURL(file)), [refs]);
  useEffect(() => () => thumbs.forEach((url) => URL.revokeObjectURL(url)), [thumbs]);
  useEffect(() => { textRef.current?.focus(); }, []);
  const shape = view.shape;
  const { width, height } = GEN_IMAGE_SHAPES[shape];
  const ready = prompt.trim().length > 0 && Boolean(onDraw);
  const submit = () => { if (ready) onDraw?.({ prompt: prompt.trim(), shape, refs }); };
  const addRefs = (list: FileList | null) => {
    const picked = Array.from(list ?? []);
    const ok = picked.filter((file) => /^image\/(png|jpeg|webp)$/.test(file.type) && file.size <= REF_MAX_BYTES);
    setRefProblem(ok.length < picked.length ? t("PNG · JPEG · WebP 그림만, 한 장 15MB 까지 넣을 수 있습니다") : "");
    setRefs((prev) => [...prev, ...ok].slice(0, GEN_IMAGE_MAX_REFS));
  };
  return (
    <section className="gis gis--idle" aria-label={t("그림 무대")} style={{ "--gis-w": width, "--gis-h": height } as React.CSSProperties}>
      <div className="gis-frame gis-canvas">
        <span className="gis-canvas-size">{`${width}×${height}`}</span>
        <div className="gis-refs">
          {thumbs.map((url, index) => (
            <span className="gis-ref" key={url}>
              <img src={url} alt={t("참고 사진 {0}", index + 1)} />
              <button type="button" aria-label={t("참고 사진 {0} 빼기", index + 1)} onClick={() => setRefs((prev) => prev.filter((_, i) => i !== index))}>×</button>
            </span>
          ))}
          {refs.length < GEN_IMAGE_MAX_REFS && (
            <button type="button" className="gis-ref-add" onClick={() => fileRef.current?.click()}>
              {t("참고 사진 넣기")}<small>{t("{0}장까지", GEN_IMAGE_MAX_REFS)}</small>
            </button>
          )}
          <input ref={fileRef} type="file" accept="image/png,image/jpeg,image/webp" multiple hidden
            onChange={(event) => { addRefs(event.target.files); event.target.value = ""; }} />
        </div>
      </div>
      {(refProblem || notice) && <p className="gis-notice" role="status">{refProblem || notice}</p>}
      <div className="gis-compose">
        <textarea
          ref={textRef}
          className="gis-input"
          rows={2}
          value={prompt}
          placeholder={t("무엇을 그릴까요? 예: 눈 내린 숲속에 앉은 작은 여우, 해 질 녘 등불 빛")}
          aria-label={t("그릴 것")}
          onChange={(event) => setPrompt(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); submit(); } }}
        />
        <div className="gis-compose-row">
          <div className="gis-shapes" role="radiogroup" aria-label={t("크기")}>
            {SHAPE_ORDER.map((name) => {
              const size = GEN_IMAGE_SHAPES[name];
              return (
                <button key={name} type="button" role="radio" aria-checked={shape === name} className="gis-shape"
                  onClick={() => onShape?.(name)} title={`${size.width}×${size.height}`}>
                  <i style={{ aspectRatio: `${size.width} / ${size.height}` }} aria-hidden />
                  {shapeLabel(name)}
                </button>
              );
            })}
          </div>
          <button type="button" className="gis-act primary gis-draw" onClick={submit} disabled={!ready}>{t("그리기")}</button>
        </div>
      </div>
    </section>
  );
}
