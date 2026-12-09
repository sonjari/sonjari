// 개발용 연습 화면 — 머리의 모델 칩이 내 PC / 무료 클라우드 / 유료 클라우드일 때 어떻게 보이고, 바뀔 때 어떻게 움직이는지 본체 없이 본다.
// 앱 빌드에는 안 들어간다(12-07). ?lang=en  · 「중간에서 멈추기」는 연출의 한가운데 프레임을 잡아 사진을 찍으려는 개발용 단추다.
import { useEffect, useMemo, useState } from "react";
import ReactDOM from "react-dom/client";
import "../styles.css";
import "../workspace.css";
import "../setup/setup.css";
import { LocalModelPicker } from "../workspace/LocalModelPicker";
import type { ByokStatus, ModelPickerView, SetupApi } from "../setup/setupApi";
import { setLangForTest } from "../i18n";

const query = new URLSearchParams(location.search);
if (query.get("lang") === "en") setLangForTest("en");

const VIEW: ModelPickerView = {
  role: "chat", current: "qwen4-35b-a3b", budget_gb: 23.5, satellite: false, pulls: {},
  models: [
    { tag: "qwen4-35b-a3b", name: "Qwen4 35B-A3B", vendor: "Alibaba", listed: true, installed: true, fits: true, size_gb: 23, num_ctx: 131072, vision: true,
      roles: ["chat", "code"], grade: { model: "x", measured: true, label: "사슬 벤치 실측", detail: "" }, current: true, blocked: "" },
  ],
};
const base: ByokStatus = {
  enabled: false, version: 1, selection: null, has_openrouter_key: false,
  recommendations: [{ id: "qwen/qwen4-35b-a3b", name: "Qwen4 35B-A3B", input: "0.06", cached: "0.003", output: "0.36" }],
  free_models: [
    { id: "kilo-auto/free", name: "무료 자동 · Kilo", provider: "kilo", needs_key: false },
    { id: "nvidia/nemotron-3-ultra-550b-a55b:free", name: "Nemotron 3 Ultra 무료 · OpenRouter", provider: "openrouter", needs_key: true },
  ],
};
type Mode = "local" | "free" | "paid" | "custom";
function statusFor(mode: Mode): ByokStatus {
  if (mode === "local") return base;
  const selection = mode === "free" ? { endpoint: "https://api.kilo.ai", model: "kilo-auto/free", custom: false }
    : mode === "paid" ? { endpoint: "https://openrouter.ai/api/v1/chat/completions", model: "qwen/qwen4-35b-a3b", custom: false }
    : { endpoint: "https://llm.example.com/v1/chat/completions", model: "my-model-1", custom: true };
  return { ...base, enabled: true, selection };
}
function makeApi(get: () => Mode): SetupApi {
  return {
    modelPicker: async () => VIEW,
    contextStatus: async () => ({ chat_model: "qwen4-35b-a3b", num_ctx: 131072, ceilings: {}, measuring: false, live: null, global: { value: "", ours: false }, watch: { state: "steady" } }),
    byokStatus: async () => statusFor(get()),
  } as unknown as SetupApi;
}

// 중간 프레임 잡기용: 연출이 끝나는 타이머(380ms)를 잡아 두었다가 「이어서」에서 푼다.
const held: Array<() => void> = [];
let freeze = false;
const nativeTimeout = window.setTimeout.bind(window);
window.setTimeout = ((fn: TimerHandler, ms?: number, ...rest: unknown[]) => {
  if (freeze && ms === 380 && typeof fn === "function") { held.push(fn as () => void); return 0; }
  return nativeTimeout(fn, ms, ...(rest as []));
}) as typeof window.setTimeout;

const cell = (title: string, children: React.ReactNode, note?: string) => (
  <div style={{ display: "grid", gridTemplateColumns: "150px 1fr", alignItems: "center", gap: 16, padding: "10px 0", borderBottom: "1px solid rgb(40 36 32)" }}>
    <span style={{ color: "rgb(145 139 130)", fontSize: 12 }}>{title}</span>
    <div><div className="workspace-status" style={{ display: "flex", gap: 12, alignItems: "center" }}>{children}</div>
      {note && <div style={{ color: "rgb(145 139 130)", fontSize: 11, marginTop: 6, maxWidth: 560, lineHeight: 1.5 }}>{note}</div>}</div>
  </div>
);

