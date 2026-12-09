// @vitest-environment jsdom
// 무료 모델 한 번에 시작(12-07): 「무료로 바로 시작」(키 없는 Kilo) · 「구글 계정으로 오픈라우터 연결」 → 경고 → 「동의하고 시작」 한 번으로 동의 + 켜짐.
// 켜지면 한 줄 + 사슬 순서(먼저 · 다음) + 쉬는 중이면 풀리는 때 + 오픈라우터 키 한도 + 연결 끊기.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { setLangForTest } from "../i18n";
import type { SetupApi } from "../setup/setupApi";
import { ByokSection } from "./ByokSection";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
afterEach(() => { setLangForTest("ko"); vi.useRealTimers(); });

const status = (extra: object = {}) => ({
  enabled: false, version: 1, selection: null,
  recommendations: [{ id: "qwen/qwen4-35b-a3b", name: "Qwen4 35B-A3B", input: "0.06", cached: "0.003", output: "0.36" }],
  free_models: [
    { id: "kilo-auto/free", name: "무료 자동 · Kilo", provider: "kilo", needs_key: false },
    { id: "nvidia/nemotron-3-ultra-550b-a55b:free", name: "Nemotron 3 Ultra 무료 · OpenRouter", provider: "openrouter", needs_key: true },
  ],
  has_openrouter_key: false, free_chain: [], free_cooldowns: { kilo: null, openrouter: null }, openrouter_key_info: null, ...extra,
});
const on = (chain: string[], extra: object = {}) => status({
  enabled: true, free_chain: chain, selection: { endpoint: "x", model: "m", custom: false }, ...extra });
const WARN = "학습에 쓸 수 있습니다";

async function mount(api: object) {
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(<ByokSection api={api as unknown as SetupApi} />));
  const button = (label: string) => [...host.querySelectorAll("button")].find((b) => b.textContent?.startsWith(label)) as HTMLButtonElement;
  const click = (label: string) => act(async () => { button(label).click(); });
  return { host, button, click, close: () => act(async () => root.unmount()) };
}

it("starts Kilo with exactly one save: warning first, then one 'agree and start' click sends consent + free consent + chain", async () => {
  const api = { byokStatus: vi.fn(async () => status()), byokTest: vi.fn(),
    byokSet: vi.fn(async (_choice: object) => on(["kilo"])) };
  const { host, button, click, close } = await mount(api);
  expect(host.textContent).not.toContain(WARN);                 // 경고는 단추를 누를 때 나온다
  expect(host.querySelector('input[type="password"]')).toBeNull(); // 직접 키 칸은 접혀 있다
  expect(button("무료로 바로 시작")).toBeDefined();
  await click("무료로 바로 시작");
  expect(host.textContent).toContain(WARN);
  expect(api.byokSet).not.toHaveBeenCalled();                  // 경고만 — 아직 아무것도 안 켰다
  await click("동의하고 시작");
  expect(api.byokSet).toHaveBeenCalledTimes(1);
  expect(api.byokSet).toHaveBeenCalledWith({ enabled: true, chain: ["kilo"], consent: true, version: 1, free_consent: true });
  expect(api.byokSet.mock.calls[0][0]).not.toHaveProperty("key");
  expect(host.textContent).toContain("무료 모델로 일하는 중");
  expect(host.textContent).not.toContain(WARN);                // 켜지면 경고 칸이 닫힌다
  expect(button("무료로 바로 시작")).toBeUndefined();
  await close();
});

it("cancel after the warning changes nothing", async () => {
  const api = { byokStatus: vi.fn(async () => status()), byokTest: vi.fn(), byokSet: vi.fn(), openrouterLogin: vi.fn(), openrouterLoginStatus: vi.fn() };
  const { host, button, click, close } = await mount(api);
  await click("구글 계정으로 오픈라우터 연결");
  await click("취소");
  expect(host.textContent).not.toContain(WARN);
  expect(button("무료로 바로 시작")).toBeDefined();
  expect(api.byokSet).not.toHaveBeenCalled();
  expect(api.openrouterLogin).not.toHaveBeenCalled();
  await close();
});

