// @vitest-environment jsdom
/**
 * 머리의 모델 칩이 **실제로 일하는 모델**을 적는다 (2026-12-07 대표).
 * 「내 API 키로 빠르게」를 켜면 일은 클라우드 모델로 도는데 칩이 내 PC 모델 이름을 적던 거짓을 막는다.
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { setLangForTest } from "../i18n";
import type { ByokStatus, ModelPickerView, SetupApi } from "../setup/setupApi";
import { LocalModelPicker } from "./LocalModelPicker";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const VIEW: ModelPickerView = {
  role: "chat", current: "qwen4-35b-a3b", budget_gb: 23.5, satellite: false, pulls: {},
  models: [{ tag: "qwen4-35b-a3b", name: "qwen4-35b-a3b", vendor: "Alibaba", listed: true, installed: true, fits: true, size_gb: 23,
    num_ctx: 131072, vision: true, roles: ["chat", "code"], grade: { model: "x", measured: true, label: "실측", detail: "" }, current: true, blocked: "" }],
};

function status(extra: Partial<ByokStatus> = {}): ByokStatus {
  return {
    enabled: false, version: 1, selection: null, has_openrouter_key: false,
    recommendations: [{ id: "qwen/qwen4-35b-a3b", name: "Qwen4 35B-A3B", input: "0.06", cached: "0.003", output: "0.36" }],
    free_models: [{ id: "kilo-auto/free", name: "무료 자동 · Kilo", provider: "kilo", needs_key: false }],
    ...extra,
  };
}
const free = () => status({ enabled: true, selection: { endpoint: "https://api.kilo.ai", model: "kilo-auto/free", custom: false } });
const paid = () => status({ enabled: true, selection: { endpoint: "https://openrouter.ai/api/v1/chat/completions", model: "qwen/qwen4-35b-a3b", custom: false } });

let root: Root;
let host: HTMLDivElement;
let current: ByokStatus;
let api: SetupApi;
let opened: number;

const chip = () => host.querySelector<HTMLButtonElement>(".pilot-model-trigger")!;
// 바뀌는 0.3초 동안은 옛 얼굴(aria-hidden)이 겹쳐 남는다 — 지금 얼굴만 본다.
const face = () => chip().querySelector(".chip-face-now")!;
async function show() {
  await act(async () => {
    root.render(<LocalModelPicker api={api} role="chat" label="qwen4-35b-a3b" context="맥락" onOpenSettings={() => { opened += 1; }} />);
  });
}

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  current = status();
  opened = 0;
  api = {
    modelPicker: vi.fn(async () => VIEW),
    contextStatus: vi.fn(async () => ({ chat_model: "qwen4-35b-a3b", num_ctx: 131072, ceilings: {}, measuring: false, live: null, global: { value: "", ours: false }, watch: { state: "steady" } })),
    byokStatus: vi.fn(async () => current),
  } as unknown as SetupApi;
});
afterEach(async () => { await act(async () => root.unmount()); host.remove(); setLangForTest("ko"); });

it("API 모델이 꺼져 있으면 칩은 지금까지처럼 내 PC 모델 이름이다", async () => {
  await show();
  expect(chip().textContent).toContain("qwen4-35b-a3b");
  expect(chip().querySelector(".chip-cloud-mark")).toBeNull();
  expect(chip().className).not.toContain("is-cloud");
  expect(chip().title).toBe("맥락");
});

it("무료 모델이 켜져 있으면 칩은 그 이름 + 구름 표시이고, 설명은 기록 · 학습 가능성을 말한다", async () => {
  current = free();
  await show();
  expect(chip().textContent).toContain("무료 자동 · Kilo");
  expect(face().textContent).not.toContain("qwen4");
  expect(chip().querySelector(".chip-cloud-mark")).not.toBeNull();
  expect(chip().title).toContain("클라우드 모델로 돕니다");
  expect(chip().title).toContain("학습할 수 있습니다");
});

it("유료 추천 모델은 이름 + 공급자 꼬리표, 설명에 무료 경고는 없다", async () => {
  current = paid();
  await show();
  expect(chip().textContent).toContain("Qwen4 35B-A3B");
  expect(chip().textContent).toContain("OpenRouter");
  expect(chip().title).toContain("이 API 모델로 돕니다");
  expect(chip().title).not.toContain("학습");
});

it("직접 넣은 주소는 모델 아이디 그대로 + API 꼬리표", async () => {
  current = status({ enabled: true, selection: { endpoint: "https://llm.example.com/v1/chat/completions", model: "my-model-1", custom: true } });
  await show();
  expect(chip().textContent).toContain("my-model-1");
  expect(chip().textContent).toContain("API");
});

it("설정에서 켜고 끄면(model-changed) 칩이 다시 읽어 바뀐다", async () => {
  await show();
  expect(chip().textContent).toContain("qwen4-35b-a3b");
  current = free();
  await act(async () => { window.dispatchEvent(new Event("ontelic:model-changed")); });
  expect(chip().textContent).toContain("무료 자동 · Kilo");
  current = status();
  await act(async () => { window.dispatchEvent(new Event("ontelic:model-changed")); });
  expect(face().textContent).toContain("qwen4-35b-a3b");
  expect(face().querySelector(".chip-cloud-mark")).toBeNull();
});

it("누르면 팝업 맨 위에 클라우드 안내와 설정 열기 단추가 있다 · 꺼져 있으면 없다", async () => {
  await show();
  await act(async () => chip().click());
  expect(host.querySelector(".chip-cloud-note")).toBeNull();
  await act(async () => chip().click());
  current = free();
  await act(async () => { window.dispatchEvent(new Event("ontelic:model-changed")); });
  await act(async () => chip().click());
  const note = host.querySelector(".chip-cloud-note")!;
  expect(note.textContent).toContain("클라우드 모델로 일합니다");
  await act(async () => note.querySelector("button")!.click());
  expect(opened).toBe(1);
});

it("영어 화면에는 한글이 하나도 없다(칩 · 설명 · 안내)", async () => {
  setLangForTest("en");
  current = free();
  await show();
  expect(chip().textContent).toContain("Free auto · Kilo");
  expect(chip().title).toContain("cloud model");
  await act(async () => chip().click());
  expect(host.querySelector(".chip-cloud-note")).not.toBeNull();
  expect(chip().textContent).not.toMatch(/[가-힣]/);
  expect(chip().title).not.toMatch(/[가-힣]/);
  expect(host.querySelector(".chip-cloud-note")!.textContent).not.toMatch(/[가-힣]/);
});

