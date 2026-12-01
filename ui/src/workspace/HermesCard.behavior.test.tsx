// @vitest-environment jsdom
/** 헤르메스 카드 (12-01): 모델이 다르면 경고 + 두 선택 · 맞추기는 누른 쪽만 match_model=true · 같으면 「잇기」 하나. */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { SetupApi } from "../setup/setupApi";
import { HermesCard } from "./HermesCard";

vi.mock("../backend", () => ({ isTauri: () => false }));
let root: Root; let container: HTMLDivElement;
beforeEach(() => { Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); container = document.createElement("div"); document.body.append(container); root = createRoot(container); });
afterEach(async () => { await act(async () => root.unmount()); container.remove(); });

const overlap = { hermes: { name: "qwen3.6:35b-a3b-64k", context_length: 65536 }, sonjari: { name: "swift-27b", context_length: 131072 }, max_loaded_models: "1", warning: "" };
const api = (withOverlap: boolean) => ({
  hermesPreview: vi.fn(async () => ({ ok: true, status: "preview", can_connect: true, plan_id: "p1", model_overlap: withOverlap ? overlap : null })),
  hermesConnect: vi.fn(async () => ({ ok: true })),
}) as unknown as SetupApi & { hermesConnect: ReturnType<typeof vi.fn> };
const byText = (text: string) => [...container.querySelectorAll("button")].find((b) => b.textContent?.trim() === text);

it("모델이 다르면 경고와 바뀌는 줄을 보이고, 맞추기를 눌러야 match_model=true", async () => {
  const a = api(true);
  await act(async () => root.render(<HermesCard api={a} />));
  expect(container.textContent).toContain("모델이 달라 멈출 수 있습니다");
  expect(container.textContent).toContain("model: qwen3.6:35b-a3b-64k");
  await act(async () => { byText("모델은 그대로 두고 잇기")!.click(); });
  expect(a.hermesConnect).toHaveBeenLastCalledWith("p1", false);
});

it("맞추기 단추는 match_model=true 로 보낸다", async () => {
  const a = api(true);
  await act(async () => root.render(<HermesCard api={a} />));
  await act(async () => { byText("손자리와 같은 모델로 맞추고 잇기")!.click(); });
  expect(a.hermesConnect).toHaveBeenLastCalledWith("p1", true);
  expect(container.textContent).toContain("연결 확인 · 손자리와 같은 모델로 맞춤");
  expect(container.textContent).not.toContain("공식");
});

it("모델이 같으면 경고 없이 「잇기」 하나", async () => {
  await act(async () => root.render(<HermesCard api={api(false)} />));
  expect(container.textContent).not.toContain("멈출 수 있습니다");
  expect(byText("잇기")).toBeTruthy();
});
