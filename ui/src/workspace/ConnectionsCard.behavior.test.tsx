// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import type { SetupApi } from "../setup/setupApi";
import { setLangForTest } from "../i18n";
import { ConnectionsCard } from "./ConnectionsCard";

it("확인 전에는 계획을 적용하지 않고 제거 준비는 기본 남김이다", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const container = document.createElement("div");
  const root = createRoot(container);
  const api = {
    connectionTargets: async () => ({ targets: [{ name: "VS Code", client: "vscode", profile_id: "p", reason: "harness_unconfirmed" }] }),
    connectionReceipts: async () => ({ receipts: [{ name: "Cursor", profile_id: "q", receipt_id: "r", path: "/fixture/mcp.json" }] }),
    connectionPreview: vi.fn(async () => ({ can_connect: false, redacted_diff: '"servers": {}' })),
    connectionApply: vi.fn(), connectionUndo: vi.fn(async () => ({ ok: true })),
  };
  try {
    await act(async () => root.render(<ConnectionsCard api={api as unknown as SetupApi} />));
    const button = (label: string) => [...container.querySelectorAll("button")].find(b => b.textContent === label);
    await act(async () => button("미리보기")!.click());
    expect(container.textContent).toContain('"servers": {}');
    expect(button("잇기")).toBeUndefined();
    expect(api.connectionApply).not.toHaveBeenCalled();
    const box = container.querySelector<HTMLInputElement>("input[type=checkbox]")!;
    expect(box.checked).toBe(false);
    expect(button("선택한 연결 풀기")!.disabled).toBe(true);
    await act(async () => box.click());
    await act(async () => button("선택한 연결 풀기")!.click());
    expect(api.connectionUndo).toHaveBeenCalledWith("r");
  } finally { await act(async () => root.unmount()); }
});

it("applies the displayed plan and checks its receipt in English", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  setLangForTest("en");
  const container = document.createElement("div");
  const root = createRoot(container);
  let registered = false;
  const api = {
    connectionTargets: async () => ({ targets: [{
      name: "Cursor", client: "cursor", profile_id: "one", detected: true, registered, reason: "",
    }] }),
    connectionReceipts: async () => ({ receipts: registered ? [{ name: "Cursor", profile_id: "one", receipt_id: "two" }] : [] }),
    connectionPreview: async () => ({ can_connect: true, plan_id: "plan", redacted_diff: "+ sonjari" }),
    connectionApply: vi.fn(async () => { registered = true; return { ok: true }; }),
    connectionCheck: vi.fn(async () => ({ ok: true })),
  };
  try {
    await act(async () => root.render(<ConnectionsCard api={api as unknown as SetupApi} />));
    const click = async (label: string) => {
      const button = [...container.querySelectorAll("button")].find(b => b.textContent === label);
      expect(button).toBeDefined();
      await act(async () => button!.click());
    };
    await click("Preview");
    expect(api.connectionApply).not.toHaveBeenCalled();
    await click("Connect");
    expect(api.connectionApply).toHaveBeenCalledWith("plan", false);
    const check = [...container.querySelectorAll("button")].find(b => /check|verify/i.test(b.textContent ?? ""));
    await act(async () => check!.click());
    expect(api.connectionCheck).toHaveBeenCalledWith("two");
    expect(container.textContent).toContain("Waiting for a call");
    expect(container.textContent).not.toMatch(/[가-힣]/);
  } finally { await act(async () => root.unmount()); setLangForTest("ko"); }
});
