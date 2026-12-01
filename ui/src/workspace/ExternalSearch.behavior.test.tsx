// @vitest-environment jsdom
/**
 * 바깥 검색 (12-01 밤 대표 「exa 설정 닫고 업데이트 문구도 없애자」).
 * - 키 없는 무료 연결(exa-free · parallel-free)은 백엔드가 돌려줘도 고를 수 없다 — 자기 열쇠 업체만.
 * - 업데이트 뒤 권유 카드는 없다.
 * - 설정 칸: 켜짐을 백엔드가 돌려준 상태로만 그림 · 끄기 · 열쇠는 비면 안 보냄.
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { JarvisClient } from "../backend";
import type { ExternalSearchStatus } from "../types";
import * as ExternalSearch from "./ExternalSearch";
import { ExternalSearchSection } from "./ExternalSearch";

vi.mock("../backend", () => ({ isTauri: () => false }));

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  localStorage.clear();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  document.body.innerHTML = "";
});

const PROVIDERS = [
  { id: "exa-free", group: "무료 검색 연결", name: "Exa" },
  { id: "parallel-free", group: "무료 검색 연결", name: "Parallel" },
  { id: "tavily-key", group: "자기 열쇠", name: "Tavily" },
  { id: "brave-key", group: "자기 열쇠", name: "Brave" },
  { id: "exa-key", group: "자기 열쇠", name: "Exa" },
];

function status(over: Partial<ExternalSearchStatus> = {}): ExternalSearchStatus {
  return { state: "off", hidden: false, provider: null, notice: "", version: 1, consented_at: null,
    consent_version: null, blocked_until: null, providers: PROVIDERS, ...over };
}

function fakeClient(start: ExternalSearchStatus) {
  let now = start;
  return {
    getExternalSearch: vi.fn(async () => now),
    configureExternalSearch: vi.fn(async (body: Record<string, unknown>) => {
      now = body.enabled ? status({ state: "ready", provider: String(body.provider), consented_at: 1, consent_version: 1 }) : status();
      return now;
    }),
  } as unknown as JarvisClient & { configureExternalSearch: ReturnType<typeof vi.fn> };
}

const buttons = () => [...document.body.querySelectorAll("button")];
const byText = (text: string) => buttons().find((b) => b.textContent?.trim() === text);

const radios = () => [...document.body.querySelectorAll<HTMLInputElement>("input[type=radio]")];

it("업데이트 뒤 권유 카드는 없다", () => {
  expect("ExternalSearchOffer" in ExternalSearch).toBe(false);
});

it("키 없는 무료 연결은 목록에 없고, Tavily 가 미리 골라져 있다", async () => {
  await act(async () => root.render(<ExternalSearchSection client={fakeClient(status())} />));
  expect(radios().map((input) => input.value)).toEqual(["tavily-key", "brave-key", "exa-key"]);
  expect(radios().find((input) => input.checked)?.value).toBe("tavily-key");
  expect(document.body.textContent).not.toContain("무료 연결");
});

it("열쇠 없이는 보내지 않고, 열쇠를 넣으면 그 업체로 켜고, 끄면 크롬으로 돌아간다", async () => {
  const client = fakeClient(status());
  await act(async () => root.render(<ExternalSearchSection client={client} />));
  expect(document.body.textContent).toContain("꺼짐 · 크롬으로 검색");
  await act(async () => { byText("동의하고 켜기")!.click(); });
  expect(client.configureExternalSearch).not.toHaveBeenCalled();
  expect(document.body.textContent).toContain("열쇠를 넣어 주세요.");
  const field = document.body.querySelector<HTMLInputElement>("input[type=password]")!;
  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  await act(async () => { setValue.call(field, "tvly-test"); field.dispatchEvent(new Event("input", { bubbles: true })); });
  await act(async () => { byText("동의하고 켜기")!.click(); });
  expect(client.configureExternalSearch).toHaveBeenLastCalledWith(expect.objectContaining({ enabled: true, consent: true, provider: "tavily-key", key: "tvly-test" }));
  expect(document.body.textContent).toContain("켜짐 · Tavily");
  await act(async () => { byText("끄기 — 크롬으로 검색")!.click(); });
  expect(client.configureExternalSearch).toHaveBeenLastCalledWith({ enabled: false });
  expect(document.body.textContent).toContain("꺼짐 · 크롬으로 검색");
});

it("옛 무료 연결이 켜져 있던 사람도 끌 수 있고, 다시 고를 땐 열쇠 업체만 보인다", async () => {
  const client = fakeClient(status({ state: "ready", provider: "exa-free" }));
  await act(async () => root.render(<ExternalSearchSection client={client} />));
  expect(radios().some((input) => input.value.endsWith("-free"))).toBe(false);
  expect(radios().find((input) => input.checked)?.value).toBe("tavily-key");
  await act(async () => { byText("끄기 — 크롬으로 검색")!.click(); });
  expect(client.configureExternalSearch).toHaveBeenLastCalledWith({ enabled: false });
});
