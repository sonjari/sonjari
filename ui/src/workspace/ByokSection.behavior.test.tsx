// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { setLangForTest } from "../i18n";
import type { SetupApi } from "../setup/setupApi";
import { ByokSection } from "./ByokSection";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

it("asks for disclosure consent before a synthetic probe or activation and localizes the advanced fields", async () => {
  setLangForTest("en");
  const initial = { enabled: false, version: 1, selection: null, recommendations: [
    { id: "fixture/model", name: "Fixture model", input: "0.06", cached: "0.003", output: "0.36" },
  ] };
  const api = {
    byokStatus: vi.fn(async () => initial),
    byokTest: vi.fn(async () => ({ text: true, tools: false })),
    byokSet: vi.fn(async () => ({ ...initial, enabled: true })),
  };
  const host = document.createElement("div");
  const root = createRoot(host);
  const button = (label: string) => [...host.querySelectorAll("button")].find(b => b.textContent === label)!;
  try {
    await act(async () => root.render(<ByokSection api={api as unknown as SetupApi} />));
    await act(async () => button("Other models · your own key").click());   // 직접 키 칸은 접혀 있다(12-07 한 번에 시작)
    const key = host.querySelector<HTMLInputElement>('input[type="password"]')!;
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setValue.call(key, "fixture-credential-1");
      key.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => button("Advanced").click());
    expect(key.value).toBe("");
    await act(async () => button("Advanced").click());
    await act(async () => {
      setValue.call(key, "fixture-credential-1");
      key.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(button("Test API").disabled).toBe(true);
    await act(async () => host.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click());
    await act(async () => button("Test API").click());
    expect(api.byokTest).toHaveBeenCalledWith(expect.objectContaining({ consent: true, version: 1, key: "fixture-credential-1" }));
    expect(api.byokSet).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Tool calling failed");
    await act(async () => button("Enable API model").click());
    expect(api.byokSet).toHaveBeenCalledWith(expect.objectContaining({ enabled: true, model: "fixture/model" }));
    expect(key.value).toBe("");
    await act(async () => button("Advanced").click());
    expect(host.textContent).toContain("Unverified");
    expect(host.textContent).not.toMatch(/[가-힣]/);
  } finally {
    await act(async () => root.unmount());
    setLangForTest("ko");
  }
});
