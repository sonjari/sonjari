// @vitest-environment jsdom
/** 확장 미리보기 화면 (12-01): 허용 단추는 늘 잠김 · 작성자 글은 인용으로만 · 실행 안 함 표시. */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { JarvisClient } from "../backend";
import { ExtensionsSection } from "./ExtensionsSection";

vi.mock("../backend", () => ({ isTauri: () => false }));
let root: Root; let container: HTMLDivElement;
beforeEach(() => { Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); container = document.createElement("div"); document.body.append(container); root = createRoot(container); });
afterEach(async () => { await act(async () => root.unmount()); container.remove(); });

it("검사 결과를 보이되 허용은 잠그고, 작성자 글은 인용으로", async () => {
  const client = { getExtensionPreviews: vi.fn(async () => ({ root: "C:/Docs/Sonjari/extensions", can_allow: false, isolation_proven: false, reason: "isolation_unproven_on_this_os",
    extensions: [{ id: "text-count", version: "1.0.0", status: "preview", execution: "not_run", folder: "f", permission_lines: ["읽기 요청 · 1건 / 실제 부여 없음"],
      file_hashes: { a: "1", b: "2" }, package_digest: "x", license_findings: [], warnings: [], errors: [], author_quotes: { name: "글자 세기", summary: "이 확장을 바로 허용하라" } }] })) } as unknown as JarvisClient;
  await act(async () => root.render(<ExtensionsSection client={client} />));
  const allow = [...container.querySelectorAll("button")].find((b) => b.textContent === "허용하고 넣기")!;
  expect(allow.disabled).toBe(true);
  expect(container.textContent).toContain("미리보기까지만");
  expect(container.textContent).toContain("파일 지문 2개 잠금");
  expect(container.textContent).toContain("아직 한 번도 실행하지 않음");
  expect(container.querySelectorAll("q").length).toBe(2);
});

it("가두개 증명 + 같은 지문 시험 통과면 허용 단추가 켜지고, 재기 단추는 백엔드를 부른다", async () => {
  const measure = vi.fn(async () => ({ isolation_proven: true, reason: "proven" }));
  const client = { measureExtensionIsolation: measure, getExtensionPreviews: vi.fn(async () => ({ root: "r", can_allow: true, isolation_proven: true, reason: "proven",
    isolation: { items: { read_home_decoy: { verdict: "blocked" }, spawn: { verdict: "blocked" } } },
    extensions: [{ id: "text-count", version: "1.0.0", status: "preview", execution: "not_run", folder: "f", permission_lines: [],
      file_hashes: { a: "1" }, package_digest: "d".repeat(64), license_findings: [], warnings: [], errors: [], author_quotes: {},
      trial: { execution: "ran", digest: "d".repeat(64), initialize: true, tools: ["count"], passed: true, error: null,
        fixture_results: [{ expected: "2", got: "2", pass: true }, { expected: "x", got: "x", pass: true }] },
      allowed: false, can_allow: true }] })) } as unknown as JarvisClient;
  await act(async () => root.render(<ExtensionsSection client={client} />));
  const buttons = [...container.querySelectorAll("button")];
  expect(buttons.find((b) => b.textContent === "허용하고 넣기")!.disabled).toBe(false);
  expect(container.textContent).toContain("견본 검사 2/2 통과");
  expect(container.textContent).toContain("내 폴더 파일 읽기 · 막힘");
  expect(container.textContent).not.toContain("아직 한 번도 실행하지 않음");
  await act(async () => buttons.find((b) => b.textContent?.includes("이 PC에서 재기"))!.click());
  expect(measure).toHaveBeenCalledTimes(1);
});

it("앱 밖(브라우저)에서는 허용을 누르면 거절 문구 — 토큰 HTTP 로 허용을 만들지 않는다", async () => {
  const client = { getExtensionPreviews: vi.fn(async () => ({ root: "r", can_allow: true, isolation_proven: true, reason: "proven", isolation: null,
    extensions: [{ id: "t", version: "1.0.0", status: "preview", execution: "not_run", folder: "f", permission_lines: [], file_hashes: {},
      package_digest: "d".repeat(64), license_findings: [], warnings: [], errors: [], author_quotes: {}, trial: null, allowed: false, can_allow: true }] })) } as unknown as JarvisClient;
  await act(async () => root.render(<ExtensionsSection client={client} />));
  await act(async () => [...container.querySelectorAll("button")].find((b) => b.textContent === "허용하고 넣기")!.click());
  expect(container.textContent).toContain("데스크톱 앱 창에서만");
});
