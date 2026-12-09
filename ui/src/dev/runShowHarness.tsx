// 개발용 연습 화면 — 답 속 「▶ 실행」 단계(① 답 ② 확인 ③ 실행 중 ④ 끝 ⑤ 지움)를 본체 없이 띄워 본다. 앱 빌드에는 안 들어간다.
// ?lang=en 영어. 서버는 가짜 — 아무것도 실행하지 않는다.
import { useEffect, useRef } from "react";
import ReactDOM from "react-dom/client";
import "../styles.css";
import "../workspace.css";
import { MarkdownView } from "../MarkdownView";
import { setLangForTest } from "../i18n";
import type { Prepared, RunApi, RunResult } from "../runBlock/runApi";

const query = new URLSearchParams(location.search);
if (query.get("lang") === "en") setLangForTest("en");

const prepared = (command: string, category: Prepared["category"]): Prepared => ({
  ticket: "demo", expires_in_sec: 60, command, shell: "powershell", risk: category === "read" ? "L1" : "L2", category, high: category === "high",
});
const never = () => new Promise<RunResult>(() => undefined);
const done: RunResult = {
  ok: true, exit_code: 0, timed_out: false, took_ms: 3400,
  output: "Name                          MB\nsetup_vs2022.exe            3120\n영상_원본_1124.mp4           2048\nbackup_1101.zip              1530\n…",
};
function api(category: Prepared["category"], command: string, execute: () => Promise<RunResult>): RunApi {
  return {
    prepare: async () => prepared(command, category),
    execute: async () => execute(),
    settingsPages: async () => ["ms-settings:powersleep"],
    openSettings: async () => undefined,
  };
}

const LIST = "Get-ChildItem C:\\Users\\me\\Downloads -Recurse |\n  Sort-Object Length -Descending |\n  Select-Object -First 10 Name";
const frames: { label: string; md: string; api: RunApi; clicks: string[] }[] = [
  { label: "① 답이 왔을 때", clicks: [], api: api("read", LIST, async () => done),
    md: `C 드라이브가 꽉 찬 원인을 보려면 아래를 실행해 보세요. 화면 끄기 시간은 설정에서 바꾸는 게 가장 쉽습니다.\n\n\`\`\`powershell\n${LIST}\n\`\`\`\n\n전원 설정: ms-settings:powersleep` },
  { label: "② ▶ 를 누름", clicks: ["▶"], api: api("change", "powercfg /change monitor-timeout-ac 30", async () => done),
    md: "```powershell\npowercfg /change monitor-timeout-ac 30\n```" },
  { label: "③ 실행 중", clicks: ["▶", "지금 실행"], api: api("read", LIST, never), md: `\`\`\`powershell\n${LIST}\n\`\`\`` },
  { label: "④ 끝", clicks: ["▶", "지금 실행"], api: api("read", LIST, async () => done), md: `\`\`\`powershell\n${LIST}\n\`\`\`` },
  { label: "⑤ 지우는 명령 — 더 강한 확인", clicks: ["▶"], api: api("high", "Remove-Item C:\\Users\\me\\Downloads\\setup_vs2022.exe", async () => done),
    md: "```powershell\nRemove-Item C:\\Users\\me\\Downloads\\setup_vs2022.exe\n```" },
];

function Frame({ label, md, api: runApi, clicks }: (typeof frames)[number]) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const timers = clicks.map((text, index) => window.setTimeout(() => {
      const button = [...(ref.current?.querySelectorAll("button") ?? [])].find((b) => b.textContent?.includes(text) && !b.disabled);
      button?.click();
    }, 150 + index * 350));
    return () => timers.forEach(window.clearTimeout);
  }, [clicks]);
  return (
    <div className="frame" ref={ref} style={{ background: "rgb(var(--surface-2))", border: "1px solid rgb(var(--line))", borderRadius: 14, padding: 18 }}>
      <p style={{ fontSize: 12, color: "rgb(var(--text-4))", margin: "0 0 10px" }}>{label}</p>
      <MarkdownView className="workspace-markdown" runnable runApi={runApi}>{md}</MarkdownView>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 22, padding: 24, background: "rgb(var(--ground))", minHeight: "100vh", color: "rgb(var(--text-2))" }}>
    {frames.map((frame) => <Frame key={frame.label} {...frame} />)}
  </div>,
);
