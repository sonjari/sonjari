// @vitest-environment jsdom
/** 컴퓨터 칸의 「폴더」 갈래 (12-07) — 프로젝트 폴더가 있을 때만 생기고, 걸음이 없어도 눌린다. 다른 갈래를 누르면 걸음 보기로 돌아온다. */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { JarvisClient } from "../backend";
import { ComputerPane } from "./ComputerPane";
import type { StepRow } from "./observation";
import type { FilePreview, FolderListing } from "./folder";

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  vi.useFakeTimers();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.useRealTimers();
});

const READ: StepRow = {
  step: 1, tool: "local_read_text_file", ok: true, status: "completed", error: "", kind: "code", title: "a.py", at: 1, took_ms: 0, truncated: false,
};

function clientWith(rows: StepRow[]) {
  const known: Partial<JarvisClient> = {
    listSteps: vi.fn(async () => ({ job_id: "j1", count: rows.length, items: rows })),
    getStep: vi.fn(async () => null),
    listFiles: vi.fn(async () => ({
      root: "D:/repo", path: "", count: 1, total: 1, truncated: false, limit: 2000,
      items: [{ name: "app.py", path: "app.py", type: "file", size: 10, modified: 1, noisy: false, secret: false, change: "modified", blocked: null }],
    }) as unknown as FolderListing),
    previewFile: vi.fn(async () => ({}) as unknown as FilePreview),
  };
  return {
    known,
    client: new Proxy(known, {
      get: (target, key) => (key in target ? target[key as keyof JarvisClient] : async () => ({})),
    }) as JarvisClient,
  };
}

async function show(client: JarvisClient, projectFolder: string | undefined) {
  await act(async () => {
    root.render(
      <ComputerPane client={client} open live={false} jobId="j1" progress={[]} plan={[]} elapsedLabel="1초" onCancel={() => undefined}
        mode="code" codeWorkspace="D:/repo" projectFolder={projectFolder} />,
    );
  });
  await act(async () => { await vi.advanceTimersByTimeAsync(50); });
}
const tab = (key: string) => container.querySelector<HTMLButtonElement>(`[data-tab="${key}"]`);

it("프로젝트 폴더가 있으면 걸음이 없어도 「폴더」 갈래가 눌리고, 누르면 나무가 뜬다", async () => {
  const { client, known } = clientWith([]);
  await show(client, "D:/repo");
  expect(tab("folder")?.textContent).toBe("폴더");
  expect(tab("file")?.disabled).toBe(true);
  await act(async () => { tab("folder")!.click(); });
  await act(async () => { await vi.advanceTimersByTimeAsync(50); });
  expect(tab("folder")?.getAttribute("aria-selected")).toBe("true");
  expect(known.listFiles).toHaveBeenCalledWith("D:/repo", "", "j1");
  expect(container.textContent).toContain("app.py");
  expect(container.textContent).toContain("고침");
});

it("프로젝트 폴더가 없으면 갈래도 없다", async () => {
  const { client } = clientWith([READ]);
  await show(client, "");
  expect(tab("folder")).toBeNull();
  expect(tab("file")).not.toBeNull();
});

it("다른 갈래를 누르면 걸음 보기로 돌아오고 폴더 칸은 사라진다", async () => {
  const { client } = clientWith([READ]);
  await show(client, "D:/repo");
  await act(async () => { tab("folder")!.click(); });
  await act(async () => { await vi.advanceTimersByTimeAsync(50); });
  expect(container.querySelector(".fold")).not.toBeNull();
  await act(async () => { tab("file")!.click(); });
  expect(container.querySelector(".fold")).toBeNull();
  expect(tab("file")?.getAttribute("aria-selected")).toBe("true");
  expect(tab("folder")?.getAttribute("aria-selected")).toBe("false");
});
