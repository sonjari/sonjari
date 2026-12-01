/**
 * 그림 무대 리허설(개발 모드 전용 · `?mode=workspace&genImageFixture=develop` · 대기 무대는 `=idle`) — 백엔드 없이 진짜 앱 안에서 무대를 본다 (2026-11-26).
 *
 * 백엔드 `genimage_stage` 알림과 **같은 모양**을 흘린다(`applyGenImageEvent` 가 그대로 먹는다).
 * 그림은 손자리 실행기(sd-cli 5dcfa79 · FLUX.2 klein 4B Q8 · 3060 · 씨앗 7)로 실제로 구운 여우 한 판이다:
 * 중간 그림 넷은 그때 엔진이 걸음마다 내준 `--preview proj` 파일 그대로(128px), 완성 그림은 1024² 를 768² jpg 로 줄인 것.
 * **걸음 사이 초 · 지난 초는 보기용 예시다(재지 않음)** — 화면에도 「숫자는 예시」로 적는다.
 */
import step0 from "./devFixtures/genimage_fox_step_000.png";
import step1 from "./devFixtures/genimage_fox_step_001.png";
import step2 from "./devFixtures/genimage_fox_step_002.png";
import step3 from "./devFixtures/genimage_fox_step_003.png";
import finalImage from "./devFixtures/genimage_fox_final.jpg";

export const GEN_IMAGE_FIXTURE_JOB = "fixture-genimage";
const GEN_ID = "img_20261126_164600_7";
const FILES: Record<string, string> = {
  "step_000.png": step0, "step_001.png": step1, "step_002.png": step2, "step_003.png": step3, "fox_s7.png": finalImage,
};
const TOTAL = 4;
const LOAD_SEC = 3.6;   // 보기용 — 모델 올리기 · 글 읽기 자리
const STEP_SEC = 2.0;   // 보기용 — 실제 걸음 시간이 아니다

/** 리허설 판 폴더의 파일 → 주소(백엔드 `genImageFile` 자리). */
export function genImageFixtureFile(_genId: string, name: string): Promise<string> {
  const url = FILES[name];
  return url ? Promise.resolve(url) : Promise.reject(new Error("fixture_file_missing"));
}

export function playGenImageFixture(emit: (payload: Record<string, unknown>) => void): { stop: () => void; replay: () => void } {
  let timers: number[] = [];
  const clear = () => { timers.forEach((t) => window.clearTimeout(t)); timers = []; };
  const base = {
    job_id: GEN_IMAGE_FIXTURE_JOB, gen_id: GEN_ID, prompt: "a small red fox sitting in a snowy forest at dusk, warm lantern light",
    total: TOTAL, width: 1024, height: 1024, seed: 7, model: "FLUX.2 klein 4B", preview_on: true,
  };
  const at = (sec: number, payload: Record<string, unknown>) => {
    timers.push(window.setTimeout(() => emit({ ...base, sec, ...payload }), sec * 1000));
  };
  const replay = () => {
    clear();
    emit({ ...base, state: "loading", step: 0, sec: 0 });
    for (let i = 1; i <= TOTAL; i += 1) {
      at(LOAD_SEC + i * STEP_SEC, { state: "drawing", step: i, preview: `step_${String(i - 1).padStart(3, "0")}.png` });
    }
    at(LOAD_SEC + TOTAL * STEP_SEC + 0.9, { state: "done", step: TOTAL, preview: "step_003.png", image: "fox_s7.png" });
  };
  replay();
  return { stop: clear, replay };
}
