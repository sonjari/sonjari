import { describe, expect, it } from "vitest";

import { ollamaLine } from "./FirstRunPanel";
import type { OllamaStatus } from "./setupApi";

const base: OllamaStatus = {
  running: false, version: "", bundled: "", managed: false, can_install: true,
  source: "https://github.com/ollama/ollama/releases", install: { phase: "idle" },
};

describe("ollamaLine", () => {
  it("uses a running Ollama as is", () => {
    // 12-10: 떠 있다고 건강한 것이 아니다(직접 깐 Ollama 의 lib 가 빈 사례) — 적용할 때 실제 생성으로 확인한다고 말한다.
    expect(ollamaLine({ ...base, running: true, version: "0.12.0" })).toContain("실제 생성으로 확인");
    expect(ollamaLine({ ...base, running: true, version: "0.12.0", managed: true })).toContain("Sonjari가 켰습니다");
  });

  it("shows download progress and the hash check as separate steps", () => {
    expect(ollamaLine({ ...base, install: { phase: "downloading", received: 50, total: 200 } })).toContain("25%");
    expect(ollamaLine({ ...base, install: { phase: "verifying" } })).toContain("해시");
  });

  it("names the failure instead of hiding it", () => {
    expect(ollamaLine({ ...base, install: { phase: "error", error: "hash_mismatch" } })).toContain("hash_mismatch");
  });
});
