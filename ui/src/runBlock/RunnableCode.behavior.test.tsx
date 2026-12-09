// @vitest-environment jsdom
/**
 * 답 속 「▶ 실행」 (2026-12-07). 단추는 끝난 Sonjari 답의 셸 칸에만, 확인 카드에 명령 전문, 고위험은 체크 없이는 못 누름,
 * 결과 · 종료 코드 · 다시 실행, 그리고 영어 화면에 한국어가 새지 않는다.
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MarkdownView } from "../MarkdownView";
import { setLangForTest } from "../i18n";
import type { Prepared, RunApi, RunResult } from "./runApi";

let root: Root;
let box: HTMLDivElement;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  box = document.createElement("div");
  document.body.append(box);
  root = createRoot(box);
});
afterEach(() => {
  act(() => root.unmount());
  box.remove();
  setLangForTest("ko");
  vi.useRealTimers();
});

const prepared = (extra: Partial<Prepared> = {}): Prepared => ({
  ticket: "tk1", expires_in_sec: 60, command: "Get-Date", shell: "powershell", risk: "L1", category: "read", high: false, ...extra,
});
const result = (extra: Partial<RunResult> = {}): RunResult => ({ ok: true, exit_code: 0, timed_out: false, output: "2026-12-07\n", took_ms: 12, ...extra });

function fakeApi(p: Prepared = prepared(), r: RunResult | Error = result(), pages: string[] = ["ms-settings:powersleep"]) {
  return {
    prepare: vi.fn(async () => p),
    execute: vi.fn(async () => { if (r instanceof Error) throw r; return r; }),
    settingsPages: vi.fn(async () => pages),
    openSettings: vi.fn(async () => undefined),
  } satisfies RunApi;
}

const FENCE = "설명입니다.\n\n```powershell\nGet-Date\n```\n";

async function show(md: string, api: RunApi, props: Record<string, unknown> = { runnable: true }) {
  await act(async () => { root.render(<MarkdownView runApi={api} {...props}>{md}</MarkdownView>); });
}
const buttons = () => [...box.querySelectorAll("button")];
const byText = (text: string) => buttons().find((b) => b.textContent?.includes(text));
async function click(el: Element | undefined) {
  if (!el) throw new Error("단추 없음");
  await act(async () => { (el as HTMLElement).click(); });
}

describe("단추가 붙는 자리", () => {
  it("셸 언어 칸에만 [복사][▶ 실행]", async () => {
    for (const lang of ["powershell", "pwsh", "ps1", "bash", "sh", "cmd"]) {
      await show(`\`\`\`${lang}\necho hi\n\`\`\`\n`, fakeApi());
      expect(byText("▶ 실행"), lang).toBeTruthy();
      expect(byText("복사"), lang).toBeTruthy();
    }
    for (const lang of ["python", "json", "ts", ""]) {
      await show(`\`\`\`${lang}\necho hi\n\`\`\`\n`, fakeApi());
      expect(byText("▶ 실행"), `lang=${lang}`).toBeFalsy();
      expect(box.querySelector("pre")).toBeTruthy();
    }
  });

  it("끝난 Sonjari 답이 아니면 없다 — 기본 · 쓰는 중", async () => {
    await show(FENCE, fakeApi(), {});
    expect(byText("▶ 실행")).toBeFalsy();
    await show(FENCE, fakeApi(), { runnable: true, streaming: true });
    expect(byText("▶ 실행")).toBeFalsy();
    expect(box.textContent).toContain("Get-Date");
  });

  it("글 속 인라인 코드 · 빈 칸에는 없다", async () => {
    await show("`Get-Date` 를 쳐 보세요.\n\n```powershell\n\n```\n", fakeApi());
    expect(byText("▶ 실행")).toBeFalsy();
  });
});

describe("확인 → 실행 → 결과", () => {
  it("starts a preview after confirmation and displays its URL without an exit code", async () => {
    const command = "python -m http.server 8000";
    const url = "http://127.0.0.1:8000/";
    const api = fakeApi(prepared({ command, category: "change" }), result({ output: url, preview_url: url, exit_code: null }));
    await show(`\`\`\`\n${command}\n\`\`\``, api, { runnable: true, runJobId: "preview-job" });
    await click(byText("▶ 실행"));
    expect(api.prepare).toHaveBeenCalledWith(command, "auto", "preview-job");
    expect(api.execute).not.toHaveBeenCalled();
    expect(box.querySelector(".run-full")!.textContent).toBe(command);
    await click(byText("지금 실행"));
    expect(box.querySelector(".run-out")!.textContent).toBe(url);
    expect(box.querySelector(".run-result-bar")!.textContent).not.toContain("종료 코드");
  });

  it("leaves chained commands and tagged Python source as code", async () => {
    await show("```\npython -m http.server 8000; echo done\n```\n\n```python\npython -m http.server 8000\n```", fakeApi());
    expect(byText("▶ 실행")).toBeFalsy();
  });

  it("▶ 를 누르면 prepare, 카드에 명령 전문 · 등급 · 안내, 실행하면 결과와 종료 코드", async () => {
    const api = fakeApi();
    await show(FENCE, api);
    await click(byText("▶ 실행"));
    expect(api.prepare).toHaveBeenCalledWith("Get-Date", "powershell");
    expect(api.execute).not.toHaveBeenCalled();                       // 누른 것만으로는 실행하지 않는다
    const card = box.querySelector(".run-confirm")!;
    expect(card.querySelector(".run-full")!.textContent).toBe("Get-Date");
    expect(card.textContent).toContain("읽기만");
    expect(card.textContent).toContain("손자리는 사람이 누를 때만 실행합니다");
    await click(byText("지금 실행"));
    expect(api.execute).toHaveBeenCalledWith("tk1", "Get-Date", false);
    expect(box.querySelector(".run-out")!.textContent).toContain("2026-12-07");
    expect(box.querySelector(".run-done.is-ok")!.textContent).toContain("종료 코드 0");
  });

  it("서버가 돌려준 명령(전문)을 카드에 보인다 — 화면이 짐작한 글이 아니다", async () => {
    const api = fakeApi(prepared({ command: "Get-Date; echo 뒤쪽까지 다 보인다" }));
    await show(FENCE, api);
    await click(byText("▶ 실행"));
    expect(box.querySelector(".run-full")!.textContent).toBe("Get-Date; echo 뒤쪽까지 다 보인다");
  });

  it("그만두기는 실행 없이 카드를 접는다", async () => {
    const api = fakeApi();
    await show(FENCE, api);
    await click(byText("▶ 실행"));
    await click(byText("실행 그만두기"));
    expect(box.querySelector(".run-confirm")).toBeNull();
    expect(api.execute).not.toHaveBeenCalled();
  });

  it("실패한 종료 코드는 stop 색으로, 다시 실행은 새 확인표(prepare 다시)를 부른다", async () => {
    const api = fakeApi(prepared(), result({ ok: false, exit_code: 1, output: "boom" }));
    await show(FENCE, api);
    await click(byText("▶ 실행"));
    await click(byText("지금 실행"));
    expect(box.querySelector(".run-done.is-fail")!.textContent).toContain("종료 코드 1");
    await click(byText("다시 실행"));
    expect(api.prepare).toHaveBeenCalledTimes(2);
    expect(box.querySelector(".run-confirm")).not.toBeNull();         // 다시 확인부터
  });

  it("결과 복사", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    await show(FENCE, fakeApi());
    await click(byText("▶ 실행"));
    await click(byText("지금 실행"));
    await click(byText("결과 복사"));
    expect(writeText).toHaveBeenCalledWith("2026-12-07\n");
  });

  it("실행 중에는 경과 시간이 오르고 ▶ 는 막힌다", async () => {
    vi.useFakeTimers();
    let release: (r: RunResult) => void = () => undefined;
    const api = fakeApi();
    api.execute.mockImplementation(() => new Promise<RunResult>((resolve) => { release = resolve; }));
    await show(FENCE, api);
    await click(byText("▶ 실행"));
    await click(byText("지금 실행"));
    expect((byText("▶ 실행") as HTMLButtonElement).disabled).toBe(true);
    await act(async () => { vi.advanceTimersByTime(3000); });
    expect(box.querySelector(".run-block-live")!.textContent).toContain("3초");
    await act(async () => { release(result()); });
    expect(box.querySelector(".run-block-live")).toBeNull();
  });

  it("서버가 거절하면 까닭을 사람 말로 보인다(확인표 만료)", async () => {
    const api = fakeApi();
    api.execute.mockRejectedValue(new Error("ticket_expired"));
    await show(FENCE, api);
    await click(byText("▶ 실행"));
    await click(byText("지금 실행"));
    expect(box.querySelector(".run-error")!.textContent).toContain("60초");
    expect(box.querySelector(".run-out")).toBeNull();
  });

  it("prepare 가 막히면(보안 설정 명령) 카드 없이 까닭만", async () => {
    const api = fakeApi();
    api.prepare.mockRejectedValue(new Error("security_setting_change_blocked"));
    await show(FENCE, api);
    await click(byText("▶ 실행"));
    expect(box.querySelector(".run-confirm")).toBeNull();
    expect(box.querySelector(".run-error")!.textContent).toContain("직접");
  });
});

describe("지움 · 관리자 등급", () => {
  const high = () => fakeApi(prepared({ command: "Remove-Item C:\\x\\a.txt", category: "high", high: true, risk: "L2" }));

  it("체크 전에는 실행 단추가 꺼져 있고, 체크해야 켜진다 · 서버에 confirmed_high 가 간다", async () => {
    const api = high();
    await show(FENCE, api);
    await click(byText("▶ 실행"));
    const card = box.querySelector(".run-confirm")!;
    expect(card.classList.contains("is-high")).toBe(true);
    expect(card.querySelector(".run-chip.is-high")!.textContent).toContain("지움");
    const go = byText("지금 실행") as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    await click(go);                                                   // 꺼진 단추는 아무 일도 못 한다
    expect(api.execute).not.toHaveBeenCalled();
    await click(card.querySelector("input[type=checkbox]")!);
    expect((byText("지금 실행") as HTMLButtonElement).disabled).toBe(false);
    await click(byText("지금 실행"));
    expect(api.execute).toHaveBeenCalledWith("tk1", "Remove-Item C:\\x\\a.txt", true);
  });

  it("체크를 풀면 다시 꺼진다", async () => {
    await show(FENCE, high());
    await click(byText("▶ 실행"));
    const box1 = box.querySelector("input[type=checkbox]")!;
    await click(box1);
    await click(box1);
    expect((byText("지금 실행") as HTMLButtonElement).disabled).toBe(true);
  });

  it("읽기만 · 설정 바꿈에는 체크 칸이 없다", async () => {
    await show(FENCE, fakeApi(prepared({ category: "change", risk: "L2" })));
    await click(byText("▶ 실행"));
    expect(box.querySelector("input[type=checkbox]")).toBeNull();
    expect(box.querySelector(".run-chip.is-change")!.textContent).toContain("설정 바꿈");
  });
});

describe("설정 열기 칩", () => {
  it("알려진 ms-settings 화면만 칩이 되고, 누르면 서버에 연다", async () => {
    const api = fakeApi(prepared(), result(), ["ms-settings:powersleep"]);
    await show("전원 설정은 [여기](ms-settings:powersleep) 에서, 다른 것은 ms-settings:privacy-webcam 입니다.", api);
    const chips = box.querySelectorAll(".run-settings-chip");
    expect(chips.length).toBe(1);
    expect(chips[0].textContent).toContain("전원 및 절전");
    await click(chips[0]);
    expect(api.openSettings).toHaveBeenCalledWith("ms-settings:powersleep");
  });

  it("코드 칸 안의 주소도 잡고, 끝나지 않은 답에는 없다", async () => {
    const api = fakeApi();
    await show("```\nms-settings:powersleep\n```", api);
    expect(box.querySelectorAll(".run-settings-chip").length).toBe(1);
    await show("ms-settings:powersleep", api, { runnable: true, streaming: true });
    expect(box.querySelectorAll(".run-settings-chip").length).toBe(0);
    await show("ms-settings:powersleep", api, {});
    expect(box.querySelectorAll(".run-settings-chip").length).toBe(0);
  });
});

describe("영어 화면", () => {
  it("새로 넣은 글에 한국어가 새지 않는다", async () => {
    setLangForTest("en");
    const api = fakeApi(prepared({ command: "Remove-Item C:\\x", category: "high", high: true }), result({ timed_out: true }));
    await show(`${FENCE}\nms-settings:powersleep`, api);
    const parts: string[] = [box.textContent || ""];
    await click(byText("▶ Run"));
    parts.push(box.querySelector(".run-confirm")!.textContent || "");
    await click(box.querySelector("input[type=checkbox]")!);
    await click(byText("Run now"));
    parts.push(box.textContent || "");
    const text = parts.join("\n").replaceAll("설명입니다.", "");          // 답 본문(모델 글)은 번역 대상이 아니다
    expect(text).not.toMatch(/[가-힣]/);
    expect(text).toContain("Sonjari only runs this when you press the button");
  });

  it("오류 문구도 영어", async () => {
    setLangForTest("en");
    const api = fakeApi();
    api.prepare.mockRejectedValue(new Error("shell_not_supported_here"));
    await show("```bash\nls\n```", api);
    await click(byText("▶ Run"));
    expect(box.querySelector(".run-error")!.textContent).not.toMatch(/[가-힣]/);
  });
});