it("OpenRouter: consent comes before the browser opens, and the free model turns on by itself when the login is done", async () => {
  vi.useFakeTimers();
  let state = status();
  const api = {
    byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (_choice: object) => { state = on(["openrouter"], { has_openrouter_key: true }); return state; }),
    openrouterLogin: vi.fn(async () => ({ state: "waiting", url: "https://openrouter.ai/auth?x" })),
    openrouterLoginStatus: vi.fn(async () => { state = status({ has_openrouter_key: true }); return { state: "done" }; }),
  };
  const { host, click, close } = await mount(api);
  await click("구글 계정으로 오픈라우터 연결");
  expect(host.textContent).toContain(WARN);
  expect(api.openrouterLogin).not.toHaveBeenCalled();           // 동의 전에는 브라우저를 안 연다
  await click("동의하고 시작");
  expect(api.openrouterLogin).toHaveBeenCalledTimes(1);
  expect(host.textContent).toContain("구글로 로그인하고 「허용」을 눌러 주세요");
  expect(api.byokSet).not.toHaveBeenCalled();                   // 로그인이 끝나기 전엔 켜지 않는다
  await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
  expect(api.byokSet).toHaveBeenCalledTimes(1);                 // 돌아와 누르지 않아도 한 번에 켜진다
  expect(api.byokSet).toHaveBeenCalledWith({ enabled: true, chain: ["openrouter"], consent: true, version: 1, free_consent: true });
  expect(host.textContent).toContain("무료 모델로 일하는 중");
  await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  expect(api.byokSet).toHaveBeenCalledTimes(1);                 // 한 번만(다시 켜지 않는다)
  await close();
});

it("OpenRouter login that fails or expires offers retry and cancel, and never turns anything on by itself", async () => {
  vi.useFakeTimers();
  const results = ["failed", "expired", "done"];
  let state = status();
  const api = {
    byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (_choice: object) => on(["openrouter"], { has_openrouter_key: true })),
    openrouterLogin: vi.fn(async () => ({ state: "waiting" })),
    openrouterLoginStatus: vi.fn(async () => {
      const next = results.shift()!;
      if (next === "done") state = status({ has_openrouter_key: true });
      return { state: next };
    }),
  };
  const { host, button, click, close } = await mount(api);
  await click("구글 계정으로 오픈라우터 연결");
  await click("동의하고 시작");
  await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
  expect(host.textContent).toContain("키를 받지 못했습니다");
  expect(api.byokSet).not.toHaveBeenCalled();
  expect(button("다시 시도")).toBeDefined();
  await click("다시 시도");
  expect(api.openrouterLogin).toHaveBeenCalledTimes(2);
  await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
  expect(host.textContent).toContain("10분이 지나 로그인이 끝났습니다");
  expect(api.byokSet).not.toHaveBeenCalled();
  await click("취소");                                          // 그만두면 처음 화면 · 이후 로그인이 끝나도 켜지지 않는다
  expect(button("무료로 바로 시작")).toBeDefined();
  await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
  expect(api.byokSet).not.toHaveBeenCalled();
  await close();
});

it("cancel while still waiting for the browser stops everything: a login finishing later does not turn the model on", async () => {
  vi.useFakeTimers();
  let finished = false;
  let state = status();
  const api = {
    byokStatus: vi.fn(async () => state), byokTest: vi.fn(), byokSet: vi.fn(),
    openrouterLogin: vi.fn(async () => ({ state: "waiting" })),
    openrouterLoginStatus: vi.fn(async () => { if (finished) state = status({ has_openrouter_key: true }); return { state: finished ? "done" : "waiting" }; }),
  };
  const { host, button, click, close } = await mount(api);
  await click("구글 계정으로 오픈라우터 연결");
  await click("동의하고 시작");
  await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
  expect(host.textContent).toContain("「허용」을 눌러 주세요");
  await click("취소");
  finished = true;                                              // 사람이 그만둔 뒤 브라우저에서 허용이 눌려 키가 와도
  await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
  expect(api.byokSet).not.toHaveBeenCalled();
  expect(button("무료로 바로 시작")).toBeDefined();
  await close();
});

it("while waiting, 'open browser again' reopens the login and the model still turns on by itself when it finishes (12-07 founder: Google sign-in landed on the home page, not Authorize)", async () => {
  vi.useFakeTimers();
  let finished = false;
  let state = status();
  const api = {
    byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (_choice: object) => { state = on(["openrouter"], { has_openrouter_key: true }); return state; }),
    openrouterLogin: vi.fn(async () => ({ state: "waiting" })),
    openrouterLoginStatus: vi.fn(async () => { if (finished) state = status({ has_openrouter_key: true }); return { state: finished ? "done" : "waiting" }; }),
  };
  const { host, button, click, close } = await mount(api);
  await click("구글 계정으로 오픈라우터 연결");
  await click("동의하고 시작");
  await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
  expect(host.textContent).toContain("화면이 안 나오면");
  await click("브라우저 다시 열기");
  expect(api.openrouterLogin).toHaveBeenCalledTimes(2);
  expect(api.byokSet).not.toHaveBeenCalled();
  finished = true;
  await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
  expect(api.byokSet).toHaveBeenCalledTimes(1);
  expect(host.textContent).toContain("무료 모델로 일하는 중");
  expect(button("브라우저 다시 열기")).toBeUndefined();
  await close();
});

