import { expect, it } from "vitest";
import { readinessProblem } from "./readiness";
import { progressText } from "./EngineSection";

// 12-05: 엔진을 바꾸는 동안 Ollama 가 꺼지는 것은 정상 — 「켜지 못했습니다」 대신 「엔진 바꾸는 중」.
it("엔진을 바꾸는 중이면 Ollama 고장보다 먼저 「엔진 바꾸는 중」을 말한다", () => {
  expect(readinessProblem({ ok: false, engine_switching: true })?.kind).toBe("engine_switching");
});

it("바꾸기가 끝났거나 실패한 뒤의 진짜 연결 실패는 가리지 않는다", () => {
  expect(readinessProblem({ ok: false, engine_switching: false })?.kind).toBe("ollama_down");
  expect(readinessProblem({ ok: false })?.kind).toBe("ollama_down");
});

it("파일 확인 단계는 읽은 비율을, 끝난 단계는 아무것도 보이지 않는다", () => {
  expect(progressText({ stage: "verify_model", read_bytes: 50, total_bytes: 200 })).toContain("25%");
  expect(progressText({ stage: "load_engine" })).toBe("엔진에 모델 올리는 중");
  expect(progressText({ stage: "ready" })).toBe("");
  expect(progressText({ stage: "off" })).toBe("");
  expect(progressText({ stage: "something_new" })).toBe("something_new");
});
