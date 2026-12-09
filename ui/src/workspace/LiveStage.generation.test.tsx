// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, onTestFinished, vi } from "vitest";
import type { JarvisClient } from "../backend";
import type { LiveFrame } from "../types";
import { LiveStage } from "./LiveStage";

async function mountPanel() {
  vi.useFakeTimers();
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const original = globalThis.URL;
  class TestURL extends original {
    static createObjectURL = () => "blob:fixture-screen";
    static revokeObjectURL = vi.fn();
  }
  vi.stubGlobal("URL", TestURL);
  let next: ((frame: LiveFrame) => void) | undefined;
  const getLiveState = vi.fn(async () => ({ url: "", tabs: [], generation: "old", file_chooser: { at: 1 } }));
  const liveFiles = vi.fn(async () => ({ ok: true }));
  const sendLiveInput = vi.fn(async (_events: { kind: string; type: string; x: number; y: number }[]) => ({ ok: true }));
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const client = {
    getLiveFrame: () => new Promise<LiveFrame>((resolve) => { next = resolve; }),
    getLiveState,
    liveFiles,
    sendLiveInput,
  } as unknown as JarvisClient;
  async function deliver(generation: string, blob: Blob | null) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(750);
      expect(next).toBeTypeOf("function");
      const resolve = next!;
      next = undefined;
      resolve({ blob, seq: 1, generation, url: "", status: "streaming", width: 640, height: 480,
                control: true, releaseIn: 0 });
    });
  }
  onTestFinished(() => {
    act(() => root.unmount());
    host.remove();
    hidden.mockRestore();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });
  await act(async () => root.render(<LiveStage active client={client} stage={false} caption="" where=""
    holdLastFrame fallback={<span>waiting</span>} />));
  await deliver("old", new Blob(["frame"]));
  return { host, deliver, hidden, getLiveState, liveFiles, sendLiveInput };
}

it("keeps a static frame but clears the old document before the next frame arrives", async () => {
  const { host, deliver } = await mountPanel();
  await deliver("old", null);
  expect(host.querySelector("img")).toBeTruthy();
  await deliver("new", null);
  expect(host.querySelector("img")).toBeNull();
});

it("cancels a file chooser on the displayed document", async () => {
  const { host, liveFiles } = await mountPanel();
  const cancel = host.querySelector<HTMLButtonElement>('[role="dialog"] button');
  expect(cancel).toBeTruthy();
  await act(async () => { cancel!.click(); });
  expect(liveFiles).toHaveBeenCalledWith([], "old");
});

it("suspends navigation polling while hidden and resumes when visible", async () => {
  const { hidden, getLiveState } = await mountPanel();
  expect(getLiveState).toHaveBeenCalled();
  hidden.mockReturnValue(true);
  getLiveState.mockClear();
  await act(async () => { await vi.advanceTimersByTimeAsync(2100); });
  expect(getLiveState).not.toHaveBeenCalled();
  hidden.mockReturnValue(false);
  await act(async () => { await vi.advanceTimersByTimeAsync(750); });
  expect(getLiveState).toHaveBeenCalled();
});

it("releases on the pressed point when the control bar shifts the image", async () => {
  const { host, sendLiveInput } = await mountPanel();
  const img = host.querySelector("img")!;
  Object.defineProperties(img, {
    naturalWidth: { value: 640 }, naturalHeight: { value: 480 }, currentSrc: { value: img.src },
  });
  await act(async () => { img.dispatchEvent(new Event("load")); });
  const screen = img.parentElement!;
  screen.setPointerCapture = vi.fn();
  let top = 0;
  vi.spyOn(img, "getBoundingClientRect").mockImplementation(() => new DOMRect(0, top, 640, 480));
  async function pointer(type: string) {
    await act(async () => { screen.dispatchEvent(new MouseEvent(type, { bubbles: true, clientX: 64, clientY: 120 })); });
  }
  await pointer("pointerdown");
  top = 24;
  await pointer("pointerup");
  const events = sendLiveInput.mock.calls.flatMap(([batch]) => batch);
  expect(events.find(e => e.type === "down")).toMatchObject({ x: 0.1, y: 0.25 });
  expect(events.find(e => e.type === "up")).toMatchObject({ x: 0.1, y: 0.25 });
});