it("the plain 'get a key' login under other models only stores the key — it never turns the free chain on without the warning", async () => {
  vi.useFakeTimers();
  let state = status();
  const api = {
    byokStatus: vi.fn(async () => state), byokTest: vi.fn(), byokSet: vi.fn(),
    openrouterLogin: vi.fn(async () => ({ state: "waiting" })),
    openrouterLoginStatus: vi.fn(async () => { state = status({ has_openrouter_key: true }); return { state: "done" }; }),
  };
  const { host, click, close } = await mount(api);
  await click("다른 모델 · 직접 키");
  await click("오픈라우터 로그인으로 키 받기");
  await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
  expect(api.openrouterLogin).toHaveBeenCalledTimes(1);
  expect(host.textContent).toContain("저장된 오픈라우터 키가 있습니다");
  expect(api.byokSet).not.toHaveBeenCalled();
  await close();
});

it("with an OpenRouter key already stored the agree click enables it without opening the browser; it joins after Kilo", async () => {
  const api = { byokStatus: vi.fn(async () => on(["kilo"], { has_openrouter_key: true })), byokTest: vi.fn(),
    byokSet: vi.fn(async (_choice: object) => on(["kilo", "openrouter"], { has_openrouter_key: true })),
    openrouterLogin: vi.fn(), openrouterLoginStatus: vi.fn(), openrouterKeyInfo: vi.fn(async () => on(["kilo"], { has_openrouter_key: true })) };
  const { host, click, close } = await mount(api);
  await click("구글 계정으로 오픈라우터 연결");
  await click("동의하고 시작");
  expect(api.openrouterLogin).not.toHaveBeenCalled();
  expect(api.byokSet).toHaveBeenCalledWith({ enabled: true, chain: ["kilo", "openrouter"], consent: true, version: 1, free_consent: true });
  expect(host.textContent).toContain("무료 자동 · Kilo → 오픈라우터");
  await close();
});

it("shows the order, the rest time, the OpenRouter limit by account kind, and off", async () => {
  const resets = new Date(2026, 11, 7, 14, 5).getTime() / 1000 + 86400 * 400;   // 먼 미래 — 시계가 바뀌어도 아직 쉬는 중
  const readable = new Date(resets * 1000);
  let state = on(["kilo", "openrouter"], {
    has_openrouter_key: true, free_cooldowns: { kilo: resets, openrouter: null },
    openrouter_key_info: { limit: 10, usage: 2, limit_remaining: 7.5, is_free_tier: false, checked_at: 1, free_daily: { used: 3, limit: 1000, remaining: 997 } } });
  const api = { byokStatus: vi.fn(async () => state), byokTest: vi.fn(), openrouterLogin: vi.fn(),
    byokSet: vi.fn(async (_choice: object) => { state = status(); return state; }) };
  const { host, button, click, close } = await mount(api);
  const text = () => host.textContent ?? "";
  expect(text()).toContain("무료 모델로 일하는 중 · 무료 자동 · Kilo → 오픈라우터");
  const items = [...host.querySelectorAll(".byok-chain li")].map((li) => li.textContent);
  expect(items).toEqual(["먼저무료 자동 · Kilo", "다음오픈라우터"]);
  expect(text()).toContain("한도가 차면 다음 무료 모델로 넘어갑니다");
  expect(text()).toContain(`무료 자동 · Kilo 한도 · ${readable.getHours()}시 ${String(readable.getMinutes()).padStart(2, "0")}분에 풀림`);
  expect(text()).toContain("오픈라우터 충전 계정 · 무료 하루 1,000번");
  expect(text()).toContain("오늘 997번 남음");
  expect(text()).toContain("키 한도 남음 $7.50");
  await click("끄기");
  expect(api.byokSet).toHaveBeenCalledWith({ enabled: false });
  expect(button("무료로 바로 시작")).toBeDefined();
  await close();
});

it("shows the free-account limit when the key is a free-tier key, and says nothing about rest when not limited", async () => {
  const api = { byokStatus: vi.fn(async () => on(["openrouter"], { has_openrouter_key: true,
    openrouter_key_info: { limit: null, usage: 0, limit_remaining: null, is_free_tier: true, checked_at: 1 } })), byokTest: vi.fn(), byokSet: vi.fn() };
  const { host, close } = await mount(api);
  expect(host.textContent).toContain("오픈라우터 무료 하루 50번");
  expect(host.textContent).not.toContain("1,000번");
  expect(host.textContent).not.toContain("풀림");
  expect(host.textContent).not.toContain("넘어갑니다");           // 사슬이 하나면 「다음으로 넘어감」 안내가 없다
  await close();
});

