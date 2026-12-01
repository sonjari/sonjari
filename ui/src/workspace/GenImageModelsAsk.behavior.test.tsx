// @vitest-environment jsdom
/**
 * 그림 모델 받기 — 채팅 안 승인 카드(2026-11-26 밤 대표 「그리기 시작 전에 확인해, 떠 있는 창이 아니라 채팅 본문 안에 받을까요 카드」).
 *
 * - 백엔드가 모델이 없을 때 `gen_image` 를 L2 로 올려 kind "genimage_models" 칸을 붙인다 — 이 카드가 그것을 그린다.
 * - 줄마다 크기 · 라이선스 · 받는 자리 · 남은 자리. 누른 것이 동의(받기 → 승인 · 나중에 → 거절).
 * - 자리가 모자라면 받기 단추를 막는다. 일반 승인 카드(날것 인자)로 떨어지지 않는다(`isGenImageModelsAsk`).
 */
import { createRef, act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GenImageModelsAskCard, isGenImageModelsAsk } from "./DecisionCards";
import type { Approval } from "../types";

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

const ask = (over: Partial<NonNullable<Approval["target"]>> = {}): Approval => ({
  nonce: "g1",
  job_id: "job-1",
  tool_name: "gen_image",
  arguments: { prompt: "a fresh morning lake" },
  target: {
    kind: "genimage_models",
    rows: [
      { id: "klein-4b-q8", size: 4300629440, license: "Apache-2.0(원본)", license_url: "https://huggingface.co/x", state: "missing" },
      { id: "klein-text-q8", size: 4280405792, license: "Apache-2.0", license_url: "https://huggingface.co/y", state: "missing" },
      { id: "sdcpp-cuda-win", size: 412309812, license: "MIT", license_url: "https://github.com/z", state: "ready", configured: true },
    ],
    download_bytes: 8_581_035_232, disk_needed_bytes: 9_000_000_000, disk_free_bytes: 500_000_000_000, disk_ok: true,
    place: "D:\\SonjariPacks", why: "a fresh morning lake",
    ...over,
  },
});

const button = (label: string) =>
  [...container.querySelectorAll("button")].find((el) => el.textContent?.includes(label)) as HTMLButtonElement;

it("받을 줄 · 크기 · 라이선스 · 받는 자리를 보이고 이미 있는 줄은 받지 않는다고 말한다", () => {
  const onDecide = vi.fn();
  act(() => root.render(<GenImageModelsAskCard approval={ask()} busy={false} cardRef={createRef()} onDecide={onDecide} />));
  const text = container.textContent || "";
  expect(text).toContain("그림 모델이 아직 없습니다 — 받을까요?");
  expect(text).toContain("그림 모델 FLUX.2 klein 4B");
  expect(text).toContain("글 읽기 모델 Qwen3-4B");
  expect(text).not.toContain("실행기(stable-diffusion.cpp)");     // 이미 있는 줄은 받을 목록에 없다
  expect(text).toContain("이미 있는 것 1개는 받지 않습니다");
  expect(text).toContain("D:\\SonjariPacks");
  expect(text).not.toContain("{\"prompt\"");                      // 날것 인자를 보이지 않는다
  expect(container.querySelectorAll("a.pm-license").length).toBe(2);
});

it("받기는 승인 · 나중에는 거절", () => {
  const onDecide = vi.fn();
  act(() => root.render(<GenImageModelsAskCard approval={ask()} busy={false} cardRef={createRef()} onDecide={onDecide} />));
  act(() => button("받기").click());
  act(() => button("나중에").click());
  expect(onDecide.mock.calls).toEqual([[true], [false]]);
});

it("자리가 모자라면 받기를 막고 까닭을 말한다", () => {
  const onDecide = vi.fn();
  act(() => root.render(<GenImageModelsAskCard approval={ask({ disk_ok: false, disk_free_bytes: 1_000_000_000 })} busy={false}
    cardRef={createRef()} onDecide={onDecide} />));
  expect(button("받기").disabled).toBe(true);
  expect(container.textContent).toContain("자리가 모자랍니다");
});

it("그림 받기 카드만 이 카드로 — 다른 승인(일반 · 팩 켜기 · 모델이 있는 gen_image)은 아니다", () => {
  expect(isGenImageModelsAsk(ask())).toBe(true);
  expect(isGenImageModelsAsk({ ...ask(), target: undefined })).toBe(false);          // 모델이 있으면 칸이 비어 일반 카드
  expect(isGenImageModelsAsk({ ...ask(), target: { kind: "pack_enable" } })).toBe(false);
  expect(isGenImageModelsAsk(null)).toBe(false);
});
