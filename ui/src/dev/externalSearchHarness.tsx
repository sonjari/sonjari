// 개발용 연습 화면 — 바깥 검색 카드(업데이트 뒤) · 설정 칸을 본체 없이 띄워 본다. 앱 빌드에는 안 들어간다.
// ?view=offer|section · ?lang=en · ?state=ready|cooldown|needs_setup
import ReactDOM from "react-dom/client";
import "../styles.css";
import "../workspace.css";
import "../workspace/whatsNew.css";
import "../setup/setup.css";
import { ExternalSearchSection } from "../workspace/ExternalSearch";
import { DelegationHookSection } from "../workspace/DelegationHookSection";
import { StepTimes } from "../workspace/StepTimes";
import "../workspace/stepTimes.css";
import type { SetupApi } from "../setup/setupApi";
import { setLangForTest } from "../i18n";
import type { JarvisClient } from "../backend";
import type { ExternalSearchStatus } from "../types";

const query = new URLSearchParams(location.search);
if (query.get("lang") === "en") setLangForTest("en");
try { localStorage.clear(); } catch { /* 연습 화면 */ }
const providers = [
  { id: "exa-free", group: "무료 검색 연결", name: "Exa" }, { id: "tavily-key", group: "자기 열쇠", name: "Tavily" },
  { id: "brave-key", group: "자기 열쇠", name: "Brave" }, { id: "exa-key", group: "자기 열쇠", name: "Exa" },
];
const start = (query.get("state") ?? "off") as ExternalSearchStatus["state"];
let now: ExternalSearchStatus = { state: start, hidden: false, provider: start === "off" ? null : "tavily-key", notice: "", version: 1,
  consented_at: null, consent_version: null, blocked_until: null, providers };
const client = {
  getExternalSearch: async () => now,
  configureExternalSearch: async (body: { enabled: boolean; provider?: string }) => {
    await new Promise((done) => setTimeout(done, 500));
    now = { ...now, state: body.enabled ? "ready" : "off", provider: body.enabled ? body.provider ?? null : null };
    return now;
  },
} as unknown as JarvisClient;

let hook = { claude: true, codex: false };
const setupApi = {
  connectScan: async () => ({ server_name: "sonjari", not_supported: [], hooks: { claude_code_session_start: false, can_apply: true }, clients: [
    { id: "claude_code", name: "Claude Code", installed: true, registered: true, can_apply: true, reason: "", delegation_hook: { enabled: hook.claude, installed: hook.claude, effective: hook.claude ? true : false, reason: "" } },
    { id: "codex", name: "Codex", installed: true, registered: true, can_apply: true, reason: "", delegation_hook: { enabled: hook.codex, installed: hook.codex, reason: "" } } ] }),
  connectDelegationHook: async (client: string, enabled: boolean) => { hook = { ...hook, [client === "codex" ? "codex" : "claude"]: enabled }; return { ok: true }; },
} as unknown as SetupApi;

function Harness() {
  if (query.get("view") === "times") {
    const s = (step: number, took: number, parts: Record<string, number>) => ({ step, tool: "browser_click", took_ms: took, _stage_ms: parts });
    const timesClient = { getJob: async () => ({ result: { agent_trace: { _stage_ms: { model_wall: 209000, tool_wall: 206000, routing: 31000, verification: 12000, answer_write: 9000 }, steps: [
      s(7, 4400, { worker_queue: 300, current_page: 3900 }), s(8, 9900, { worker_queue: 600, find_element: 1200, guarded_click: 500, await_any_change: 7200, capture: 400 }),
      s(10, 29600, { find_element: 2600, guarded_click: 26000, capture: 1000 }), s(13, 12900, { worker_queue: 700, find_element: 1800, guarded_click: 800, await_any_change: 9100, restore_focus: 500 }),
      s(16, 20900, { worker_queue: 1500, find_element: 3800, guarded_click: 1700, await_any_change: 13200, capture: 700 }), s(19, 12000, { find_element: 2000, guarded_click: 900, await_any_change: 8600, capture: 500 }) ] } } }) } as unknown as JarvisClient;
    return <div className="computer-pane" style={{ width: 420, padding: 16, background: "rgb(14 16 19)", borderRadius: 12 }}><StepTimes client={timesClient} jobId="demo" /></div>;
  }
  if (query.get("view") === "hook") {
    return <div className="settings-body" style={{ width: 640, padding: 24, background: "rgb(20 18 16)", borderRadius: 12 }}><DelegationHookSection api={setupApi} /></div>;
  }
  if (query.get("view") === "section") {
    return <div className="settings-body" style={{ width: 640, padding: 24, background: "rgb(20 18 16)", borderRadius: 12 }}>
      <h2 style={{ margin: 0, color: "rgb(241 237 230)" }}>바깥 검색</h2><ExternalSearchSection client={client} /></div>;
  }
  return <div className="settings-body" style={{ width: 640, padding: 24, background: "rgb(20 18 16)", borderRadius: 12 }}>
    <h2 style={{ margin: 0, color: "rgb(241 237 230)" }}>바깥 검색</h2><ExternalSearchSection client={client} /></div>;
}
ReactDOM.createRoot(document.getElementById("root")!).render(<Harness />);
