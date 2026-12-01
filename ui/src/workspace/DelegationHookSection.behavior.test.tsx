// @vitest-environment jsdom
/**
 * 위임 훅 화면 (12-01): 켜짐은 백엔드가 돌려준 상태로만 · Claude Code 는 「설치됨」과 「이 프로젝트에서 돎」을 나눠 말한다.
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ConnectScan, SetupApi } from "../setup/setupApi";
import { DelegationHookSection, hookLine } from "./DelegationHookSection";

vi.mock("../backend", () => ({ isTauri: () => false }));

let root: Root;
let container: HTMLDivElement;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});
afterEach(async () => { await act(async () => root.unmount()); container.remove(); });

function scan(claude: boolean, codex: boolean): ConnectScan {
  return {
    server_name: "sonjari", not_supported: [], hooks: { claude_code_session_start: false, can_apply: true },
    clients: [
      { id: "claude_code", name: "Claude Code", installed: true, registered: true, can_apply: true, reason: "",
        delegation_hook: { enabled: claude, installed: claude, effective: claude ? true : false, reason: "" } },
      { id: "codex", name: "Codex", installed: true, registered: true, can_apply: true, reason: "",
        delegation_hook: { enabled: codex, installed: codex, reason: "" } },
    ],
  } as unknown as ConnectScan;
}

function fakeApi() {
  let state = { claude: false, codex: false };
  return {
    connectScan: vi.fn(async () => scan(state.claude, state.codex)),
    connectDelegationHook: vi.fn(async (client: string, enabled: boolean) => {
      state = { ...state, [client === "codex" ? "codex" : "claude"]: enabled };
      return { ok: true };
    }),
  } as unknown as SetupApi & { connectDelegationHook: ReturnType<typeof vi.fn> };
}

it("꺼진 채 시작하고, 켜면 백엔드에 보낸 뒤 다시 읽은 상태로 「켜짐」을 그린다", async () => {
  const api = fakeApi();
  await act(async () => root.render(<DelegationHookSection api={api} />));
  const claude = container.querySelector<HTMLInputElement>("#dh-claude_code")!;
  expect(claude.getAttribute("aria-checked")).toBe("false");
  await act(async () => { claude.click(); });
  expect(api.connectDelegationHook).toHaveBeenCalledWith("claude_code", true);
  expect(container.querySelector("#dh-claude_code")!.getAttribute("aria-checked")).toBe("true");
  expect(container.textContent).toContain("켜짐 · 이 프로젝트에서도 돎");
  expect(container.textContent).toContain("클로드에게 가는 것");
});

it("백엔드가 거절하면 켜진 것처럼 그리지 않고 까닭을 보인다", async () => {
  const api = fakeApi();
  (api.connectDelegationHook as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ ok: false, error: "config_not_json" });
  await act(async () => root.render(<DelegationHookSection api={api} />));
  await act(async () => { container.querySelector<HTMLInputElement>("#dh-codex")!.click(); });
  expect(container.querySelector("#dh-codex")!.getAttribute("aria-checked")).toBe("false");
  expect(container.textContent).toContain("바꾸지 못했습니다");
});

it("설치됨과 이 프로젝트에서 돎을 나눠 말한다", () => {
  expect(hookLine("claude_code", { enabled: true, installed: true, effective: false, project_allows_hooks: false, reason: "" })).toContain("이 프로젝트에서는 훅이 꺼져 있음");
  expect(hookLine("claude_code", { enabled: true, installed: true, effective: null, reason: "" })).toContain("첫 사용 때 확인");
  expect(hookLine("codex", { enabled: false, installed: false, reason: "" })).toContain("AGENTS.md");
});
