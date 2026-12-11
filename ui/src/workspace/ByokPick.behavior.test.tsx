// @vitest-environment jsdom
// 12-08 하이브리드 「긴 페이지는 무료 모델이 필요한 부분만 골라 주기」 — 저울 밑 한 줄. 저울이 「자동」일 때만 보이고(12-09),
// 누르면 그 스위치 하나만 보낸다(동의 · 무료 켜기는 대신 보내지 않는다). 옛 백엔드(칸 없음)에는 안 보인다.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { setLangForTest } from "../i18n";
import type { ByokStatus, SetupApi } from "../setup/setupApi";
import { ByokSection } from "./ByokSection";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
afterEach(() => setLangForTest("ko"));

const status = (extra: object = {}) => ({
  enabled: false, version: 1, selection: null, recommendations: [],
  free_models: [{ id: "kilo-auto/free", name: "무료 자동 · Kilo", provider: "kilo", needs_key: false }],
  has_openrouter_key: false, free_chain: [], free_cooldowns: { kilo: null, openrouter: null }, openrouter_key_info: null,
  warm_bridge: false, section_helper: false, ...extra,
}) as unknown as ByokStatus;
const freeFirst = (extra: object = {}) => status({
  enabled: true, free_chain: ["kilo"], selection: { endpoint: "https://ai-gateway.kilo.ai/api/gateway/chat/completions", model: "kilo-auto/free", custom: false }, ...extra });
// 「자동」(데우는 동안만 무료) — 이 PC 모델이 읽는 판이 있는 유일한 칸.
const freeOn = (extra: object = {}) => freeFirst({ warm_bridge: true, ...extra });

async function mount(api: object) {
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(<ByokSection api={api as unknown as SetupApi} />));
  const box = () => host.querySelector<HTMLInputElement>(".byok-pick input");
  return { host, box, close: () => act(async () => root.unmount()) };
}

it("is not shown before the free model is on, at 「free first」, nor to an old backend", async () => {
  const off = await mount({ byokStatus: vi.fn(async () => status()), byokTest: vi.fn(), byokSet: vi.fn() });
  expect(off.box()).toBeNull();
  await off.close();
  // 「무료 우선」은 무료 모델이 페이지를 통째로 읽는다 — 고를 일이 없으니 스위치도 없다(12-09).
  const first = await mount({ byokStatus: vi.fn(async () => freeFirst({ section_helper: true })), byokTest: vi.fn(), byokSet: vi.fn() });
  expect(first.box()).toBeNull();
  await first.close();
  const old = { ...freeOn() } as Record<string, unknown>;
  delete old.section_helper;
  const stale = await mount({ byokStatus: vi.fn(async () => old), byokTest: vi.fn(), byokSet: vi.fn() });
  expect(stale.box()).toBeNull();
  await stale.close();
});

it("says what leaves this PC and sends only the switch", async () => {
  let state = freeOn();
  const api = { byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (body: { section_helper?: boolean }) => { state = freeOn({ section_helper: body.section_helper }); return state; }) };
  const { host, box, close } = await mount(api);
  expect(box()!.checked).toBe(false);
  expect(host.textContent).toContain("요청과 페이지 목차");
  await act(async () => box()!.click());
  expect(api.byokSet).toHaveBeenCalledWith({ section_helper: true });
  const sent = api.byokSet.mock.calls[0][0] as object;
  expect(sent).not.toHaveProperty("consent");
  expect(sent).not.toHaveProperty("enabled");
  expect(box()!.checked).toBe(true);
  await close();
});

it("reads in English without Korean leaking", async () => {
  setLangForTest("en");
  const { host, close } = await mount({ byokStatus: vi.fn(async () => freeOn()), byokTest: vi.fn(), byokSet: vi.fn() });
  const line = host.querySelector(".byok-pick")!.textContent ?? "";
  expect(line).toContain("let the free model pick the parts that matter");
  expect(line).not.toMatch(/[가-힣]/);
  await close();
});
