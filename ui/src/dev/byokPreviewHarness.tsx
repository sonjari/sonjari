// 개발용 연습 화면 — 설정 › 모델 › 「내 API 키로 빠르게」 칸을 본체 없이 띄워 본다. 앱 빌드에는 안 들어간다(12-07).
// 가짜 백엔드가 상태를 들고 있어 단추가 실제로 눌린다.
//   ?lang=en            영어
//   ?scene=start        (기본) 처음 화면
//   ?scene=on           Kilo → 오픈라우터가 켜져 있고 Kilo 가 한도로 쉬는 중 · 오픈라우터 키 정보 있음
//   ?scene=kilo         Kilo 만 켜짐
//   ?login=hold         오픈라우터 로그인이 끝나지 않고 기다리는 화면에 머문다 (기본: 1.5초 뒤 done)
//   ?login=fail         오픈라우터 로그인이 실패한다
import ReactDOM from "react-dom/client";
import "../styles.css";
import "../workspace.css";
import "../setup/setup.css";
import { ByokSection } from "../workspace/ByokSection";
import type { ByokProvider, ByokStatus, SetupApi } from "../setup/setupApi";
import { setLangForTest } from "../i18n";

const query = new URLSearchParams(location.search);
if (query.get("lang") === "en") setLangForTest("en");
const scene = query.get("scene") ?? "start";
const loginMode = query.get("login") ?? "auto";

const base = {
  enabled: false, version: 1, selection: null, has_openrouter_key: false,
  recommendations: [
    { id: "qwen/qwen4-35b-a3b", name: "Qwen4 35B-A3B", input: "0.06", cached: "0.003", output: "0.36" },
    { id: "deepseek/deepseek-v4.1-flash", name: "DeepSeek V4.1 Flash", input: "0.05", cached: "0.018", output: "0.48" },
  ],
  free_models: [
    { id: "kilo-auto/free", name: "무료 자동 · Kilo", provider: "kilo", needs_key: false },
    { id: "nvidia/nemotron-3-ultra-550b-a55b:free", name: "Nemotron 3 Ultra 무료 · OpenRouter", provider: "openrouter", needs_key: true },
  ],
  free_chain: [] as ByokProvider[], free_cooldowns: { kilo: null, openrouter: null }, openrouter_key_info: null,
} as unknown as ByokStatus;

const soon = Date.now() / 1000 + 47 * 60;
let state: ByokStatus = scene === "on"
  ? { ...base, enabled: true, has_openrouter_key: true, free_chain: ["kilo", "openrouter"], free_cooldowns: { kilo: soon, openrouter: null },
      selection: { endpoint: "k", model: "kilo-auto/free", custom: false },
      openrouter_key_info: { limit: null, usage: 0, limit_remaining: null, is_free_tier: false, checked_at: 1, free_daily: { used: 12, limit: 1000, remaining: 988 } } }
  : scene === "kilo"
    ? { ...base, enabled: true, free_chain: ["kilo"], selection: { endpoint: "k", model: "kilo-auto/free", custom: false } }
    : base;
let loginPolls = 0;

const api = {
  byokStatus: async () => state,
  byokTest: async () => ({ text: true, tools: true }),
  byokSet: async (body: { enabled: boolean; chain?: ByokProvider[] }) => {
    state = body.enabled
      ? { ...state, enabled: true, free_chain: body.chain ?? [], selection: { endpoint: "k", model: "kilo-auto/free", custom: false } }
      : { ...state, enabled: false, free_chain: [] };
    return state;
  },
  openrouterLogin: async () => { loginPolls = 0; return { state: "waiting" as const }; },
  openrouterLoginStatus: async () => {
    loginPolls += 1;
    if (loginMode === "hold") return { state: "waiting" as const };
    if (loginMode === "fail") return { state: "failed" as const, error: "exchange_403" };
    state = { ...state, has_openrouter_key: true };
    return { state: "done" as const };
  },
  openrouterKeyInfo: async () => state,
  openrouterDisconnect: async () => {
    const chain = (state.free_chain ?? []).filter((id) => id !== "openrouter");
    state = { ...state, has_openrouter_key: false, openrouter_key_info: null, enabled: chain.length > 0, free_chain: chain };
    return state;
  },
} as unknown as SetupApi;

ReactDOM.createRoot(document.getElementById("root")!).render(
  <div className="settings-content"><ByokSection api={api} /></div>,
);

// ?steps=무료로 바로 시작|동의하고 시작 — 단추 이름이 이것으로 시작하는 것을 차례로 누른다(화면 사진을 찍을 때 쓴다).
const steps = (query.get("steps") ?? "").split("|").filter(Boolean);
steps.forEach((label, index) => {
  window.setTimeout(() => {
    [...document.querySelectorAll("button")].find((b) => b.textContent?.startsWith(label))?.click();
  }, 500 + index * 600);
});
