// 개발용 연습 화면 — 손자리의 컴퓨터 「폴더」 갈래를 본체 없이 띄워 본다(12-07). 앱 빌드에는 안 들어간다.
// ?scene=md|diff|diffall|secret|code|empty  &lang=en  &w=760(칸 폭 px)  &mode=cowork&stage=1  &h=800  &wide=1
import ReactDOM from "react-dom/client";
import "../styles.css";
import "../workspace.css";
import { ComputerPane } from "../workspace/ComputerPane";
import type { JarvisClient } from "../backend";
import type { FilePreview, FolderItem, FolderListing } from "../workspace/folder";
import { setLangForTest } from "../i18n";

const query = new URLSearchParams(location.search);
if (query.get("lang") === "en") setLangForTest("en");
const scene = query.get("scene") ?? "md";
const width = Number(query.get("w") ?? 760);
const mode = query.get("mode") === "cowork" ? "cowork" : "code"; // cowork + stage=1 이면 넓은 무대 폭(시안과 같은 760px)
// wide=1: 무대(넓은 칸)처럼 안쪽 폭 468px 고정을 풀어 시안과 같은 760px 두 칸 배치를 본다.
if (query.get("wide") === "1") {
  const style = document.createElement("style");
  style.textContent = ".computer-inner { width: 100% !important; }";
  document.head.append(style);
}
const NOW = Math.floor(Date.now() / 1000);

const f = (name: string, path: string, over: Partial<FolderItem> = {}): FolderItem =>
  ({ name, path, type: "file", size: 2048, modified: NOW - 120, noisy: false, secret: false, change: null, blocked: null, ...over });
const d = (name: string, path: string, over: Partial<FolderItem> = {}) => f(name, path, { type: "dir", size: null, ...over });
const L = (path: string, items: FolderItem[]): FolderListing => ({ root: "D:\\work\\shop-app", path, items, count: items.length, total: items.length, truncated: false, limit: 2000 });

const TREE: Record<string, FolderListing> = {
  "": L("", [
    d(".git", ".git", { noisy: true }), d("node_modules", "node_modules", { noisy: true }), d("docs", "docs", { has_change: true }),
    d("src", "src", { has_change: true }), d("tests", "tests"), d("ui", "ui"),
    f("README.md", "README.md"), f("pyproject.toml", "pyproject.toml"), f(".env", ".env", { secret: true }),
  ]),
  docs: L("docs", [f("설계.md", "docs/설계.md", { change: "modified", size: 4300 }), f("회의록_1205.md", "docs/회의록_1205.md")]),
  src: L("src", [f("app.py", "src/app.py", { change: "modified" }), f("auth.py", "src/auth.py", { change: "new" }), f("models.py", "src/models.py")]),
};
const base = { root: "D:\\work\\shop-app", reason: "", truncated: false, secrets_hidden: 0, before: null, has_before: false, modified: NOW - 60 };
const PREVIEWS: Record<string, FilePreview> = {
  "docs/설계.md": { ...base, path: "docs/설계.md", name: "설계.md", size: 4300, kind: "markdown", language: "markdown", change: "modified", content:
    "## 쇼핑 앱 설계\n\n주문 · 결제 · 회원 세 덩어리로 나눈다. 각 덩어리는 따로 시험한다.\n\n### 로그인 흐름\n\n이메일 확인 뒤 `auth.py` 가 토큰을 만들고, 만료는 `7일`.\n\n| 단계 | 하는 일 |\n|---|---|\n| 1 | 이메일 · 비밀번호 받기 |\n| 2 | 확인 메일 보내기 |\n| 3 | 토큰 발급 |\n" },
  "src/app.py": { ...base, path: "src/app.py", name: "app.py", size: 612, kind: "code", language: "python", change: "modified", has_before: true,
    before: "from flask import Flask\n\napp = Flask(__name__)\n# TODO 로그인\n\n@app.get(\"/\")\ndef home():\n    return \"ok\"\n",
    content: "from flask import Flask\nfrom .auth import login_bp\n\napp = Flask(__name__)\napp.register_blueprint(login_bp)\n\n@app.get(\"/\")\ndef home():\n    return \"ok\"\n" },
  "src/models.py": { ...base, path: "src/models.py", name: "models.py", size: 300, kind: "code", language: "python", change: null,
    content: "from dataclasses import dataclass\n\n\n@dataclass\nclass User:\n    email: str\n    name: str = \"\"\n\n    def label(self) -> str:\n        return self.name or self.email\n" },
  ".env": { ...base, path: ".env", name: ".env", size: 80, kind: "secret", reason: "secret_file", language: "", content: "", change: null },
};

const steps = [{ step: 1, tool: "local_apply_edit", ok: true, status: "completed", error: "", kind: "code", title: "app.py", at: 1, took_ms: 0, truncated: false }];
const known: Record<string, unknown> = {
  listSteps: async () => ({ job_id: "j1", count: 1, items: steps }),
  getStep: async () => null,
  listFiles: async (_r: string, path = "") => TREE[path] ?? L(path, []),
  previewFile: async (_r: string, path: string) => PREVIEWS[path],
  openFileOnPc: async () => ({ ok: true }),
};
const client = new Proxy(known, { get: (t, k) => (k in t ? t[k as string] : async () => ({})) }) as unknown as JarvisClient;

const click = (selector: string, text?: string) => {
  const els = [...document.querySelectorAll<HTMLElement>(selector)];
  (text ? els.find((el) => el.textContent?.includes(text)) : els[0])?.click();
};
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

ReactDOM.createRoot(document.getElementById("root")!).render(
  <div style={{ display: "flex", justifyContent: "flex-end", height: Number(query.get("h") ?? 800), width }}>
    <ComputerPane client={client} open live={false} jobId="j1" progress={[]} plan={[]} elapsedLabel="12s" onCancel={() => undefined}
      mode={mode} frameMode={mode} codeWorkspace="D:\work\shop-app" projectFolder="D:\work\shop-app"
      stage={query.get("stage") === "1"} stageWidth={width} />
  </div>,
);

void (async () => {
  await wait(900);
  click('[data-tab="folder"]');
  if (scene === "empty") return;
  await wait(300);
  if (scene === "md") { click(".fold-row", "docs"); await wait(250); click(".fold-row", "설계.md"); }
  if (scene === "diff" || scene === "diffall" || scene === "code") {
    click(".fold-row", "src"); await wait(250);
    click(".fold-row", scene === "code" ? "models.py" : "app.py"); await wait(250);
    if (scene === "diffall") click(".fold-seg button:nth-child(2)");
  }
  if (scene === "secret") click(".fold-row", ".env");
})();
