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
