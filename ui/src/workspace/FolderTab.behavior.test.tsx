// @vitest-environment jsdom
/**
 * 「폴더」 칸 (12-07) — 나무 펼치기 · 미리보기 종류 · 고침/새로 표시 · 전후 비교 · 영어 화면에 한국어 없음.
 * 백엔드는 `tests/test_file_browser_1207.py` 가 지킨다. 여기서는 화면이 그 답을 제대로 그리는지만 본다.
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { JarvisClient } from "../backend";
import { setLangForTest } from "../i18n";
import { FolderTab } from "./FolderTab";
import { changedLineCount, changedOnly, diffLines, extLabel, isContentSearch, nameMatches, sizeLabel } from "./folder";
import type { FilePreview, FolderItem, FolderListing } from "./folder";

let root: Root;
let host: HTMLDivElement;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  setLangForTest("ko");
});

const item = (name: string, path: string, over: Partial<FolderItem> = {}): FolderItem => ({
  name, path, type: "file", size: 120, modified: 1_796_000_000, noisy: false, secret: false, change: null, blocked: null, ...over,
});
const dir = (name: string, path: string, over: Partial<FolderItem> = {}) => item(name, path, { type: "dir", size: null, ...over });
const listing = (path: string, items: FolderItem[], over: Partial<FolderListing> = {}): FolderListing => ({
  root: "D:/work/shop-app", path, items, count: items.length, total: items.length, truncated: false, limit: 2000, ...over,
});
const preview = (over: Partial<FilePreview>): FilePreview => ({
  root: "D:/work/shop-app", path: "a.txt", name: "a.txt", size: 100, modified: 1_796_000_000, kind: "text", reason: "",
  language: "", content: "", truncated: false, secrets_hidden: 0, change: null, before: null, has_before: false, ...over,
});

const TREE: Record<string, FolderListing> = {
  "": listing("", [
    dir(".git", ".git", { noisy: true }), dir("node_modules", "node_modules", { noisy: true }),
    dir("src", "src", { has_change: true }), item("README.md", "README.md"),
    item(".env", ".env", { secret: true }), item("door", "door", { type: "dir", size: null, blocked: "link_outside" }),
  ]),
  src: listing("src", [
    item("app.py", "src/app.py", { change: "modified" }), item("auth.py", "src/auth.py", { change: "new" }),
    item("models.py", "src/models.py"),
  ]),
};

function fakeClient(previews: Record<string, FilePreview>, over: Partial<JarvisClient> = {}) {
  const calls = { list: [] as string[], preview: [] as string[], open: [] as Array<[string, boolean]> };
  const client = {
    listFiles: vi.fn(async (_root: string, path = "") => { calls.list.push(path); return structuredClone(TREE[path] ?? listing(path, [])); }),
    previewFile: vi.fn(async (_root: string, path: string) => {
      calls.preview.push(path);
      if (!previews[path]) throw new Error("path_not_found");
      return structuredClone(previews[path]);
    }),
    openFileOnPc: vi.fn(async (_root: string, path: string, reveal = false) => { calls.open.push([path, reveal]); return { ok: true }; }),
    ...over,
  } as unknown as JarvisClient;
  return { client, calls };
}

async function mount(client: JarvisClient, props: Partial<{ root: string; jobId: string; refreshKey: number }> = {}) {
  await act(async () => {
    root.render(<FolderTab client={client} root={props.root ?? "D:/work/shop-app"} jobId={props.jobId ?? "j1"} refreshKey={props.refreshKey ?? 0} />);
  });
  await act(async () => { await Promise.resolve(); });
}

const rowOf = (name: string) =>
  [...host.querySelectorAll<HTMLButtonElement>(".fold-row")].find((row) => row.querySelector(".fold-name")?.textContent === name)!;
const click = async (el: Element) => { await act(async () => { (el as HTMLElement).click(); }); await act(async () => { await Promise.resolve(); }); };

describe("나무", () => {
  it("처음엔 한 층만 읽고, 폴더를 눌러야 그 안을 읽는다", async () => {
    const { client, calls } = fakeClient({});
    await mount(client);
    expect(calls.list).toEqual([""]);
    expect(host.textContent).not.toContain("app.py");

    await click(rowOf("src"));

    expect(calls.list).toEqual(["", "src"]);
    expect(host.textContent).toContain("app.py");
    expect(rowOf("src").getAttribute("aria-expanded")).toBe("true");
    await click(rowOf("src"));
    expect(host.textContent).not.toContain("app.py");
  });

  it("잡음 폴더는 흐리고, 비밀 파일은 잠금 표시, 링크 탈출은 눌리지 않는다", async () => {
    const { client } = fakeClient({});
    await mount(client);
    expect(rowOf(".git").className).toContain("dim");
    expect(rowOf("node_modules").className).toContain("dim");
    expect(rowOf(".env").textContent).toContain("비밀 · 안 보임");
    expect(rowOf("door").disabled).toBe(true);
    expect(rowOf("src").className).not.toContain("dim");
  });

  it("고침 · 새로 표시가 붙고, 접힌 폴더에는 바뀐 것 있음이 붙는다", async () => {
    const { client } = fakeClient({});
    await mount(client);
    expect(rowOf("src").textContent).toContain("바뀐 것 있음");
    await click(rowOf("src"));
    expect(rowOf("app.py").textContent).toContain("고침");
    expect(rowOf("auth.py").textContent).toContain("새로");
    expect(rowOf("models.py").textContent).not.toMatch(/고침|새로/);
    expect(rowOf("src").textContent).not.toContain("바뀐 것 있음");
  });

  it("이름 거르기는 열어 둔 폴더에서 맞는 것만 보이고, ? 는 안 찾기가 다음 판이라고 말한다", async () => {
    const { client } = fakeClient({});
    await mount(client);
    await click(rowOf("src"));
    const input = host.querySelector<HTMLInputElement>(".fold-search input")!;
    const type = async (value: string) => act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });

    await type("auth");
    expect([...host.querySelectorAll(".fold-name")].map((el) => el.textContent)).toEqual(["auth.py"]);
    await type("?TODO");
    expect(host.textContent).toContain("파일 안 찾기는 다음 판에서 열립니다");
    await type("");
    expect(host.textContent).not.toContain("파일 안 찾기는 다음 판");
  });

  it("한 층이 잘렸으면 그렇다고 말한다", async () => {
    const cut = { "": listing("", [item("a.txt", "a.txt")], { truncated: true, total: 2500 }) };
    const client = { listFiles: vi.fn(async () => cut[""]), previewFile: vi.fn(), openFileOnPc: vi.fn() } as unknown as JarvisClient;
    await mount(client);
    expect(host.textContent).toContain("처음 2,000개만 보입니다");
  });

  it("허락 밖 폴더면 이유를 사람 말로 보인다", async () => {
    const client = { listFiles: vi.fn(async () => { throw new Error("root_not_allowed"); }), previewFile: vi.fn(), openFileOnPc: vi.fn() } as unknown as JarvisClient;
    await mount(client);
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("허락된 곳이 아니라");
  });

  it("프로젝트 폴더가 없으면 안내만 보이고 서버를 부르지 않는다", async () => {
    const { client } = fakeClient({});
    await mount(client, { root: "" });
    expect(host.textContent).toContain("프로젝트 폴더를 정하면");
    expect(client.listFiles).not.toHaveBeenCalled();
  });
});

describe("미리보기", () => {
  const PV: Record<string, FilePreview> = {
    "README.md": preview({ path: "README.md", name: "README.md", kind: "markdown", content: "# 쇼핑 앱 설계\n\n주문 · 결제 · 회원\n" }),
    "src/models.py": preview({ path: "src/models.py", name: "models.py", kind: "code", language: "python", content: "def f():\n    return 1\n" }),
    "src/auth.py": preview({ path: "src/auth.py", name: "auth.py", kind: "code", language: "python", content: "x = 1\n", change: "new" }),
    "notes.docx": preview({ path: "notes.docx", name: "notes.docx", kind: "document", content: "계약서 제1조 목적" }),
    "pic.png": preview({ path: "pic.png", name: "pic.png", kind: "image", mime: "image/png", data_base64: "AAAA" }),
    ".env": preview({ path: ".env", name: ".env", kind: "secret", reason: "secret_file" }),
    "big.bin": preview({ path: "big.bin", name: "big.bin", kind: "none", reason: "too_large", size: 3_000_000 }),
    "src/app.py": preview({
      path: "src/app.py", name: "app.py", kind: "code", language: "python", change: "modified", has_before: true,
      before: "a\nb\nc\nd\ne\nf\ng\nh\n# TODO 로그인\nz\n", content: "a\nb\nc\nd\ne\nf\ng\nh\nfrom .auth import login_bp\nz\n",
    }),
    "src/lost.py": preview({ path: "src/lost.py", name: "lost.py", kind: "code", language: "python", change: "modified", has_before: false, content: "y = 2\n" }),
  };
  const extra = (names: string[]) => names.map((name) => item(name, name));
  const open = async (path: string, name: string = path) => {
    const { client, calls } = fakeClient(PV);
    TREE[""].items.push(...extra(["notes.docx", "pic.png", "big.bin"]));
    TREE.src.items.push(item("lost.py", "src/lost.py", { change: "modified" }));
    await mount(client);
    if (path.startsWith("src/")) await click(rowOf("src"));
    await click(rowOf(name.split("/").pop()!));
    return { client, calls };
  };
  afterEach(() => {
    TREE[""].items = TREE[""].items.filter((entry) => !["notes.docx", "pic.png", "big.bin"].includes(entry.name));
    TREE.src.items = TREE.src.items.filter((entry) => entry.name !== "lost.py");
  });

  it("md 는 문서 모양(제목이 제목으로)", async () => {
    await open("README.md");
    expect(host.querySelector(".fold-md h1, .fold-md h2")?.textContent).toContain("쇼핑 앱 설계");
  });

  it("코드는 줄 번호 + 색칠", async () => {
    await open("src/models.py");
    const lines = [...host.querySelectorAll(".obs-code > div")];
    expect(lines.length).toBeGreaterThanOrEqual(2);
    expect(lines[0].querySelector("i")?.textContent).toBe("1");
    expect(host.querySelector(".obs-code .t-keyword")?.textContent).toBe("def");
  });

  it("문서는 본문 글 · 그림은 그대로 · 큰 파일과 비밀 파일은 본문이 없다", async () => {
    await open("notes.docx");
    expect(host.querySelector(".fold-doc")?.textContent).toContain("제1조 목적");
    await click(rowOf("pic.png"));
    expect(host.querySelector<HTMLImageElement>(".fold-image img")?.getAttribute("src")).toBe("data:image/png;base64,AAAA");
    await click(rowOf("big.bin"));
    expect(host.textContent).toContain("1MB가 넘는 파일은 미리보기를 하지 않습니다");
    expect(host.querySelector(".fold-code, .fold-doc, .fold-md")).toBeNull();
    await click(rowOf(".env"));
    expect(host.textContent).toContain("비밀이 든 파일이라 미리보기를 하지 않습니다");
    expect([...host.querySelectorAll<HTMLButtonElement>(".fold-btn")].every((button) => button.disabled)).toBe(true); // 열기 · 폴더에서 보기 둘 다 막힘(서버도 거절한다)
  });

  it("고침 파일은 사본이 있으면 전/후를 나란히, 바뀐 곳만 · 전체 토글", async () => {
    await open("src/app.py");
    expect(host.textContent).toContain("고치기 전");
    expect(host.textContent).toContain("고친 뒤");
    const rows = host.querySelectorAll(".fold-diff-row");
    expect(rows.length).toBeLessThan(10);
    expect(host.querySelector(".fold-gap")?.textContent).toContain("줄 건너뜀");
    expect(host.querySelector(".fold-cell.del")?.textContent).toContain("TODO 로그인");
    expect(host.querySelector(".fold-cell.add")?.textContent).toContain("login_bp");
    expect(host.querySelector(".fold-meta")?.textContent).toContain("줄 1개 바뀜");

    const whole = [...host.querySelectorAll<HTMLButtonElement>(".fold-seg button")].find((b) => b.textContent === "전체")!;
    await click(whole);
    expect(host.querySelectorAll(".fold-diff-row").length).toBe(10);
    expect(host.querySelector(".fold-gap")).toBeNull();
    expect(whole.getAttribute("aria-pressed")).toBe("true");
  });

  it("사본이 없으면 전후를 지어내지 않고 지금 내용 + 안내만", async () => {
    await open("src/lost.py");
    expect(host.querySelector(".fold-diff")).toBeNull();
    expect(host.textContent).toContain("고치기 전 사본이 없어 지금 내용만");
    expect(host.querySelector(".obs-code")?.textContent).toContain("y = 2");
  });

  it("새 파일은 전후 없이 그냥 보인다", async () => {
    await open("src/auth.py");
    expect(host.querySelector(".fold-diff")).toBeNull();
    expect(host.querySelector(".obs-code")?.textContent).toContain("x = 1");
  });

  it("편집기로 열기 · 폴더에서 보기가 서버를 부른다", async () => {
    const { calls } = await open("README.md");
    const buttons = [...host.querySelectorAll<HTMLButtonElement>(".fold-btn")];
    await click(buttons.find((b) => b.textContent?.includes("편집기로 열기"))!);
    await click(buttons.find((b) => b.textContent?.includes("폴더에서 보기"))!);
    expect(calls.open).toEqual([["README.md", false], ["README.md", true]]);
  });

  it("미리보기 도중 파일이 사라지면 사람 말로 알린다", async () => {
    const { client } = fakeClient({});
    await mount(client);
    await click(rowOf("README.md"));
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("사라졌습니다");
  });

  it("걸음이 늘어(refreshKey) 다시 읽어도 고른 파일은 그대로", async () => {
    const { client, calls } = fakeClient(PV);
    await mount(client);
    await click(rowOf("README.md"));
    await act(async () => {
      root.render(<FolderTab client={client} root="D:/work/shop-app" jobId="j1" refreshKey={3} />);
    });
    await act(async () => { await Promise.resolve(); });
    expect(calls.list.filter((p) => p === "").length).toBe(2);
    expect(calls.preview.filter((p) => p === "README.md").length).toBe(2);
    expect(host.querySelector(".fold-md")?.textContent).toContain("쇼핑 앱 설계");
  });
});

describe("영어 화면", () => {
  it("영어로 바꾸면 한글이 한 글자도 남지 않는다(파일 이름 · 파일 내용 제외)", async () => {
    setLangForTest("en");
    const PV = {
      "src/app.py": preview({
        path: "src/app.py", name: "app.py", kind: "code", language: "python", change: "modified", has_before: true,
        before: "a\nb\n", content: "a\nc\n",
      }),
      ".env": preview({ path: ".env", name: ".env", kind: "secret", reason: "secret_file" }),
      "src/lost.py": preview({ path: "src/lost.py", name: "lost.py", kind: "code", change: "modified", content: "q\n", secrets_hidden: 2, truncated: true }),
    };
    TREE.src.items.push(item("lost.py", "src/lost.py", { change: "modified" }));
    const { client } = fakeClient(PV);
    await mount(client);
    const chrome = () => host.textContent ?? "";
    const hangul = /[\uac00-\ud7a3]/;
    expect(chrome()).not.toMatch(hangul);
    expect(chrome()).toContain("Secret · hidden");
    await click(rowOf("src"));
    expect(chrome()).toContain("Edited");
    expect(chrome()).toContain("New");
    for (const name of ["app.py", "lost.py", ".env"]) {
      await click(rowOf(name));
      expect(chrome(), name).not.toMatch(hangul);
    }
    expect(chrome()).toContain("No preview for a file that holds secrets");
    await click(rowOf("app.py"));
    expect(chrome()).toContain("Before");
    expect(chrome()).toContain("Open in editor");
    TREE.src.items = TREE.src.items.filter((entry) => entry.name !== "lost.py");
    const input = host.querySelector<HTMLInputElement>(".fold-search input")!;
    expect(input.placeholder).not.toMatch(hangul);
  });
});

describe("판정 함수", () => {
  it("전후 비교: 바뀐 줄만 짝지어 한 행으로 · 같은 줄은 양쪽 번호가 이어진다", () => {
    const rows = diffLines("a\nb\nc\n", "a\nB\nc\nd\n");
    expect(rows.map((row) => row.kind)).toEqual(["same", "mod", "same", "add"]);
    expect(rows[1].left).toEqual({ n: 2, text: "b" });
    expect(rows[1].right).toEqual({ n: 2, text: "B" });
    expect(rows[3].left).toBeNull();
    expect(changedLineCount(rows)).toBe(2);
  });

  it("전후 비교: 지우기만 · 더하기만 · 줄바꿈 방식이 달라도 같은 줄", () => {
    expect(diffLines("a\nb\n", "a\n").map((row) => row.kind)).toEqual(["same", "del"]);
    expect(diffLines("a\n", "a\nb\n").map((row) => row.kind)).toEqual(["same", "add"]);
    expect(changedLineCount(diffLines("a\r\nb\r\n", "a\nb\n"))).toBe(0);
    expect(diffLines("", "")).toEqual([]);
  });

  it("바뀐 곳만: 앞뒤 2줄만 남기고 나머지는 건너뜀 개수로", () => {
    const before = Array.from({ length: 30 }, (_, i) => `l${i}`).join("\n");
    const after = before.replace("l15", "L15");
    const view = changedOnly(diffLines(before, after));
    expect(view.filter((row) => "gap" in row)).toEqual([{ gap: 13 }, { gap: 12 }]);
    expect(view.length).toBe(1 + 5 + 1);
  });

  it("아주 큰 바뀜도 멈추지 않는다(표 크기 상한)", () => {
    const a = Array.from({ length: 3000 }, (_, i) => `a${i}`).join("\n");
    const b = Array.from({ length: 3000 }, (_, i) => `b${i}`).join("\n");
    expect(diffLines(a, b).length).toBe(3000);
  });

  it("작은 도우미들", () => {
    expect(sizeLabel(512)).toBe("512B");
    expect(sizeLabel(4300)).toBe("4.2KB");
    expect(sizeLabel(2 * 1024 * 1024)).toBe("2.0MB");
    expect(nameMatches("App.PY", "app")).toBe(true);
    expect(nameMatches("app.py", "zzz")).toBe(false);
    expect(isContentSearch(" ?foo")).toBe(true);
    expect(extLabel("a.py")).toBe("py");
    expect(extLabel("README.md")).toBe("");
    expect(extLabel(".gitignore")).toBe("");
    expect(extLabel("pyproject.toml")).toBe(""); // 「tom」 처럼 잘린 글자를 내지 않는다
  });
});
