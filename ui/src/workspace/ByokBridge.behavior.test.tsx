// @vitest-environment jsdom
// 세 칸 저울(12-07 대표 「수평계처럼」 · 0.4.64): 내 PC만(무료 꺼짐) · 자동(데우는 동안만 무료 = warm_bridge) · 무료 우선(늘 무료).
// 가운데 · 오른쪽은 무료 동의가 저장돼 켜진 사람만 — 저울은 동의를 대신 보내지 않는다(저장 요청은 enabled:false 또는 { warm_bridge } 하나).
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { setLangForTest } from "../i18n";
import type { ByokStatus, SetupApi } from "../setup/setupApi";
import { ByokSection, byokNotice } from "./ByokSection";
import { byokActiveFrom } from "./useByokActive";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
afterEach(() => setLangForTest("ko"));

const status = (extra: object = {}) => ({
  enabled: false, version: 1, selection: null,
  recommendations: [{ id: "qwen/qwen4-35b-a3b", name: "Qwen4 35B-A3B", input: "0.06", cached: "0.003", output: "0.36" }],
  free_models: [{ id: "kilo-auto/free", name: "무료 자동 · Kilo", provider: "kilo", needs_key: false }],
  has_openrouter_key: false, free_chain: [], free_cooldowns: { kilo: null, openrouter: null }, openrouter_key_info: null,
  warm_bridge: false, ...extra,
}) as unknown as ByokStatus;
const freeOn = (extra: object = {}) => status({
  enabled: true, free_chain: ["kilo"], selection: { endpoint: "https://ai-gateway.kilo.ai/api/gateway/chat/completions", model: "kilo-auto/free", custom: false }, ...extra });

async function mount(api: object) {
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(<ByokSection api={api as unknown as SetupApi} />));
  const slider = () => host.querySelector<HTMLElement>('[role="slider"]');
  const stop = (name: string) => [...host.querySelectorAll<HTMLButtonElement>(".byok-stop")].find((b) => b.textContent?.startsWith(name))!;
  const press = (name: string) => act(async () => stop(name).click());
  return { host, slider, stop, press, close: () => act(async () => root.unmount()) };
}

it("is hidden when the backend is too old to know the switch", async () => {
  const old = { ...freeOn() } as Record<string, unknown>;
  delete old.warm_bridge;
  const { slider, close } = await mount({ byokStatus: vi.fn(async () => old), byokTest: vi.fn(), byokSet: vi.fn() });
  expect(slider()).toBeNull();
  await close();
});

it("without free consent it sits on 'my PC only', the other two are locked with a reason, and nothing is saved", async () => {
  const api = { byokStatus: vi.fn(async () => status()), byokTest: vi.fn(), byokSet: vi.fn() };
  const { host, slider, stop, press, close } = await mount(api);
  expect(slider()!.getAttribute("aria-valuenow")).toBe("0");
  expect(stop("자동").disabled).toBe(true);
  expect(stop("무료 우선").disabled).toBe(true);
  expect(host.textContent).toContain("무료 모델을 먼저 켜야");
  await press("자동");
  await act(async () => slider()!.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })));
  expect(api.byokSet).not.toHaveBeenCalled();
  await close();
});

it("free on and bridge off reads 'free first'; moving to 'auto' sends only the switch — never consent or a chain", async () => {
  let state = freeOn();
  const api = { byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (_body: object) => { state = freeOn({ warm_bridge: true }); return state; }) };
  const { host, slider, press, close } = await mount(api);
  expect(slider()!.getAttribute("aria-valuenow")).toBe("2");
  expect(host.textContent).toContain("무료 모델로 일하는 중");
  expect(host.textContent).toContain("원래 폴더의 코드를 바로 고치는 일은 저울과 상관없이 늘 이 PC 모델로");
  await press("자동");
  expect(api.byokSet).toHaveBeenCalledTimes(1);
  expect(api.byokSet).toHaveBeenCalledWith({ warm_bridge: true });
  const sent = api.byokSet.mock.calls[0][0];
  expect(sent).not.toHaveProperty("consent");
  expect(sent).not.toHaveProperty("free_consent");
  expect(sent).not.toHaveProperty("enabled");
  expect(slider()!.getAttribute("aria-valuenow")).toBe("1");
  expect(host.textContent).toContain("내 PC 모델이 준비되는 동안만 무료 모델로 일하는 중");
  await close();
});

