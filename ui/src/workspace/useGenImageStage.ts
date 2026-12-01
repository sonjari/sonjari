/**
 * 그림 무대를 앱에 잇는 자리 (2026-11-26 · 설계 docs/설계_그림무대_현상_2026-11-26.ko.md).
 *
 * - 백엔드 `genimage_stage` 알림 → 판(job)마다 `GenImageView` 하나(`applyGenImageEvent`).
 * - 3D 무대와 같은 자리를 쓴다. 한 판에 그림 · 3D 가 둘 다 있으면 **나중에 알림이 온 쪽**이 주인(그림 그리고 3D 로 굽는 흐름).
 * - + 「그림」 → 화면만의 판(`genimage:new-…`)을 「대기」로 열어 컴퓨터 칸에 띄운다. 「그리기」는 그 판 번호로 본체에 보낸다.
 * - 파일은 열쇠로 받아 blob 주소로(3D 의 `gen3dFile` 과 같음). 경로는 오가지 않는다 — 판 번호와 파일 이름만.
 * - 리허설(개발 모드 전용 `?genImageFixture=develop|idle`)은 같은 알림 모양을 흘린다.
 */
import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";
import { t } from "../i18n";
import type { JarvisClient } from "../backend";
import { applyGenImageEvent, genImageWorking, idleGenImage, type GenImageShape, type GenImageView } from "./genImageState";
import type { GenImageActions, GenImageDrawRequest, GenImageLoad } from "./GenImageStage";

const FIXTURE_JOB = "fixture-genimage";

/** 단추 · 그리기 실패를 사람 말로. 본체 까닭(한국어)은 그대로 내보내지 않는다 — 영어 화면에 새지 않게 상태로 고른다. */
export function genImageProblem(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error ?? "");
  if (text.startsWith("genimage_409:busy")) return t("앞 그림을 그리는 중입니다. 끝나면 다시 눌러 주세요.");
  if (text.startsWith("genimage_409:not_ready")) return t("그림 모델이 아직 없습니다. + 단추의 「그림 만들기」에서 받아 주세요.");
  if (text.startsWith("genimage_404")) return t("그림 파일을 찾지 못했습니다.");
  if (text.startsWith("genimage_400")) return t("그릴 수 없는 요청입니다. 설명과 참고 사진을 확인해 주세요.");
  return t("본체에 닿지 못했습니다. 잠시 뒤 다시 눌러 주세요.");
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((done, fail) => {
    const reader = new FileReader();
    reader.onload = () => done(String(reader.result ?? "").replace(/^data:[^,]*,/, ""));
    reader.onerror = () => fail(reader.error);
    reader.readAsDataURL(file);
  });
}

