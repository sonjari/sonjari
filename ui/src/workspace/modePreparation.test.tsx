// @vitest-environment jsdom
import {act} from "react";
import {createRoot} from "react-dom/client";
import {afterEach, beforeEach, expect, it, vi} from "vitest";
import type {JarvisClient} from "../backend";
import type {WorkspaceMode} from "../types";
import {windowInFront} from "../notify";
import {useModePreparation} from "./modePreparation";

vi.mock("../notify", () => ({windowInFront: vi.fn()}));
(globalThis as unknown as {IS_REACT_ACT_ENVIRONMENT: boolean}).IS_REACT_ACT_ENVIRONMENT = true;

let intersection: (entries: Array<{target: Element; isIntersecting: boolean}>) => void;
let frameNumber = 0;
const frames = new Map<number, FrameRequestCallback>();
const cleanups: Array<() => void> = [];

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: typeof intersection) { intersection = callback; }
    observe() {}
    unobserve() {}
    disconnect() {}
  });
  vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => { frames.set(++frameNumber, fn); return frameNumber; });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => frames.delete(id));
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  vi.mocked(windowInFront).mockReset().mockResolvedValue(true);
});
afterEach(() => {
  for (const stop of cleanups.splice(0)) stop();
  document.body.replaceChildren();
  frames.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
async function paint() {
  await act(async () => {
    for (const [id, cb] of [...frames]) { frames.delete(id); cb(performance.now()); }
  });
}
async function mount() {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const api = {prepareMode: vi.fn(async (..._args: Parameters<JarvisClient["prepareMode"]>) => ({state: "ready"})),
               firstVisible: vi.fn(async (..._args: Parameters<JarvisClient["firstVisible"]>) => ({recorded: true}))};
  let hook!: ReturnType<typeof useModePreparation>;
  function App({mode, room, connected}: {mode: WorkspaceMode; room: string; connected: boolean}) {
    hook = useModePreparation(api as unknown as JarvisClient, mode, room, "", connected);
    return <span>{hook.state}</span>;
  }
  const render = async (mode: WorkspaceMode, room = "session", connected = true) => {
    await act(async () => root.render(<App mode={mode} room={room} connected={connected}/>));
  };
  await render("cowork");
  cleanups.push(() => { act(() => root.unmount()); });
  return {api, host, render, send: async (job: string) => {
    await act(async () => { hook.sending(performance.now())(job); });
  }};
}
function marker(id: string, text: string, kind = "answer") {
  const el = document.createElement("div");
  el.dataset.turnRender = id; el.dataset.turnKind = kind; el.textContent = text;
  document.body.append(el);
  return el;
}

it("counts the first visible characters on an already intersecting empty marker", async () => {
  const {api, send} = await mount();
  await send("job");
  const el = marker("job", "");
  intersection([{target: el, isIntersecting: true}]);
  await paint();
  expect(api.firstVisible).not.toHaveBeenCalled();
  await act(async () => { el.textContent = "visible answer"; });
  await paint();
  expect(api.firstVisible.mock.calls[0].slice(2, 5)).toEqual([1, "job", "answer"]);
});

it("does not attribute a recycled row or an offscreen row to the previous turn", async () => {
  const {api, render, send} = await mount();
  await send("a");
  await render("code");
  await send("b");
  const el = marker("a", "tool A", "tool");
  intersection([{target: el, isIntersecting: true}]);
  await act(async () => { el.dataset.turnRender = "b"; el.textContent = "tool B"; });
  intersection([{target: el, isIntersecting: false}]);
  await paint();
  expect(api.firstVisible).not.toHaveBeenCalled();
  intersection([{target: el, isIntersecting: true}]);
  await paint();
  const [mode, , seq, id, kind] = api.firstVisible.mock.calls[0];
  expect([mode, seq, id, kind]).toEqual(["code", 2, "b", "tool"]);
});

it("retries the captured elapsed time once the backend responds", async () => {
  const {api, send} = await mount();
  api.firstVisible.mockRejectedValueOnce(new Error("offline"));
  await send("job");
  await act(async () => { await vi.advanceTimersByTimeAsync(20); });
  const el = marker("job", "first tool", "tool");
  intersection([{target: el, isIntersecting: true}]);
  await paint();
  await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
  expect(api.firstVisible.mock.calls).toHaveLength(2);
  expect(api.firstVisible.mock.calls[1]).toEqual(api.firstVisible.mock.calls[0]);
  expect(api.firstVisible.mock.calls[0].at(-1)).toBe(20);
});

it("stops preparation polling as soon as the user sends", async () => {
  const {api, render, send} = await mount();
  api.prepareMode.mockResolvedValue({state: "preparing"});
  await render("code");
  expect(api.prepareMode).toHaveBeenCalledTimes(2);
  await send("new");
  await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  expect(api.prepareMode).toHaveBeenCalledTimes(2);
});

it("waits for visibility after a background tab has received a fast answer", async () => {
  const {api, send} = await mount();
  const el = marker("fast", "already present");
  await send("fast");
  const tab = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  intersection([{target: el, isIntersecting: true}]);
  await paint();
  expect(api.firstVisible).not.toHaveBeenCalled();
  tab.mockReturnValue("visible");
  document.dispatchEvent(new Event("visibilitychange"));
  intersection([{target: el, isIntersecting: true}]);
  await paint();
  expect(api.firstVisible.mock.calls[0].slice(2, 5)).toEqual([1, "fast", "answer"]);
});

it("ignores a late preparation result after the user selected a different mode", async () => {
  const {api, host, render} = await mount();
  let finish!: (value: {state: string}) => void;
  api.prepareMode.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  await render("code");
  api.prepareMode.mockResolvedValue({state: "no_observation"});
  await render("cowork");
  await act(async () => { finish({state: "ready"}); });
  expect(host.textContent).toBe("");
});

it("defers a hidden window's automatic room changes until focus and sends only its latest selection", async () => {
  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  const {api, render} = await mount();
  await render("code", "old-room", false);
  await render("code", "delegated-room");
  expect(api.prepareMode).not.toHaveBeenCalled();
  vi.mocked(document.hasFocus).mockReturnValue(false);
  visibility.mockReturnValue("visible");
  await act(async () => document.dispatchEvent(new Event("visibilitychange")));
  expect(api.prepareMode).not.toHaveBeenCalled();
  vi.mocked(document.hasFocus).mockReturnValue(true);
  await act(async () => window.dispatchEvent(new Event("focus")));
  await act(async () => window.dispatchEvent(new Event("focus")));
  expect(api.prepareMode.mock.calls.map(([mode, , seq, room]) => [mode, seq, room]))
    .toEqual([["code", 3, "delegated-room"]]);
});

it("pauses polling in an inactive window and resumes with its existing sequence", async () => {
  const {api, render} = await mount();
  api.prepareMode.mockResolvedValueOnce({state: "preparing"});
  await render("code");
  vi.mocked(document.hasFocus).mockReturnValue(false);
  await act(async () => { window.dispatchEvent(new Event("blur")); await vi.advanceTimersByTimeAsync(3000); });
  expect(api.prepareMode).toHaveBeenCalledTimes(2);
  vi.mocked(document.hasFocus).mockReturnValue(true);
  await act(async () => window.dispatchEvent(new Event("focus")));
  expect(api.prepareMode.mock.calls[2]).toEqual(api.prepareMode.mock.calls[1]);
});

it("ignores a late native foreground check for a superseded selection", async () => {
  let finish!: (status: boolean) => void;
  vi.mocked(windowInFront).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const {api, render} = await mount();
  await render("code");
  await act(async () => { finish(true); });
  expect(api.prepareMode.mock.calls.map(([mode, , seq]) => [mode, seq])).toEqual([["code", 2]]);
});

it("waits for native foreground confirmation before sending from a visible WebView", async () => {
  vi.mocked(windowInFront).mockResolvedValueOnce(false);
  const {api} = await mount();
  expect(api.prepareMode).not.toHaveBeenCalled();
  await act(async () => window.dispatchEvent(new Event("focus")));
  expect(api.prepareMode).toHaveBeenCalledTimes(1);
});