it("disconnect deletes the local key and says the key still lives on OpenRouter, with where to revoke it", async () => {
  let state = on(["kilo", "openrouter"], { has_openrouter_key: true });
  const api = { byokStatus: vi.fn(async () => state), byokTest: vi.fn(), byokSet: vi.fn(),
    openrouterDisconnect: vi.fn(async () => { state = on(["kilo"], { has_openrouter_key: false }); return state; }) };
  const { host, button, click, close } = await mount(api);
  expect(host.textContent).not.toContain("openrouter.ai/settings/keys");
  await click("오픈라우터 연결 끊기");
  expect(api.openrouterDisconnect).toHaveBeenCalledTimes(1);
  expect(host.textContent).toContain("오픈라우터 쪽 키는 그대로 있어");
  expect(host.textContent).toContain("openrouter.ai/settings/keys");
  expect(host.textContent).not.toMatch(/폐기했|취소했|무효/);        // 원격으로 폐기했다고 말하지 않는다
  expect(button("오픈라우터 연결 끊기")).toBeUndefined();            // 키가 없어졌으니 단추도 없다
  expect(host.textContent).toContain("무료 모델로 일하는 중 · 무료 자동 · Kilo");
  await close();
});

it("a refused save shows the error and leaves the start screen", async () => {
  const api = { byokStatus: vi.fn(async () => status()), byokTest: vi.fn(),
    byokSet: vi.fn(async () => { throw new Error('400 {"detail":"free_consent_required"}'); }) };
  const { host, button, click, close } = await mount(api);
  await click("무료로 바로 시작");
  await click("동의하고 시작");
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("무료 모델 안내에 동의해 주세요");
  expect(button("무료로 바로 시작")).toBeDefined();
  await close();
});

it("paid models live under 'other models' with their own consent box; the free flow does not touch it", async () => {
  const api = { byokStatus: vi.fn(async () => status({ has_openrouter_key: true })), byokTest: vi.fn(async () => ({ text: true, tools: true })),
    byokSet: vi.fn(async (_choice: object) => status({ enabled: true })) };
  const { host, button, click, close } = await mount(api);
  expect(host.textContent).not.toContain("OpenRouter 추천 모델");
  await click("다른 모델 · 직접 키");
  expect(host.textContent).toContain("OpenRouter 추천 모델");
  expect(host.textContent).not.toContain(WARN);                  // 유료 칸에는 무료 경고가 아니라 전송 안내
  expect(host.textContent).toContain("외부 API로 전송됩니다");
  expect(button("API 모델 켜기").disabled).toBe(true);
  await act(async () => host.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click());
  expect(button("API 모델 켜기").disabled).toBe(false);
  await click("API 모델 켜기");
  expect(api.byokSet).toHaveBeenCalledWith(expect.objectContaining({ model: "qwen/qwen4-35b-a3b", consent: true, enabled: true }));
  expect(api.byokSet.mock.calls[0][0]).not.toHaveProperty("free_consent");
  expect(api.byokSet.mock.calls[0][0]).not.toHaveProperty("chain");
  await close();
});

it("English has no Korean on the start screen, the warning, the waiting text, and the running view", async () => {
  vi.useFakeTimers();
  setLangForTest("en");
  let state = status();
  const api = { byokStatus: vi.fn(async () => state), byokTest: vi.fn(),
    byokSet: vi.fn(async (_choice: object) => { state = on(["kilo", "openrouter"], { has_openrouter_key: true,
      free_cooldowns: { kilo: Date.now() / 1000 + 5000, openrouter: null },
      openrouter_key_info: { limit: 10, usage: 2, limit_remaining: 7.5, is_free_tier: false, checked_at: 1, free_daily: { used: 3, limit: 1000, remaining: 997 } } }); return state; }),
    openrouterLogin: vi.fn(async () => ({ state: "waiting" })), openrouterLoginStatus: vi.fn(async () => ({ state: "waiting" })),
    openrouterDisconnect: vi.fn(async () => { state = on(["kilo"]); return state; }) };
  const { host, button, click, close } = await mount(api);
  const noKorean = () => expect(host.textContent).not.toMatch(/[가-힣]/);
  noKorean();
  expect(button("Start free right away")).toBeDefined();
  expect(button("Connect OpenRouter with your Google account")).toBeDefined();
  await click("Connect OpenRouter with your Google account");
  noKorean();
  await click("Agree and start");
  expect(host.textContent).toContain("Sign in with Google in your browser");
  noKorean();
  await click("Cancel");
  await click("Start free right away");
  await click("Agree and start");                               // Kilo → 켜진 화면(사슬 둘 · 쉬는 중 · 키 정보)
  expect(host.textContent).toContain("Working with free models · Free auto · Kilo → OpenRouter");
  expect(host.textContent).toMatch(/Free auto · Kilo limit reached · resets at \d+:\d\d/);
  noKorean();
  await click("Disconnect OpenRouter");
  expect(host.textContent).toContain("still exists on OpenRouter's side");
  noKorean();
  await close();
});