export function useGenImageStage({ clientRef, setLastJobId, openComputer }: {
  clientRef: MutableRefObject<JarvisClient | null>;
  setLastJobId: (jobId: string) => void;
  openComputer: () => void;
}) {
  const [views, setViews] = useState<Record<string, GenImageView>>({});
  const [notices, setNotices] = useState<Record<string, string>>({});
  const viewsRef = useRef(views);
  viewsRef.current = views;
  /** 판마다 무대 주인 — 마지막 알림이 그림이면 "image", 3D 면 "gen3d". 상태 변경이 같이 오므로 다시 그리기는 따로 안 부른다. */
  const lead = useRef<Record<string, "image" | "gen3d">>({});
  const urls = useRef(new Map<string, Promise<string>>());
  const fixture = useRef<null | { replay: () => void; file: GenImageLoad }>(null);

  const apply = useCallback((jobId: string, payload: Record<string, unknown>) => {
    if (!jobId) return;
    lead.current[jobId] = "image";
    setViews((rows) => {
      const next = applyGenImageEvent(rows[jobId], payload);
      return next ? { ...rows, [jobId]: next } : rows;
    });
    if (payload.state === "loading") setNotices((rows) => (rows[jobId] ? { ...rows, [jobId]: "" } : rows));
  }, []);
  const noteGen3d = useCallback((jobId: string) => { if (jobId) lead.current[jobId] = "gen3d"; }, []);

  // 리허설(개발 모드 전용): `?genImageFixture=develop` — 실제로 구운 여우 한 판을 같은 알림 모양으로 흘린다 · `=idle` 은 대기 무대.
  useEffect(() => {
    const name = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("genImageFixture") : null;
    if (!name) return;
    let stop = () => {};
    void import("./genImageFixture").then(({ playGenImageFixture, genImageFixtureFile }) => {
      setLastJobId(FIXTURE_JOB);
      if (name === "idle") {
        // 대기 무대에서 「그리기」를 누르면 같은 여우 한 판을 흘린다(리허설이라 글 · 크기와 상관없다).
        setViews((rows) => ({ ...rows, [FIXTURE_JOB]: idleGenImage() }));
        const start = () => { stop(); const run = playGenImageFixture((payload) => apply(FIXTURE_JOB, payload)); stop = run.stop; };
        fixture.current = { replay: start, file: genImageFixtureFile };
        return;
      }
      const run = playGenImageFixture((payload) => apply(FIXTURE_JOB, payload));
      fixture.current = { replay: run.replay, file: genImageFixtureFile };
      stop = run.stop;
    });
    return () => stop();
  }, [apply, setLastJobId]);

  const load = useCallback<GenImageLoad>((genId, name) => {
    if (fixture.current) return fixture.current.file(genId, name);
    const key = `${genId}/${name}`;
    let hit = urls.current.get(key);
    if (!hit) {
      const client = clientRef.current;
      hit = client ? client.genImageFile(genId, name).then((blob) => URL.createObjectURL(blob)) : Promise.reject(new Error("no_client"));
      hit.catch(() => urls.current.delete(key));
      urls.current.set(key, hit);
    }
    return hit;
  }, [clientRef]);

  const say = (jobId: string, text: string) => setNotices((rows) => ({ ...rows, [jobId]: text }));

  /** + 「그림」 — 대기 무대를 연다. 이미 대기 중인 화면 판이 있으면 그 판을 다시 띄운다(판을 쌓지 않는다). */
  const openIdle = useCallback(() => {
    const open = Object.entries(viewsRef.current).find(([key, view]) => key.startsWith("genimage:new-") && view.phase === "idle");
    const id = open ? open[0] : `genimage:new-${Date.now().toString(36)}`;
    if (!open) setViews((rows) => ({ ...rows, [id]: idleGenImage() }));
    lead.current[id] = "image";
    setLastJobId(id);
    openComputer();
  }, [openComputer, setLastJobId]);

  const setShape = useCallback((jobId: string, shape: GenImageShape) => {
    setViews((rows) => (rows[jobId] ? { ...rows, [jobId]: { ...idleGenImage(shape, rows[jobId].prompt) } } : rows));
  }, []);

  const draw = useCallback(async (jobId: string, request: GenImageDrawRequest) => {
    if (jobId === FIXTURE_JOB) { fixture.current?.replay(); return; }
    const client = clientRef.current;
    if (!client) { say(jobId, genImageProblem(new Error("no_client"))); return; }
    try {
      const refs = await Promise.all(request.refs.map(async (file) => ({ name: file.name, data_base64: await fileToBase64(file) })));
      setViews((rows) => ({ ...rows, [jobId]: { ...idleGenImage(request.shape, request.prompt), phase: "loading", at: Date.now() } }));
      say(jobId, "");
      await client.genImageDraw({ prompt: request.prompt, shape: request.shape, job_id: jobId, refs });
    } catch (error) {
      // 시작을 못 했으면 대기 무대로 돌려 글 · 크기를 그대로 둔다.
      setViews((rows) => ({ ...rows, [jobId]: idleGenImage(request.shape, request.prompt) }));
      say(jobId, genImageProblem(error));
    }
  }, [clientRef]);

  const actionsFor = useCallback((jobId: string, view: GenImageView): GenImageActions | undefined => {
    if (!view.genId) return undefined;
    const genId = view.genId;
    if (jobId === FIXTURE_JOB) {
      const rehearsal = () => say(jobId, t("리허설이라 파일을 다루지 않습니다."));
      return { onDownload: rehearsal, onReveal: rehearsal, onRedo: () => fixture.current?.replay() };
    }
    const client = clientRef.current;
    if (!client) return undefined;
    return {
      onDownload: () => {
        void client.genImageDownload(genId)
          .then((done) => say(jobId, t("다운로드 폴더에 저장했습니다 · {0}", done.name)))
          .catch((error) => say(jobId, genImageProblem(error)));
      },
      onReveal: () => {
        void client.genImageReveal(genId)
          .then((done) => { if (!done.ok) say(jobId, t("이 컴퓨터에서는 폴더를 열 수 없습니다.")); })
          .catch((error) => say(jobId, genImageProblem(error)));
      },
      onRedo: () => {
        say(jobId, "");
        void client.genImageRedo(genId, jobId).catch((error) => say(jobId, genImageProblem(error)));
      },
    };
  }, [clientRef]);

  /** 이 판의 무대 주인이 그림인가(3D 가 같은 판에 있으면 나중에 알림이 온 쪽). */
  const showFor = (jobId: string, hasGen3d: boolean): GenImageView | undefined => {
    const view = jobId ? views[jobId] : undefined;
    if (!view) return undefined;
    return !hasGen3d || lead.current[jobId] === "image" ? view : undefined;
  };

  return {
    views, notices, apply, noteGen3d, load, openIdle, setShape, draw, actionsFor, showFor,
    working: (jobId: string) => genImageWorking(views[jobId]),
    rehearsal: (jobId: string) => (jobId === FIXTURE_JOB && fixture.current
      ? { onReplay: () => fixture.current?.replay(), note: t("리허설 · 숫자는 예시") }
      : undefined),
  };
}
