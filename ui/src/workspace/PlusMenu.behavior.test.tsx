// @vitest-environment jsdom
/**
 * 입력칸 + 단추(2026-11-24) — 파일 첨부 · 그림 만들기는 늘, 3D · 치수 부품 · 영상은 그 팩이 켜졌을 때만. 항목은 말만 채운다.
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PackInfo, PacksView } from "../types";
import { PlusMenu, PREFILL } from "./PlusMenu";

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

const pack = (id: string, enabled: boolean) => ({ id, enabled } as unknown as PackInfo);
const view = (...packs: PackInfo[]): PacksView => ({ packs, problems: [] });

async function openWith(listPacks?: () => Promise<PacksView>, extra: Partial<Parameters<typeof PlusMenu>[0]> = {}) {
  const onAttach = vi.fn();
  const onPrefill = vi.fn();
  await act(async () => {
    root.render(<PlusMenu onAttach={onAttach} attachDisabled={false} onPrefill={onPrefill} listPacks={listPacks} {...extra} />);
  });
  await act(async () => { (host.querySelector("button.attach-button") as HTMLButtonElement).click(); });
  await act(async () => { await Promise.resolve(); });
  const labels = Array.from(host.querySelectorAll(".plus-item b")).map((b) => b.textContent);
  return { onAttach, onPrefill, labels };
}

it("팩이 꺼져 있으면 파일 첨부 · 그림 만들기만", async () => {
  const { labels } = await openWith(async () => view(pack("gen3d", false), pack("genvideo", false)));
  expect(labels).toEqual(["파일 첨부", "그림 만들기"]);
});

it("3D · 영상 팩이 켜져 있으면 그 항목이 더 보인다", async () => {
  const { labels } = await openWith(async () => view(pack("gen3d", true), pack("genvideo", true)));
  expect(labels).toEqual(["파일 첨부", "그림 만들기", "3D 로 만들기", "치수 부품", "짧은 영상"]);
});

it("팩 목록을 못 물으면 팩 항목을 안 띄운다(아는 척 안 함)", async () => {
  const { labels } = await openWith(async () => { throw new Error("offline"); });
  expect(labels).toEqual(["파일 첨부", "그림 만들기"]);
});

it("그림 만들기는 말만 채우고 차림표를 닫는다 · 파일 첨부는 파일 고르기", async () => {
  const { onPrefill, onAttach } = await openWith(async () => view());
  await act(async () => { (Array.from(host.querySelectorAll(".plus-item"))[1] as HTMLButtonElement).click(); });
  expect(onPrefill).toHaveBeenCalledWith(PREFILL.image());
  expect(host.querySelector(".plus-popover")).toBeNull();
  await act(async () => { (host.querySelector("button.attach-button") as HTMLButtonElement).click(); });
  await act(async () => { await Promise.resolve(); });
  await act(async () => { (host.querySelector(".plus-item") as HTMLButtonElement).click(); });
  expect(onAttach).toHaveBeenCalledTimes(1);
});

it("첨부가 꽉 차면 파일 첨부 항목만 막힌다", async () => {
  await openWith(async () => view(), { attachDisabled: true });
  const items = Array.from(host.querySelectorAll(".plus-item")) as HTMLButtonElement[];
  expect(items[0].disabled).toBe(true);
  expect(items[1].disabled).toBe(false);
});

it("Esc 로 닫힌다", async () => {
  await openWith(async () => view());
  expect(host.querySelector(".plus-popover")).not.toBeNull();
  await act(async () => { document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); });
  expect(host.querySelector(".plus-popover")).toBeNull();
});

// ── 그림 모델 받기 카드 (2026-11-25 대표 「없으면 받기 시작 · 숨기지 않기」) ─────────────────

describe("그림 만들기 — 그림 모델이 없으면 받기 카드", () => {
  function clientWith(allReady: boolean) {
    return {
      genImageModels: vi.fn(async () => ({ pack: "genimage", models: [], state: "idle", all_ready: allReady, to_download_bytes: allReady ? 0 : 9_800_000_000, disk_ok: true })),
      fetchGenImageModels: vi.fn(async () => ({ pack: "genimage", models: [], state: "running", all_ready: false })),
      cancelGenImageModels: vi.fn(async () => ({ pack: "genimage", models: [], state: "idle", all_ready: false })),
    } as unknown as import("../backend").JarvisClient;
  }

  it("모델이 있으면 바로 입력칸을 채운다", async () => {
    const onPrefill = vi.fn();
    const client = clientWith(true);
    await act(async () => root.render(<PlusMenu onAttach={() => {}} attachDisabled={false} onPrefill={onPrefill} client={client} />));
    await act(async () => { (host.querySelector(".attach-button") as HTMLButtonElement).click(); });
    await act(async () => { [...host.querySelectorAll(".plus-item")].find((b) => b.textContent?.includes("그림 만들기"))!.dispatchEvent(new MouseEvent("click", { bubbles: true })); });
    expect(onPrefill).toHaveBeenCalledWith("그림 그려 줘: ");
    expect(host.querySelector(".plus-image-card")).toBeNull();
  });

  it("무대가 있는 화면이면 입력칸 대신 그림 무대를 「대기」로 연다(11-26)", async () => {
    const onPrefill = vi.fn();
    const onImageStage = vi.fn();
    const client = clientWith(true);
    await act(async () => root.render(<PlusMenu onAttach={() => {}} attachDisabled={false} onPrefill={onPrefill} client={client} onImageStage={onImageStage} />));
    await act(async () => { (host.querySelector(".attach-button") as HTMLButtonElement).click(); });
    await act(async () => { [...host.querySelectorAll(".plus-item")].find((b) => b.textContent?.includes("그림 만들기"))!.dispatchEvent(new MouseEvent("click", { bubbles: true })); });
    expect(onImageStage).toHaveBeenCalledTimes(1);
    expect(onPrefill).not.toHaveBeenCalled();
  });

  it("모델이 없으면 무대도 열지 않고 받기 카드부터", async () => {
    const onImageStage = vi.fn();
    const client = clientWith(false);
    await act(async () => root.render(<PlusMenu onAttach={() => {}} attachDisabled={false} onPrefill={() => {}} client={client} onImageStage={onImageStage} />));
    await act(async () => { (host.querySelector(".attach-button") as HTMLButtonElement).click(); });
    await act(async () => { [...host.querySelectorAll(".plus-item")].find((b) => b.textContent?.includes("그림 만들기"))!.dispatchEvent(new MouseEvent("click", { bubbles: true })); });
    expect(onImageStage).not.toHaveBeenCalled();
    expect(host.querySelector(".plus-image-card")).not.toBeNull();
  });

  it("모델이 없으면 채우지 않고 받기 카드를 띄운다(받기는 사람이 누를 때만)", async () => {
    const onPrefill = vi.fn();
    const client = clientWith(false);
    await act(async () => root.render(<PlusMenu onAttach={() => {}} attachDisabled={false} onPrefill={onPrefill} client={client} />));
    await act(async () => { (host.querySelector(".attach-button") as HTMLButtonElement).click(); });
    await act(async () => { [...host.querySelectorAll(".plus-item")].find((b) => b.textContent?.includes("그림 만들기"))!.dispatchEvent(new MouseEvent("click", { bubbles: true })); });
    expect(onPrefill).not.toHaveBeenCalled();
    expect(host.querySelector(".plus-image-card")).not.toBeNull();
    expect((client as unknown as { fetchGenImageModels: ReturnType<typeof vi.fn> }).fetchGenImageModels).not.toHaveBeenCalled();
  });
});
