// @vitest-environment jsdom
/**
 * 첫 실행 갈림길 (시안 A · 12-09 대표 결정).
 *
 * 지키는 것: 그래픽카드가 없거나 8GB 이하인 PC 만 갈림길을 본다(12GB 이상 · 맥 · 집 PC 빌려 쓰기는 지금 흐름) ·
 * 길은 「무료 → 내 키 → 작은 모델」 순서 · 무료 동의 문장은 설정과 같은 글로 따로 보이고 **동의 단추 전에는 아무것도 켜지 않는다** ·
 * 받는 동안 줄은 무료를 켠 뒤에만 「받는 동안만」을 켠다 · 이 PC 모델 없이 밖의 모델로 일하면 마지막 줄이 그렇다고 적는다.
 */
import { act, type ReactElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { StartPaths, WarmFreeLine, cloudReason, useFreeStart, type CloudReason } from "./StartPaths";
import { readinessRows } from "./SetupWizard";
import type { ByokStatus, Recommendation, SetupApi } from "./setupApi";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const CONSENT = "무료 모델은 작업 글과 읽은 페이지·파일 내용을 외부 공급자로 보내며, 공급자가 이를 기록하고 학습에 쓸 수 있습니다. 로그인된 사이트 · 개인 · 회사 자료 작업에는 쓰지 마세요.";

const rec = (over: Partial<Recommendation>): Recommendation =>
  ({ mode: "local", model_key: null, num_ctx: null, reasons: [], warnings: [], ...over }) as Recommendation;

const OFF: ByokStatus = {
  enabled: false, version: 7, selection: null, recommendations: [{ id: "m", name: "M", input: "1", cached: "0", output: "1" }],
  free_models: [{ id: "kilo-auto/free", name: "무료 자동 · Kilo", provider: "kilo", needs_key: false }],
  free_chain: [], warm_bridge: false,
};

function fakeApi() {
  let status = OFF;
  const byokSet = vi.fn(async (body: Record<string, unknown>) => {
    status = "warm_bridge" in body ? { ...status, warm_bridge: Boolean(body.warm_bridge) }
      : { ...status, enabled: true, free_chain: (body.chain as ByokStatus["free_chain"]) ?? [] };
    return status;
  });
  return { api: { byokStatus: vi.fn(async () => status), byokSet } as unknown as SetupApi, byokSet };
}

let root: Root | null = null;
let host: HTMLElement;
afterEach(() => {
  act(() => root?.unmount());
  root = null;
  host?.remove();
});

async function mount(node: () => ReactElement) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  function Wrap() { return node(); }
  await act(async () => { root!.render(<Wrap />); });
  await act(async () => {});
}

function Paths({ api, reason, onSmall = () => {} }: { api: SetupApi; reason: CloudReason; onSmall?: () => void }) {
  const free = useFreeStart(api);
  return <StartPaths reason={reason} rec={rec({ mode: "no_gpu" })} free={free} localOpen={false} onSmall={onSmall} />;
}

function Warm({ api }: { api: SetupApi }) {
  return <WarmFreeLine free={useFreeStart(api)} />;
}

const button = (text: string) => [...host.querySelectorAll("button")].find((b) => b.textContent?.includes(text));

it("갈림길은 그래픽카드 없음 · 너무 작음 · 8GB 이하에서만 — 12GB 이상 · 맥의 작은 등급은 지금 흐름", () => {
  expect(cloudReason(rec({ mode: "no_gpu" }), false)).toBe("no_gpu");
  expect(cloudReason(rec({ mode: "too_small", tier_gb: 6 }), false)).toBe("too_small");
  expect(cloudReason(rec({ mode: "local", tier_gb: 6 }), false)).toBe("small_card");
  expect(cloudReason(rec({ mode: "local", tier_gb: 8 }), false)).toBe("small_card");
  expect(cloudReason(rec({ mode: "local", tier_gb: 12 }), false)).toBeNull();
  expect(cloudReason(rec({ mode: "local", tier_gb: 24 }), false)).toBeNull();
  expect(cloudReason(rec({ mode: "local", tier_gb: 8 }), true)).toBeNull();
  expect(cloudReason(rec({ mode: "local", tier_gb: null }), false)).toBeNull();
  expect(cloudReason(rec({ mode: "satellite" }), false)).toBeNull();
  expect(cloudReason(null, false)).toBeNull();
});

