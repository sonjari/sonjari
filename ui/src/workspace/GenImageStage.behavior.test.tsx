// @vitest-environment jsdom
/**
 * 그림 무대 「현상」(2026-11-26) — 알림 모양 그대로 먹는가 · 중간 그림은 엔진이 준 것만 · 없으면 흉내 내지 않음 · 단추 · 대기 무대.
 * 설계 docs/설계_그림무대_현상_2026-11-26.ko.md
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GenImageStage } from "./GenImageStage";
import { applyGenImageEvent, idleGenImage, type GenImageView } from "./genImageState";

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  // jsdom 에는 blob 주소가 없다 — 참고 사진 작은 그림용.
  let n = 0;
  URL.createObjectURL = vi.fn(() => `blob:thumb-${(n += 1)}`);
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

const base = { job_id: "j1", gen_id: "img_20261126_170000_7", prompt: "a fox", total: 4, width: 1024, height: 1024, seed: 7, model: "FLUX.2 klein 4B", preview_on: true };

function feed(...rows: Record<string, unknown>[]): GenImageView {
  let view: GenImageView | undefined;
  for (const row of rows) view = applyGenImageEvent(view, { ...base, ...row }, 1000) ?? view;
  return view!;
}

describe("applyGenImageEvent — 백엔드 알림 모양", () => {
  it("loading → drawing(걸음마다 중간 그림) → done", () => {
    const view = feed({ state: "loading", step: 0, sec: 0 }, { state: "drawing", step: 1, preview: "step_000.png", sec: 4 },
      { state: "drawing", step: 2, preview: "step_001.png", sec: 6 }, { state: "done", step: 4, image: "fox_s7.png", sec: 12.1 });
    expect(view).toMatchObject({ phase: "done", step: 4, total: 4, preview: "step_001.png", image: "fox_s7.png", sec: 12.1, genId: base.gen_id });
  });

  it("늦게 온 걸음은 뒤로 가지 않는다 · 모르는 상태는 버린다", () => {
    const view = feed({ state: "drawing", step: 3, preview: "step_002.png" }, { state: "drawing", step: 2, preview: "step_001.png" });
    expect(view.step).toBe(3);
    expect(applyGenImageEvent(view, { ...base, state: "queued" })).toBeNull();
  });

  it("새 그림 판(다시 그리기)이면 앞 판의 그림을 들고 가지 않는다", () => {
    const first = feed({ state: "done", step: 4, image: "fox_s7.png" });
    const next = applyGenImageEvent(first, { ...base, gen_id: "img_20261126_170100_9", state: "loading", step: 0 })!;
    expect(next).toMatchObject({ phase: "loading", step: 0, genId: "img_20261126_170100_9" });
    expect(next.image).toBeUndefined();
    expect(next.preview).toBeUndefined();
    // 「loading」을 놓치고 다음 판의 첫 걸음부터 받아도 앞 판의 걸음 · 그림을 잇지 않는다.
    const missed = applyGenImageEvent(first, { ...base, gen_id: "img_20261126_170200_3", state: "drawing", step: 1, preview: "step_000.png" })!;
    expect(missed).toMatchObject({ phase: "drawing", step: 1, preview: "step_000.png" });
    expect(missed.image).toBeUndefined();
  });

  it("미리보기 없이 다시 굽는 판(옛 실행기)은 걸음 0 · 미리보기 꺼짐으로 돌아간다", () => {
    const view = feed({ state: "drawing", step: 1, preview: "step_000.png" }, { state: "loading", step: 0, preview_on: false });
    expect(view).toMatchObject({ phase: "loading", step: 0, previewOn: false });
    expect(view.preview).toBeUndefined();
  });

  it("가로 그림 크기를 그대로 받아 크기 칸을 고른다", () => {
    expect(feed({ state: "loading", width: 1664, height: 960 }).shape).toBe("wide");
  });
});

async function render(view: GenImageView, props: Partial<Parameters<typeof GenImageStage>[0]> = {}) {
  await act(async () => { root.render(<GenImageStage view={view} {...props} />); });
  await act(async () => { await Promise.resolve(); });
}

describe("현상 무대", () => {
  it("중간 그림은 엔진이 준 파일만 그 판 번호로 받아 띄운다", async () => {
    const load = vi.fn(async (genId: string, name: string) => `blob:${genId}/${name}`);
    await render(feed({ state: "drawing", step: 2, preview: "step_001.png", sec: 6 }), { load });
    expect(load).toHaveBeenCalledWith(base.gen_id, "step_001.png");
    expect(host.querySelector<HTMLImageElement>(".gis-preview")!.src).toContain("step_001.png");
    expect(host.querySelector(".gis-final")).toBeNull();
    expect(host.querySelector(".gis-frame--wait")).toBeNull();
    expect(host.textContent).toContain("걸음 2/4");
    expect(host.textContent).toContain("1024×1024");
  });

  it("미리보기 없는 판은 그림을 흉내 내지 않는다 — 어둡게 숨 쉬다가 끝 그림만", async () => {
    const load = vi.fn(async (_g: string, name: string) => `blob:${name}`);
    await render(feed({ state: "drawing", step: 2, preview_on: false, preview: "step_001.png" }), { load });
    expect(load).not.toHaveBeenCalled();
    expect(host.querySelector(".gis-preview")).toBeNull();
    expect(host.querySelector(".gis-frame--wait")).not.toBeNull();
    await render(feed({ state: "done", step: 4, preview_on: false, image: "fox_s7.png" }), { load });
    expect(load).toHaveBeenCalledWith(base.gen_id, "fox_s7.png");
    expect(host.querySelector(".gis-final")).not.toBeNull();
  });

  it("다 그리면 단추 셋 · 누르면 그 일을 부른다", async () => {
    const actions = { onDownload: vi.fn(), onReveal: vi.fn(), onRedo: vi.fn() };
    await render(feed({ state: "done", step: 4, image: "fox_s7.png" }), { load: async () => "blob:x", actions });
    const buttons = [...host.querySelectorAll<HTMLButtonElement>(".gis-act")];
    expect(buttons.map((b) => b.textContent)).toEqual(["내려받기", "폴더에서 보기", "다시 그리기"]);
    buttons.forEach((b) => act(() => b.click()));
    expect(actions.onDownload).toHaveBeenCalled();
    expect(actions.onReveal).toHaveBeenCalled();
    expect(actions.onRedo).toHaveBeenCalled();
  });

  it("그리는 중에는 단추가 없다 · 실패하면 다시 그리기만", async () => {
    const actions = { onDownload: vi.fn(), onReveal: vi.fn(), onRedo: vi.fn() };
    await render(feed({ state: "drawing", step: 1 }), { actions });
    expect(host.querySelector(".gis-acts")).toBeNull();
    await render(feed({ state: "failed", error: "sd_cli_failed: 종료 1" }), { actions });
    expect([...host.querySelectorAll(".gis-act")].map((b) => b.textContent)).toEqual(["다시 그리기"]);
    expect(host.querySelector(".gis-line")).toBeNull();
  });
});

describe("대기 무대", () => {
  it("설명을 적어야 그리기가 눌린다 · 크기 · 참고 사진이 같이 간다", async () => {
    const onDraw = vi.fn();
    const onShape = vi.fn();
    await render(idleGenImage("wide"), { onDraw, onShape });
    const draw = host.querySelector<HTMLButtonElement>(".gis-draw")!;
    expect(draw.disabled).toBe(true);
    expect(host.textContent).toContain("1664×960");
    const area = host.querySelector<HTMLTextAreaElement>(".gis-input")!;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
      setter.call(area, "  등대  ");
      area.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const input = host.querySelector<HTMLInputElement>("input[type=file]")!;
    const good = new File(["x"], "a.png", { type: "image/png" });
    const bad = new File(["x"], "a.gif", { type: "image/gif" });
    await act(async () => {
      Object.defineProperty(input, "files", { value: [good, bad], configurable: true });
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(host.querySelectorAll(".gis-ref").length).toBe(1);
    expect(host.querySelector(".gis-notice")?.textContent).toContain("PNG");
    await act(async () => { host.querySelector<HTMLButtonElement>(".gis-draw")!.click(); });
    expect(onDraw).toHaveBeenCalledWith({ prompt: "등대", shape: "wide", refs: [good] });
    const tall = [...host.querySelectorAll<HTMLButtonElement>(".gis-shape")].find((b) => b.textContent === "세로")!;
    await act(async () => { tall.click(); });
    expect(onShape).toHaveBeenCalledWith("tall");
  });

  it("참고 사진은 세 장까지", async () => {
    await render(idleGenImage(), { onDraw: vi.fn() });
    const input = host.querySelector<HTMLInputElement>("input[type=file]")!;
    const files = [1, 2, 3, 4].map((n) => new File(["x"], `${n}.png`, { type: "image/png" }));
    await act(async () => {
      Object.defineProperty(input, "files", { value: files, configurable: true });
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(host.querySelectorAll(".gis-ref").length).toBe(3);
    expect(host.querySelector(".gis-ref-add")).toBeNull();
  });
});
