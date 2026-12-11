import { afterEach, describe, expect, it } from "vitest";
import { setLangForTest } from "../i18n";
import { outcomeText, planText, progressText, sizeLabel } from "./healCopy";

/**
 * 점검 띠 「고치기」의 말 (2026-12-10 RTX 3050 노트북 실사용).
 * 그날: 안내 없이 1.5GB 넘게 받기 · 몇 분 동안 「고치는 중입니다」 한 줄 · 고쳐졌는데 「점검 통과 · 아직 그대로입니다」.
 */
afterEach(() => setLangForTest("ko"));

describe("고치기 전 확인", () => {
  it("다시 받으면 크기와 판 바뀜을 말하고, 단추는 「받고 고치기」", () => {
    const text = planText({ action: "repair_ollama", downloads: true, current_version: "0.35.0", next_version: "v0.40.21", download_bytes: 1_610_612_736 });
    expect(text.lines.join(" ")).toContain("약 1.5GB");
    expect(text.lines.join(" ")).toContain("0.35.0 → 0.40.21");
    expect(text.lines.join(" ")).toContain("몇 분");
    expect(text.confirm).toBe("받고 고치기");
  });

  it("크기를 모르면 숫자를 지어내지 않는다", () => {
    const text = planText({ action: "repair_ollama", downloads: true, current_version: "0.35.0", next_version: "", download_bytes: 0 });
    expect(text.lines.join(" ")).toContain("받기 시작해야 알 수 있습니다");
    expect(text.lines.join(" ")).not.toMatch(/\d+(\.\d+)?\s*(GB|MB)/);
    expect(text.lines.join(" ")).not.toContain("→");
  });

  it("같은 판이면 「바뀝니다」를 말하지 않는다(v 머리 차이는 같은 판)", () => {
    const text = planText({ action: "repair_ollama", downloads: true, current_version: "0.40.21", next_version: "v0.40.21", download_bytes: 10 });
    expect(text.lines.join(" ")).not.toContain("바뀝니다");
  });

  it("옮겨 켜기면 받지 않는다고 말한다", () => {
    const text = planText({ action: "repair_ollama", downloads: false });
    expect(text.lines.join(" ")).toContain("새로 받지 않습니다");
    expect(text.confirm).toBe("고치기");
  });
});

describe("고치는 동안의 진행", () => {
  it("받는 중이면 받은 / 전체 / 퍼센트", () => {
    const shown = progressText({ phase: "downloading", received: 512 * 1024 ** 2, total: 1024 ** 3 }, true);
    expect(shown.line).toBe("Ollama 받는 중 — 512MB / 1.0GB (50%)");
    expect(shown.percent).toBe(50);
  });

  it("전체를 모르면 받은 양만", () => {
    expect(progressText({ phase: "downloading", received: 300 * 1024 ** 2, total: 0 }, true).line).toBe("Ollama 받는 중 — 300MB 받음");
  });

  it("단계마다 다른 말 — 푸는 중 · 다시 켜는 중 · 다시 점검 중", () => {
    expect(progressText({ phase: "extracting" }, true).line).toContain("압축을 푸는");
    expect(progressText({ phase: "starting" }, true).line).toContain("다시 켜는");
    expect(progressText({ phase: "ready" }, true).line).toContain("다시 점검");
  });

  it("이번 고치기가 아직 시작 전이면 지난 설치의 「끝남」을 다시 점검으로 읽지 않는다", () => {
    expect(progressText({ phase: "ready" }, false).line).toContain("고칠 준비");
  });
});

describe("고친 뒤의 말", () => {
  it("다시 깔아 고쳤으면 판과 실제 답 확인을 말한다 — 「아직 그대로」가 아니다", () => {
    const shown = outcomeText("repair_ollama", {
      ran: true, fixed: true, detail: { version_before: "0.35.0", version_after: "0.40.21", downloaded: true },
    }, false);
    expect(shown.kind).toBe("fixed");
    expect(shown.head).toBe("고쳤습니다");
    expect(shown.body).toBe("Ollama를 다시 깔았고(0.35.0 → 0.40.21), 모델이 실제로 답을 만드는 것까지 확인했습니다.");
  });

  it("고칠 것이 없었으면 「점검 통과」와 그 까닭", () => {
    const shown = outcomeText("repair_ollama", { ran: false, why: "AI 엔진(Ollama)은(는) 지금 고장이 아닙니다 — 정상이라 그대로 두었습니다." }, false);
    expect(shown.kind).toBe("clear");
    expect(shown.head).toBe("점검 통과");
    expect(shown.body).not.toContain("아직 그대로");
  });

  it("돌았지만 확인이 안 됐고 지금 고장이 없으면 「아직 그대로」라 하지 않는다", () => {
    const shown = outcomeText("repair_ollama", { ran: true, fixed: false }, false);
    expect(shown.kind).toBe("clear");
    expect(shown.body).not.toContain("아직 그대로");
  });

  it("고장이 남았으면 빨간 줄 그대로", () => {
    const shown = outcomeText("repair_ollama", { ran: true, fixed: false }, true);
    expect(shown.kind).toBe("failed");
    expect(shown.body).toBe("아직 그대로입니다");
  });

  it("영어 화면에서는 영어로 나온다", () => {
    setLangForTest("en");
    const shown = outcomeText("repair_ollama", {
      ran: true, fixed: true, detail: { version_before: "0.35.0", version_after: "0.40.21", downloaded: true },
    }, false);
    expect(shown.body).toBe("Reinstalled Ollama (0.35.0 → 0.40.21) and confirmed the model actually produces an answer.");
    expect(planText({ action: "repair_ollama", downloads: true, download_bytes: 0 }).lines.join(" ")).not.toMatch(/[가-힣]/);
    expect(progressText({ phase: "downloading", received: 1, total: 2 * 1024 ** 3 }, true).line).not.toMatch(/[가-힣]/);
  });
});

describe("크기", () => {
  it("모르면 빈칸", () => {
    expect(sizeLabel(0)).toBe("");
    expect(sizeLabel(undefined)).toBe("");
  });
});