function Fixed({ mode, onOpenSettings, label = "Qwen4 35B-A3B" }: { mode: Mode; onOpenSettings?: () => void; label?: string }) {
  const api = useMemo(() => makeApi(() => mode), [mode]);
  return <LocalModelPicker api={api} role="chat" label={label} context="Qwen4 35B-A3B · 창 128K" onOpenSettings={onOpenSettings} />;
}

function Live() {
  const [mode, setMode] = useState<Mode>("local");
  const [ref] = useState({ mode: "local" as Mode });
  ref.mode = mode;
  const api = useMemo(() => makeApi(() => ref.mode), [ref]);
  const flip = (next: Mode) => { ref.mode = next; setMode(next); window.dispatchEvent(new Event("ontelic:model-changed")); };
  useEffect(() => { (window as unknown as { flip: (m: Mode) => void }).flip = flip; });
  const go = (freezeMid: boolean) => {
    freeze = freezeMid;
    flip(ref.mode === "local" ? "free" : "local");
    // 옛 얼굴이 나타나는 순간(연출 시작)부터 90ms 뒤에 멈춘다 — 상태를 읽는 시간이 들쭉날쭉해서 고정 시각 대신 신호를 기다린다.
    if (freezeMid) {
      const wait = () => {
        if (!document.querySelector(".chip-face-old")) { nativeTimeout(wait, 8); return; }
        nativeTimeout(() => document.getAnimations().forEach((a) => a.pause()), Number(query.get("mid")) || 90);
      };
      wait();
    }
  };
  const resume = () => {
    freeze = false;
    document.getAnimations().forEach((a) => a.play());
    held.splice(0).forEach((fn) => fn());
  };
  const btn: React.CSSProperties = { height: 28, padding: "0 12px", borderRadius: 8, border: "1px solid rgb(40 36 32)", background: "rgb(27 24 21)", color: "rgb(232 228 220)", cursor: "pointer", fontSize: 12 };
  return (
    <div>
      <div className="workspace-status" style={{ display: "flex", gap: 12, alignItems: "center", justifyContent: "flex-end", marginBottom: 12, position: "relative", zIndex: 20 }}>
        <LocalModelPicker api={api} role="chat" label="Qwen4 35B-A3B" context="Qwen4 35B-A3B · 창 128K" onOpenSettings={() => alert("설정 › 모델 열기")} />
      </div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button style={btn} id="toggle" onClick={() => go(false)}>전환 재생 (내 PC ⇄ 무료)</button>
        <button style={btn} id="freeze" onClick={() => go(true)}>전환 중간에서 멈추기</button>
        <button style={btn} id="resume" onClick={resume}>이어서</button>
        <button style={btn} onClick={() => flip("paid")}>유료로</button>
        <button style={btn} onClick={() => flip("custom")}>직접 주소로</button>
      </div>
    </div>
  );
}

function Page() {
  return (
    <div style={{ color: "rgb(232 228 220)", fontFamily: "system-ui, sans-serif" }}>
      <h2 style={{ fontSize: 15, fontWeight: 600, margin: "0 0 4px" }}>머리의 모델 칩</h2>
      <p style={{ color: "rgb(145 139 130)", fontSize: 12, margin: "0 0 14px" }}>맨 위 칩이 살아 있는 것(단추로 바꿈). 아래 줄은 상태별 고정 모습.</p>
      <Live />
      <div style={{ marginTop: 22 }}>
        {cell("내 PC 모델 (꺼짐)", <Fixed mode="local" />)}
        {cell("무료 · Kilo", <Fixed mode="free" />, "마우스를 올리면: 작업은 이 클라우드 모델로 돕니다(설정 › 모델 › 내 API 키로 빠르게). 무료 모델은 공급자가 기록 · 학습할 수 있습니다.")}
        {cell("유료 · 추천 모델", <Fixed mode="paid" />, "마우스를 올리면: 작업은 이 API 모델로 돕니다(설정 › 모델 › 내 API 키로 빠르게).")}
        {cell("직접 넣은 주소", <Fixed mode="custom" />)}
      </div>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(<Page />);
