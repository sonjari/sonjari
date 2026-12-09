// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { SettingsScreen } from "./SettingsScreen";
import { connectionStatus, SettingsConnections } from "./SettingsConnections";
import type { ConnectionTarget, ConnectScan, SetupApi } from "../setup/setupApi";

import type { Destination } from "./settingsNavigation";

// These IDs are public entry points from the workspace, update cards and older clients.
it.each([
  ["general", "일반"], ["model", "모델"], ["voice", "음성"], ["memory", "나와 기억", "memory"],
  ["permissions", "권한·안전"], ["takeover", "권한·안전", "takeover"], ["skills", "앱", "skills"],
  ["labs", "앱", "labs"], ["about_me", "나와 기억", "about_me"], ["packs", "팩"], ["connect", "연결"],
  ["search", "연결", "", "바깥 검색"], ["extensions", "연결", "", "확장"], ["mover", "나와 기억", "mover"],
  ["mcp", "연결", "", "MCP 서버 꽂기"], ["scribe", "연결", "scribe", "Claude Code"],
  ["discord", "연결", "", "디스코드로 일 시키기"], ["import", "나와 기억", "import"],
  ["data", "앱", "data"], ["app", "앱"],
])("legacy destination %s opens its page, detail and anchor", async (id, page, anchor = "", detail = "") => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () => root.render(<SettingsScreen open client={null} onClose={() => {}} initialSection={id} />));
    expect(host.querySelector("nav [aria-current=page]")?.textContent).toBe(page);
    expect(host.querySelectorAll("nav button")).toHaveLength(8);
    if (anchor) {
      expect(document.activeElement?.id).toBe(anchor);
      expect(document.activeElement?.closest("details:not([open])")).toBeNull();
    }
    if (detail) {
      expect(host.querySelector(".settings-detail-title")?.textContent).toBe(detail);
      await act(async () => host.querySelector<HTMLButtonElement>(".settings-back")!.click());
    }
    if (page === "연결") {
      expect(host.querySelector("[role=tab][aria-selected=true]")?.textContent)
        .toBe(id === "connect" || id === "scribe" ? "손자리를 다른 AI 에" : "다른 도구를 손자리에");
    }
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});

it("does not promote unknown or stale connections to confirmed", () => {
  const scan = { clients: [{ id: "claude_desktop", registered: true, installed: true }] } as ConnectScan;
  expect(connectionStatus("claude_desktop", scan, [], false).tone).toBe("ok");
  expect(connectionStatus("claude_desktop", scan, [], true).tone).toBe("signal");
  expect(connectionStatus("hermes", null, [], false)).toEqual({ tone: "neutral", label: "확인 전" });
  const profile = { client: "hermes", registered: false, reason: "" } as ConnectionTarget;
  expect(connectionStatus("hermes", null, [profile], false).label).toBe("아직 안 함");
  expect(connectionStatus("hermes", null, [{ ...profile, reason: "unknown" }], false).label).toBe("확인 전");
  expect(connectionStatus("hermes", null, [{ ...profile, reason: "server_name_conflict" }], false).tone).toBe("signal");
  expect(connectionStatus("hermes", null, [{ ...profile, registered: true }], false).tone).toBe("ok");
});

it("reuses the profile scan for the overview and the selected product", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const api = {
    connectScan: vi.fn(async () => ({ clients: [], not_supported: [], hooks: {} })),
    connectionTargets: vi.fn(async () => ({ targets: [
      { client: "cursor", name: "Cursor", profile_id: "cursor-test", registered: true, detected: true, reason: "" },
      { client: "codex", name: "Codex", profile_id: "codex-test", registered: false, detected: true, reason: "" },
    ] })),
    connectionReceipts: vi.fn(async () => ({ receipts: [] })),
  };
  function Screen() {
    const [route, navigate] = useState<Destination>({ page: "connect", tab: "ai" });
    return <SettingsConnections api={api as unknown as SetupApi} client={null} route={route} navigate={navigate} claudeSettings={null} />;
  }
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () => root.render(<Screen />));
    const connected = host.querySelector(".settings-grid")!;
    expect(connected.querySelectorAll("button")).toHaveLength(1);
    expect(connected.querySelector("[data-tone=ok]")?.textContent).toBe("연결됨");
    await act(async () => connected.querySelector("button")!.click());
    expect(host.querySelector(".settings-detail-title")?.textContent).toBe("Cursor");
    expect(host.querySelector(".imp-name b")?.textContent).toBe("Cursor");
    expect(host.textContent).not.toContain("Codex");
    await act(async () => host.querySelector<HTMLButtonElement>(".settings-back")!.click());
    expect(api.connectScan).toHaveBeenCalledTimes(1);
    expect(api.connectionTargets).toHaveBeenCalledTimes(1);
    expect(api.connectionReceipts).toHaveBeenCalledTimes(1);
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
