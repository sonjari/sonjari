// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { HumanTurnCard, Mover, MoverStart } from "./Mover";
import * as api from "./moverApi";
import * as backend from "../backend";

it.each([["요청했어요", "requested"], ["받은 파일 선택", "choose"], ["취소", "cancel"]])(
  "%s sends exactly one action", async (label, action) => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    const host = document.createElement("div");
    const root = createRoot(host);
    const run = vi.fn();
    try {
      act(() => root.render(<HumanTurnCard card={{ kind: "human_turn", id: "a", provider: "claude",
        instruction: "", signal: "new_archive", revision: 1, step: "waiting", status: "waiting", coverage: [] }}
        busy={false} onAction={run} />));
      const button = [...host.querySelectorAll("button")].find(b => b.textContent === label);
      expect(button).toBeDefined();
      act(() => button!.click());
      expect(run.mock.calls).toEqual([[action]]);
      expect(host.querySelector("img, canvas, video")).toBeNull();
    } finally {
      act(() => root.unmount());
    }
  },
);


it("chooses a provider, keeps a cancelled picker idle, then reviews before saving", async () => {
  const external = vi.spyOn(backend, "openExternalUrl").mockResolvedValue(undefined);
  const initial = { kind: "human_turn", id: "a", provider: "claude", instruction: "공식 안내",
    signal: "new_archive", revision: 1, step: "waiting", status: "waiting", coverage: [] } as const;
  let current = { ...initial, coverage: [] } as import("./moverApi").Turn;
  const client = {
    pendingHumanTurns: vi.fn(async () => ({ ids: client.startMover.mock.calls.length ? ["a"] : [] })),
    startMover: vi.fn(async () => current),
    getHumanTurn: vi.fn(async () => current),
    updateHumanTurn: vi.fn(async () => (current = { ...current, step: "waiting_download", revision: 2 })),
  };
  let firstPick = true;
  const native = vi.spyOn(api, "nativeClick").mockImplementation(async (_card, click) => {
    switch (click.action) {
      case "choose":
        if (firstPick) { firstPick = false; return null; }
        return current = { ...current, step: "review", status: "confirmed", revision: 3 };
      case "index":
        return click.item_id ? { id: "x", title: "표본", preview: "<script>표본</script>" }
          : { items: [{ id: "x", title: "표본", date: null, count: 1 }], notes: {} };
      case "destination":
        expect(click.selected_ids).toEqual(["x"]);
        return current = { ...current, revision: 4, step: "review_output",
          review: { id: "review", selected_ids: ["x"], destination: "fixture" } };
      case "publish":
        expect(click.review_id).toBe("review");
        return current = { ...current, revision: 5, step: "complete", output: "fixture/output.txt" };
      case "reveal": return current;
      default: throw Error("unexpected command");
    }
  });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  const root = createRoot(host);
  function button(label: string) {
    const match = [...host.querySelectorAll("button")].find(b => b.textContent === label);
    expect(match, label).toBeDefined();
    return match!;
  }
  async function click(label: string) { await act(async () => button(label).click()); }
  try {
    // 12-01 대표: 이사 시작은 설정(MoverStart)에서 — 대화(Mover)에는 진행 중인 카드만 뜬다.
    const jc = client as unknown as import("../backend").JarvisClient;
    const started = vi.fn();
    await act(async () => root.render(<><MoverStart client={jc} onStarted={started} /><Mover client={jc} /></>));
    expect(host.textContent).not.toContain("AI 이사 도우미");
    const claudeRow = [...host.querySelectorAll("li")].find(li => li.textContent?.includes("Claude"))!;
    await act(async () => (claudeRow.querySelector("button") as HTMLButtonElement).click());
    expect(started).toHaveBeenCalledTimes(1);
    expect(client.startMover.mock.calls).toEqual([["claude"]]);
    expect(host.textContent).toContain("업로드한 원본 파일은 제외");
    await click("요청했어요");
    expect(client.updateHumanTurn.mock.calls).toEqual([[expect.objectContaining({ revision: 1 }), "requested"]]);
    expect(button("요청했어요").disabled).toBe(true);
    await click("받은 파일 선택");
    expect(native.mock.calls.map(([, c]) => c.action)).toEqual(["choose"]);
    await click("받은 파일 선택");
    expect(button("저장 폴더 선택").disabled).toBe(true);
    await click("인용 미리보기");
    expect(host.querySelector("script")).toBeNull();
    expect(host.querySelector("blockquote")?.textContent).toContain("<script>");
    await act(async () => host.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click());
    await click("저장 폴더 선택");
    expect(host.textContent).toContain("fixture");
    expect(native.mock.calls.some(([, c]) => c.action === "publish")).toBe(false);
    await click("문서 저장");
    await click("저장 위치 열기");
    expect(external).not.toHaveBeenCalled();
    expect(native.mock.calls.slice(-2).map(([, c]) => c.action)).toEqual(["publish", "reveal"]);
  } finally {
    act(() => root.unmount());
    native.mockRestore();
    external.mockRestore();
  }
});
