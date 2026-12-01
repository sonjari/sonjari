/**
 * 그림 무대의 상태 — 백엔드 `genimage_stage` 알림을 판(job)마다 하나로 모은다 (2026-11-26 대표 「현상으로 가자 · 실제 그림이랑 연결」).
 *
 * 알림 모양(백엔드 `genimage/runner.py` · 설계 docs/설계_그림무대_현상_2026-11-26.ko.md §2):
 *   { job_id, gen_id, state: loading|drawing|done|failed, prompt, step, total, sec, width, height, seed, model,
 *     preview?(판 폴더 안 파일 이름), image?(완성 그림 이름), preview_on, error? }
 * - 중간 그림(preview)은 엔진이 그 걸음에 실제로 내준 그림이다(`--preview proj`). 없으면(preview_on=false) 흉내 내지 않는다.
 * - 남은 시간은 만들지 않는다 — 지난 초만.
 * - `idle` 은 화면에만 있는 상태다: + 「그림」으로 연 대기 무대(설명 · 크기 · 참고 사진 · 그리기).
 */
export type GenImagePhase = "idle" | "loading" | "drawing" | "done" | "failed";
export type GenImageShape = "square" | "wide" | "tall";

/** 대기 무대의 크기 셋 — 백엔드 `genimage_tools.SHAPES`(→ `commands.SIZES` · `WIDE_SIZES`) 와 같은 값. */
export const GEN_IMAGE_SHAPES: Record<GenImageShape, { width: number; height: number }> = {
  square: { width: 1024, height: 1024 },
  wide: { width: 1664, height: 960 },
  tall: { width: 960, height: 1664 },
};

export type GenImageView = {
  phase: GenImagePhase;
  genId?: string;
  prompt: string;
  step: number;
  total: number;
  /** 본체가 잰 지난 초(마지막 알림 때). 화면은 그 뒤로 `at` 부터 흐른 만큼만 더해 보인다. */
  sec: number;
  /** 마지막 알림을 받은 화면 시각(ms) — 흐르는 초를 그리는 기준. */
  at: number;
  width: number;
  height: number;
  model: string;
  seed?: number;
  preview?: string;
  image?: string;
  /** 이 판이 걸음마다 중간 그림을 받나. 거짓이면 그림 칸은 어둡게 숨 쉬다가 끝 그림만 짧게 떠오른다. */
  previewOn: boolean;
  error?: string;
  /** 대기 무대에서 고른 크기(다음 그리기에 그대로 쓴다). */
  shape: GenImageShape;
};

export function idleGenImage(shape: GenImageShape = "square", prompt = ""): GenImageView {
  const { width, height } = GEN_IMAGE_SHAPES[shape];
  return { phase: "idle", prompt, step: 0, total: 4, sec: 0, at: Date.now(), width, height, model: "", previewOn: true, shape };
}

function shapeOf(width: number, height: number): GenImageShape {
  return width === height ? "square" : width > height ? "wide" : "tall";
}

const PHASES = new Set(["loading", "drawing", "done", "failed"]);

/** 알림 하나를 그 판의 상태에 붙인다. 모르는 모양이면 null(무대를 바꾸지 않는다). */
export function applyGenImageEvent(prev: GenImageView | undefined, payload: Record<string, unknown>, now = Date.now()): GenImageView | null {
  const state = String(payload.state ?? "");
  if (!PHASES.has(state)) return null;
  const phase = state as GenImagePhase;
  const genId = typeof payload.gen_id === "string" && payload.gen_id ? payload.gen_id : prev?.genId;
  // 새 그림 판이면(다시 그리기 · 다음 그림) 앞 판의 그림 · 걸음을 들고 가지 않는다.
  const fresh = !prev || prev.phase === "idle" || (genId !== undefined && genId !== prev.genId);
  const base: GenImageView = fresh ? { ...idleGenImage(prev?.shape, prev?.prompt), genId } : prev!;
  const num = (key: string, fallback: number) => {
    const value = Number(payload[key]);
    return Number.isFinite(value) ? value : fallback;
  };
  const width = num("width", base.width);
  const height = num("height", base.height);
  let step = num("step", base.step);
  // 같은 판 안에서 걸음은 뒤로 가지 않는다(늦게 온 알림) — 단, 미리보기 없이 다시 굽는 「loading」은 0 부터다.
  if (!fresh && phase !== "loading" && step < base.step) step = base.step;
  return {
    ...base,
    phase,
    genId,
    prompt: typeof payload.prompt === "string" ? payload.prompt : base.prompt,
    step,
    total: num("total", base.total) || 4,
    sec: num("sec", base.sec),
    at: now,
    width,
    height,
    shape: shapeOf(width, height),
    model: typeof payload.model === "string" ? payload.model : base.model,
    seed: payload.seed === undefined ? base.seed : num("seed", base.seed ?? 0),
    preview: phase === "loading" ? undefined : typeof payload.preview === "string" ? payload.preview : base.preview,
    image: typeof payload.image === "string" ? payload.image : phase === "done" ? base.image : undefined,
    previewOn: payload.preview_on === undefined ? base.previewOn : Boolean(payload.preview_on),
    error: phase === "failed" ? String(payload.error ?? "") : undefined,
  };
}

/** 지금 그리는 중인가(입력 잠금 · 무대 펴기 판단). */
export function genImageWorking(view: GenImageView | undefined): boolean {
  return Boolean(view && (view.phase === "loading" || view.phase === "drawing"));
}
