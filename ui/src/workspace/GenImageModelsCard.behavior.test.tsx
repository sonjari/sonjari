// @vitest-environment jsdom
/**
 * 그림 모델 받기 카드 (2026-11-25) — 누르기 전엔 받지 않음 · 크기 · 라이선스가 먼저 · 다른 운영체제 줄 숨김 · 받은 바이트로만 막대 ·
 * 이미 있는 줄 · 다 받으면 onReady 한 번 · 507 한 줄 · 멈추기.
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { JarvisClient } from "../backend";
import type { PackModelRow, PackModelsStatus } from "../types";
import { GenImageModelsCard } from "./GenImageModelsCard";

vi.mock("../backend", () => ({ isTauri: () => false }));

const ROW = (id: string, size: number, over: Partial<PackModelRow> = {}): PackModelRow => ({
  id, kind: id.startsWith("sdcpp") ? "binary" : "weights", platform: "", size, license: "Apache-2.0",
  license_url: `https://huggingface.co/${id}`, required: true, state: "missing", received: 0, error: "", ...over,
});

function status(over: Partial<PackModelsStatus> = {}, rows?: PackModelRow[]): PackModelsStatus {
  return {
    pack: "genimage", state: "idle", error: "", all_ready: false, needs_fetch: true, root: "D:\\SonjariPacks",
    to_download_bytes: 9_806_316_182, disk_needed_bytes: 10_000_000_000, disk_free_bytes: 50_000_000_000, disk_ok: true,
    models: rows ?? [
      ROW("sdcpp-cuda-win", 412_309_812, { license: "MIT", platform: "win-x64-cuda" }),
      ROW("sdcpp-metal-mac", 2_000_000, { license: "MIT", platform: "macos-arm64-metal", state: "not_for_this_machine" }),
      ROW("klein-4b-q8", 4_300_629_440, { license: "Apache-2.0(원본 black-forest-labs/FLUX.2-klein-4B)" }),
      ROW("klein-vae", 249_519_092),
    ],
    ...over,
  };
}

let root: Root;
let container: HTMLDivElement;
let client: JarvisClient;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  client = {
    genImageModels: vi.fn(async () => status()),
    fetchGenImageModels: vi.fn(async () => status({ state: "running" })),
    cancelGenImageModels: vi.fn(async () => status({ state: "cancelled" })),
  } as unknown as JarvisClient;
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
});

async function show(props: Partial<Parameters<typeof GenImageModelsCard>[0]> = {}): Promise<void> {
  await act(async () => root.render(<GenImageModelsCard client={client} {...props} />));
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}
const button = (label: string) => [...container.querySelectorAll("button")].find((b) => (b.textContent ?? "").trim().startsWith(label));
async function click(label: string): Promise<void> {
  await act(async () => { button(label)!.click(); });
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}

it("누르기 전엔 받지 않고 · 크기 · 라이선스 · 받는 자리가 먼저 보이며 · 다른 운영체제 줄은 숨긴다", async () => {
  await show();
  expect(client.fetchGenImageModels).not.toHaveBeenCalled();
  const text = container.textContent ?? "";
  expect(text).toContain("그림 모델이 아직 없습니다");
  expect(text).toContain("9.8 GB");
  expect(text).toContain("4.3 GB");
  expect(text).toContain("D:\\SonjariPacks");
  expect(text).toContain("그림 모델 FLUX.2 klein 4B");
  expect(text).not.toContain("sdcpp-metal-mac");
  expect(container.querySelectorAll("li")).toHaveLength(3);
  const link = container.querySelector("a.pm-license") as HTMLAnchorElement;
  expect(link.href).toBe("https://huggingface.co/sdcpp-cuda-win");
  expect(text).toContain("라이선스에 동의");
  await click("받기");
  expect(client.fetchGenImageModels).toHaveBeenCalledTimes(1);
});

it("받는 중 막대는 받은 바이트 비율 · 멈추기를 누르면 cancel", async () => {
  client.genImageModels = vi.fn(async () => status({ state: "running" }, [
    ROW("klein-4b-q8", 4_000_000_000, { state: "downloading", received: 1_000_000_000 }),
    ROW("klein-vae", 250_000_000, { state: "ready", received: 250_000_000 }),
  ]));
  await show();
  const bar = container.querySelector("[data-state=downloading] [role=progressbar]") as HTMLElement;
  expect(bar.getAttribute("aria-valuenow")).toBe("25");
  expect(container.querySelector("[data-testid=genimage-progress]")!.textContent).toContain("1.3 GB / 4.3 GB");
  expect(container.textContent).not.toMatch(/남은 시간|초 남|분 남/);
  await click("멈추기");
  expect(client.cancelGenImageModels).toHaveBeenCalledTimes(1);
});

it("영상 팩 등으로 이미 있는 줄은 「이미 있음」 · 크기를 받을 양으로 보이지 않는다", async () => {
  client.genImageModels = vi.fn(async () => status({}, [
    ROW("sdcpp-cuda-win", 412_309_812, { state: "ready", configured: true, path: "D:\\SonjariPacks\\tools\\genvideo\\sdcpp" }),
    ROW("klein-4b-q8", 4_300_629_440),
  ]));
  await show();
  const ready = container.querySelector("[data-state=ready]")!;
  expect(ready.textContent).toContain("이미 있음");
  expect(ready.textContent).not.toContain("412 MB");
});

it("다 받으면 「준비됐습니다」 · onReady 는 한 번만 · 받기 단추는 사라진다", async () => {
  const onReady = vi.fn();
  client.genImageModels = vi.fn(async () => status({ state: "done", all_ready: true, needs_fetch: false, to_download_bytes: 0 }, [
    ROW("klein-4b-q8", 4_300_629_440, { state: "ready", received: 4_300_629_440 }),
  ]));
  await show({ onReady });
  expect(container.textContent).toContain("그림 모델이 준비됐습니다");
  expect(onReady).toHaveBeenCalledTimes(1);
  expect(button("받기")).toBeUndefined();
  // 부른 쪽이 다시 그리며 새 함수를 넘겨도(상태를 다시 읽어도) 두 번 부르지 않는다 — 그림 만들기가 두 번 이어지면 안 된다.
  await show({ onReady: () => onReady() });
  expect(client.genImageModels).toHaveBeenCalledTimes(2);
  expect(onReady).toHaveBeenCalledTimes(1);
});

it("디스크가 모자라면(507) 필요 · 남은 자리 한 줄 · 해시가 틀리면 다시 받아 보라는 한 줄", async () => {
  client.fetchGenImageModels = vi.fn(async () => {
    throw Object.assign(new Error("x"), { status: 507, detail: { error: "not_enough_disk", disk_needed_bytes: 10e9, disk_free_bytes: 2e9 } });
  });
  await show();
  await click("받기");
  expect(container.querySelector("[role=alert]")!.textContent).toContain("10.0 GB");
  client.genImageModels = vi.fn(async () => status({ state: "failed", error: "sha256_mismatch: klein (받은 것 abc…) — 지웠다" }));
  await act(async () => root.unmount());
  root = createRoot(container);
  await show();
  expect(container.querySelector("[role=alert]")!.textContent).toContain("원본과 달라");
});

it("닫기 · 나중에는 onClose", async () => {
  const onClose = vi.fn();
  await show({ onClose });
  await click("나중에");
  expect(onClose).toHaveBeenCalledTimes(1);
});
