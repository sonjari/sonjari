import { describe, expect, it } from "vitest";
import { NO_PAINT, reloadOnAppend } from "./settling";

// 11-27: 3D 결과 글이 대화에 붙어도 화면은 대화를 다시 열어야 보였다(28a4754c 설계 메모 · 화면 쪽 미구현).
describe("reloadOnAppend — 팩 결과 글이 붙었을 때 대화를 다시 읽나", () => {
  it("보고 있는 대화이고 쉬는 중이면 다시 읽는다", () => {
    expect(reloadOnAppend(NO_PAINT, "room-a", "room-a", "", 0)).toBe(true);
  });
  it("다른 대화의 글이면 안 읽는다(그 대화를 열 때 보인다)", () => {
    expect(reloadOnAppend(NO_PAINT, "room-b", "room-a", "", 0)).toBe(false);
    expect(reloadOnAppend(NO_PAINT, "", "room-a", "", 0)).toBe(false);
  });
  it("답을 쓰는 중이면 안 읽는다 — 흘리던 글을 거두지 않게(판이 끝나면 어차피 다시 읽는다)", () => {
    expect(reloadOnAppend(NO_PAINT, "room-a", "room-a", "job-1", 0)).toBe(false);
    expect(reloadOnAppend(NO_PAINT, "room-a", "room-a", "", 1)).toBe(false);
    expect(reloadOnAppend({ apartJob: "job-1", settlingJob: "" }, "room-a", "room-a", "", 0)).toBe(false);
    expect(reloadOnAppend({ apartJob: "", settlingJob: "job-1" }, "room-a", "room-a", "", 0)).toBe(false);
  });
});