it("GPU가 없어도 로컬 시험을 열 수 있고 무료 선택은 동의 전까지 켜지 않는다", async () => {
  const { api, byokSet } = fakeApi();
  const onSmall = vi.fn();
  await mount(() => <Paths api={api} reason="no_gpu" onSmall={onSmall} />);
  expect(host.querySelector("h1")?.textContent).toBe("그래픽카드 없이 바로 시작합니다");
  expect(host.textContent).toContain("그래픽카드 없이 시스템 램으로 시험합니다");
  await act(async () => button("이 PC에서 Ollama 시험하기")!.click());
  expect(onSmall).toHaveBeenCalledTimes(1);
  expect(button("무료로 바로 시작")).toBeTruthy();
  expect(byokSet).not.toHaveBeenCalled();
});

it("작은 카드에서는 무료 → 내 키 → 작은 모델 순서로 보인다", async () => {
  const { api } = fakeApi();
  await mount(() => <Paths api={api} reason="small_card" />);
  const names = [...host.querySelectorAll(".start-name b")].map((b) => b.firstChild?.textContent);
  expect(names).toEqual(["무료로 바로 시작", "내 API 키로", "작은 모델을 이 PC 에"]);
});

it("무료 길을 눌러도 동의 단추 전에는 아무것도 켜지 않고, 동의 문장은 설정과 같은 글이다", async () => {
  const { api, byokSet } = fakeApi();
  await mount(() => <Paths api={api} reason="small_card" />);
  await act(async () => button("무료로 바로 시작")!.click());
  expect(host.querySelector(".start-consent p")?.textContent).toBe(CONSENT);
  expect(byokSet).not.toHaveBeenCalled();
  await act(async () => button("동의하고 시작")!.click());
  expect(byokSet).toHaveBeenCalledTimes(1);
  expect(byokSet).toHaveBeenCalledWith({ enabled: true, chain: ["kilo"], consent: true, version: 7, free_consent: true });
  expect(host.textContent).toContain("무료 모델로 일하는 중 · 무료 자동 · Kilo");
});

it("「다른 길 보기」는 켜지 않고 내 키 길로 넘어간다", async () => {
  const { api, byokSet } = fakeApi();
  await mount(() => <Paths api={api} reason="no_gpu" />);
  await act(async () => button("무료로 바로 시작")!.click());
  await act(async () => button("다른 길 보기")!.click());
  expect(byokSet).not.toHaveBeenCalled();
  expect(button("키 붙여 넣기")).toBeTruthy();
});

it("받는 동안 줄: 동의 전에는 안 켜고, 동의하면 무료를 켠 뒤에 「받는 동안만」을 켠다", async () => {
  const { api, byokSet } = fakeApi();
  await mount(() => <Warm api={api} />);
  await act(async () => button("받는 동안 무료로 먼저 쓰기")!.click());
  expect(host.querySelector(".start-consent p")?.textContent).toBe(CONSENT);
  expect(byokSet).not.toHaveBeenCalled();
  await act(async () => button("동의하고 받는 동안만 무료로")!.click());
  expect(byokSet.mock.calls.map((call) => call[0])).toEqual([
    { enabled: true, chain: ["kilo"], consent: true, version: 7, free_consent: true },
    { warm_bridge: true },
  ]);
  expect(host.textContent).toContain("내 PC 모델이 준비되는 동안만 무료 모델로 일하는 중");
});

it("이 PC 모델 없이 밖의 모델로 일하면 마지막 줄이 「됐음」으로 그렇게 적는다 — 이 PC 모델이 있으면 그것을 적는다", () => {
  expect(readinessRows({ modelName: "", modelCtx: 0, scan: null, cloud: "무료 자동 · Kilo" })[0]).toEqual(
    { id: "model", state: "done", text: "모델 · 무료 자동 · Kilo 로 일합니다 — 이 PC 모델은 아직 없습니다" });
  expect(readinessRows({ modelName: "M", modelCtx: 32768, scan: null, cloud: "무료 자동 · Kilo" })[0].text)
    .toBe("모델 · M · 창 32K 로 돌려 봤습니다");
  expect(readinessRows({ modelName: "", modelCtx: 0, scan: null })[0].state).toBe("todo");
});
