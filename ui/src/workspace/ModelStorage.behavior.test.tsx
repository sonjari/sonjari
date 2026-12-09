// @vitest-environment jsdom
// 받아 둔 모델 정리(2026-12-07) — 확인 창을 거쳐야 지우고, 막힌 묶음은 못 누르며, 영어 화면에 한국어가 새지 않는다.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { setLangForTest } from "../i18n";
import type { ModelStorageView, SetupApi } from "../setup/setupApi";
import { ModelStorage } from "./ModelStorage";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
afterEach(() => setLangForTest("ko"));

const GB = 2 ** 30;

function view(): ModelStorageView {
  return {
    dir: "D:\\ollama\\models", via: "files", busy: false, disk_free_bytes: 100 * GB, total_bytes: 16 * GB,
    groups: [
      { key: "w1", label: "Swift-IQ3_XXS", names: ["hf.co/u/R:Swift-IQ3_XXS.gguf", "sonjari-text-swift:latest"],
        size_bytes: 10.6 * GB, frees_bytes: 9.7 * GB, protected: "", shared_only: false },
      { key: "w2", label: "qwen3.5:9b", names: ["qwen3.5:9b"], size_bytes: 6.1 * GB, frees_bytes: 6.1 * GB,
        protected: "fallback", shared_only: false },
      { key: "p", label: "mmproj", names: ["hf.co/u/R:mmproj.gguf"], size_bytes: 0.9 * GB, frees_bytes: 0,
        protected: "", shared_only: true },
    ],
  };
}

async function mount() {
  let current = view();
  const api = {
    modelStorage: vi.fn(async () => current),
    removeStoredModel: vi.fn(async (key: string) => {
      current = { ...current, groups: current.groups.filter((group) => group.key !== key) };
      return { ok: true, removed: [], freed_bytes: 9.7 * GB };
    }),
  };
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(<ModelStorage api={api as unknown as SetupApi} />));
  const rows = () => Array.from(host.querySelectorAll("li.model-stored"));
  const rowButton = (index: number) => rows()[index].querySelector("button")!;
  const click = async (element: HTMLElement) => act(async () => element.click());
  const dialogButton = (label: string) =>
    Array.from(host.querySelectorAll('[role="alertdialog"] button')).find((b) => b.textContent === label) as HTMLButtonElement;
  return { api, host, rows, rowButton, click, dialogButton, close: () => act(async () => root.unmount()) };
}

it("asks before deleting a group and reports the measured space", async () => {
  const { api, host, rows, rowButton, click, dialogButton, close } = await mount();
  expect(rows()).toHaveLength(3);
  expect(rows()[0].textContent).toContain("이름 2개 같이");
  expect(rows()[0].textContent).toContain("지우면 9.7GB 비움");
  await click(rowButton(0));
  const dialog = host.querySelector('[role="alertdialog"]')!;
  expect(dialog.textContent).toContain("sonjari-text-swift:latest");
  expect(dialog.textContent).toContain("되돌릴 수 없습니다");
  expect(api.removeStoredModel).not.toHaveBeenCalled();
  await click(dialogButton("그대로 두기"));
  expect(host.querySelector('[role="alertdialog"]')).toBeNull();
  await click(rowButton(0));
  await click(dialogButton("지우기"));
  expect(api.removeStoredModel).toHaveBeenCalledWith("w1", ["hf.co/u/R:Swift-IQ3_XXS.gguf", "sonjari-text-swift:latest"]);
  expect(host.textContent).toContain("9.7GB를 비웠습니다.");
  expect(rows()).toHaveLength(2);
  await close();
});

it("disables protected and shared-only groups and says why", async () => {
  const { rows, rowButton, close } = await mount();
  expect(rows()[1].textContent).toContain("엔진을 끄면 돌아갈 모델");
  expect(rowButton(1).disabled).toBe(true);
  expect(rows()[2].textContent).toContain("지워도 공간이 안 생김");
  expect(rowButton(2).disabled).toBe(true);
  expect(rowButton(0).disabled).toBe(false);
  await close();
});

it("shows no Korean on the English screen", async () => {
  setLangForTest("en");
  const { host, rowButton, click, close } = await mount();
  await click(rowButton(0));
  expect(host.textContent).not.toMatch(/[가-힣]/);
  await close();
});
