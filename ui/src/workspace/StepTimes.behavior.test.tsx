// @vitest-environment jsdom
/** 걸음별 시간 (12-01): 백엔드가 잰 값을 그대로 · 가장 느린 걸음과 그 대부분 · 옛 판은 전체 시간만. */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { JarvisClient } from "../backend";
import { StepTimes, biggest, rowsOf } from "./StepTimes";

vi.mock("../backend", () => ({ isTauri: () => false }));
let root: Root; let container: HTMLDivElement;
beforeEach(() => { Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); container = document.createElement("div"); document.body.append(container); root = createRoot(container); });
afterEach(async () => { await act(async () => root.unmount()); container.remove(); });

const detail = (steps: unknown[], job?: Record<string, number>) => ({ result: { agent_trace: { steps, ...(job ? { _stage_ms: job } : {}) } } });

it("구간을 다섯 묶음으로 모으고, 가장 느린 걸음의 대부분을 말한다", async () => {
  const client = { getJob: vi.fn(async () => detail([
    { step: 8, tool: "browser_click", took_ms: 9900, _stage_ms: { worker_queue: 600, find_element: 1200, guarded_click: 500, await_any_change: 7200, capture: 400 } },
    { step: 10, tool: "browser_click", took_ms: 29600, _stage_ms: { find_element: 2600, guarded_click: 26000, capture: 1000 } },
  ], { model_wall: 209000, tool_wall: 206000, routing: 30000 })) } as unknown as JarvisClient;
  await act(async () => root.render(<StepTimes client={client} jobId="j" />));
  expect(container.textContent).toContain("가장 오래 걸린 걸음 10 · 30초");
  expect(container.textContent).toContain("대부분 누르기 · 열기");
  expect(container.textContent).toContain("모델 209초 · 도구 206초 · 판단 30초");
  expect(container.querySelectorAll(".st-rows li")).toHaveLength(2);
});

it("구간 기록이 없는 옛 판은 전체 시간만, 지어내지 않는다", async () => {
  const client = { getJob: vi.fn(async () => detail([{ step: 1, tool: "browser_open", took_ms: 3000 }])) } as unknown as JarvisClient;
  await act(async () => root.render(<StepTimes client={client} jobId="j" />));
  expect(container.textContent).toContain("구간 기록 전 판");
  expect(container.querySelector(".st-plain")).not.toBeNull();
  expect(container.querySelector(".st-act")).toBeNull();
});

it("모르는 구간 이름은 그 밖으로 · 0 은 빼고", () => {
  const rows = rowsOf(detail([{ step: 1, tool: "x", took_ms: 10, _stage_ms: { brand_new: 5, guarded_click: 0 } }]) as never);
  expect(rows[0].parts).toEqual({ wait: 0, find: 0, act: 0, settle: 0, other: 5 });
  expect(biggest(rows[0].parts)).toBe("other");
});
