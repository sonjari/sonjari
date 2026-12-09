// @vitest-environment jsdom
// 12-09 나래 회사 PC 다시 설치: 분야를 골라도 「이대로 세팅하기」가 스킬 목록 **아래**라 스크롤해야 보였고, 눈에 띄는 노란
// 「건너뛰고 다음으로」를 눌러 고른 분야가 저장 안 된 채 넘어갔다. 고르면 그 단추가 목록 **위**에 서고, 마법사는 「고르고 아직 저장 안 함」을 안다.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import type { SkillDomainsView } from "../types";
import { SkillDomainPicker } from "./SkillDomainPicker";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const view = (selected: string[] = []) => ({
  domains: [{ id: "think", label: "생각 정리·결정", blurb: "쪼개기", skills: Array.from({ length: 30 }, (_, i) => ({ name: `s${i}`, triggers: ["보고서"] })) }],
  selected, total_served: 70, route_enabled: selected.length > 0,
}) as unknown as SkillDomainsView;

it("puts the save button above the long list once a domain is picked, and tells the wizard it is pending", async () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  const pending = vi.fn();
  const apply = vi.fn(async (domains: string[]) => view(domains));
  await act(async () => root.render(<SkillDomainPicker load={async () => view()} apply={apply} compact onPendingChange={pending} />));
  expect(pending).toHaveBeenLastCalledWith(false);
  await act(async () => host.querySelector<HTMLButtonElement>(".skill-domain")!.click());
  expect(pending).toHaveBeenLastCalledWith(true);
  const plan = host.querySelector(".skill-domain-plan")!;
  const order = [...plan.children].map((el) => el.className);
  expect(order.indexOf("skill-domain-actions")).toBeLessThan(order.indexOf("skill-domain-list"));
  const save = plan.querySelector<HTMLButtonElement>(".skill-domain-actions .setup-btn-go")!;
  expect(save.textContent).toBe("이대로 세팅하기");
  expect(save.disabled).toBe(false);
  await act(async () => save.click());
  expect(apply).toHaveBeenCalledWith(["think"]);
  expect(pending).toHaveBeenLastCalledWith(false);
  await act(async () => root.unmount());
});