it("'auto' → 'free first' sends false; 'my PC only' turns the free model off", async () => {
  let state = freeOn({ warm_bridge: true });
  const api = { byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (body: { enabled?: boolean; warm_bridge?: boolean }) => {
      state = body.enabled === false ? status() : freeOn({ warm_bridge: body.warm_bridge }); return state; }) };
  const { slider, press, close } = await mount(api);
  expect(slider()!.getAttribute("aria-valuenow")).toBe("1");
  await press("무료 우선");
  expect(api.byokSet).toHaveBeenLastCalledWith({ warm_bridge: false });
  expect(slider()!.getAttribute("aria-valuenow")).toBe("2");
  await press("내 PC만");
  expect(api.byokSet).toHaveBeenLastCalledWith({ enabled: false });
  expect(slider()!.getAttribute("aria-valuenow")).toBe("0");
  await close();
});

it("arrow keys move one stop at a time", async () => {
  let state = freeOn({ warm_bridge: true });
  const api = { byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (body: { warm_bridge?: boolean }) => { state = freeOn({ warm_bridge: body.warm_bridge }); return state; }) };
  const { slider, close } = await mount(api);
  await act(async () => slider()!.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })));
  expect(api.byokSet).toHaveBeenLastCalledWith({ warm_bridge: false });
  await close();
});

// 12-09 나래 「막대기를 끌어당기니 안 된다」 — 끌어서 놓은 곳에서 가장 가까운 칸으로 · 막대 아무 곳 누르기도 같게.
function drag(host: HTMLElement, from: number, to: number) {
  const vial = host.querySelector<HTMLElement>(".byok-vial")!;
  vial.getBoundingClientRect = () => ({ left: 0, width: 400, top: 0, height: 40, right: 400, bottom: 40, x: 0, y: 0, toJSON() {} });
  const fire = (type: string, x: number) => vial.dispatchEvent(new MouseEvent(type, { clientX: x, bubbles: true }));
  return act(async () => { fire("pointerdown", from); fire("pointermove", (from + to) / 2); fire("pointermove", to); fire("pointerup", to); });
}

it("dragging the bubble and letting go snaps to the nearest stop", async () => {
  let state = freeOn();
  const api = { byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (body: { enabled?: boolean; warm_bridge?: boolean }) => {
      state = body.enabled === false ? status() : freeOn({ warm_bridge: body.warm_bridge }); return state; }) };
  const { host, slider, close } = await mount(api);
  expect(slider()!.getAttribute("aria-valuenow")).toBe("2");
  await drag(host, 372, 215);  // 오른쪽 끝 → 가운데 조금 오른쪽에서 놓음
  expect(api.byokSet).toHaveBeenLastCalledWith({ warm_bridge: true });
  expect(slider()!.getAttribute("aria-valuenow")).toBe("1");
  await drag(host, 30, 30);  // 막대 왼쪽 누르기
  expect(api.byokSet).toHaveBeenLastCalledWith({ enabled: false });
  expect(slider()!.getAttribute("aria-valuenow")).toBe("0");
  await close();
});

it("without free consent dragging right stays on 'my PC only' and saves nothing", async () => {
  const api = { byokStatus: vi.fn(async () => status()), byokTest: vi.fn(), byokSet: vi.fn() };
  const { host, slider, close } = await mount(api);
  await drag(host, 30, 390);
  expect(api.byokSet).not.toHaveBeenCalled();
  expect(slider()!.getAttribute("aria-valuenow")).toBe("0");
  await close();
});

it("a refused save shows the error and leaves the bubble where it was", async () => {
  const api = { byokStatus: vi.fn(async () => freeOn()), byokTest: vi.fn(),
    byokSet: vi.fn(async () => { throw new Error('400 {"detail":"free_consent_required"}'); }) };
  const { host, slider, press, close } = await mount(api);
  await press("자동");
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("무료 모델 안내에 동의해 주세요");
  expect(slider()!.getAttribute("aria-valuenow")).toBe("2");
  await close();
});

it("the header model chip names the PC model, not the free one, while only the bridge is on", () => {
  expect(byokActiveFrom(freeOn()).on).toBe(true);
  expect(byokActiveFrom(freeOn({ warm_bridge: true })).on).toBe(false);
});

it("explains the fallback notice in plain Korean", () => {
  expect(byokNotice("bridge_not_enabled")).toContain("무료로 메우는 설정이 꺼져 있어");
});

it("English has no Korean on any position", async () => {
  setLangForTest("en");
  for (const state of [status(), freeOn(), freeOn({ warm_bridge: true })]) {
    const { host, slider, close } = await mount({ byokStatus: vi.fn(async () => state), byokTest: vi.fn(), byokSet: vi.fn() });
    expect(slider()).not.toBeNull();
    expect(host.textContent).not.toMatch(/[가-힣]/);
    await close();
  }
  expect(byokNotice("bridge_not_enabled")).not.toMatch(/[가-힣]/);
});
