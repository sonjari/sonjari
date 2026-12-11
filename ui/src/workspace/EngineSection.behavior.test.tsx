// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { setLangForTest } from "../i18n";
import type { SetupApi } from "../setup/setupApi";
import { ModelSection } from "./ModelSection";
import { EngineSection } from "./EngineSection";

(globalThis as unknown as {IS_REACT_ACT_ENVIRONMENT:boolean}).IS_REACT_ACT_ENVIRONMENT = true;
const platform = vi.hoisted(() => ({ isMac: false }));
vi.mock("../platform", () => platform);
afterEach(() => { platform.isMac = false; setLangForTest("ko"); });
async function mount(installed = true, assetApi = false, requirements?: object, tuning?: object, wizard = false, deleteBytes = 0,
  extra: object = {}) {
  const data = { enabled:false, running:false, installed, executable:true, supported:true, card:"GPU", total_mib:24000,
    used_mib:22000, threshold_mib:23700, slots:2, window:131072, saved:0, saved_bytes:0, profile:"2 × 128K", planned_window:131072,
    first_chunk_s:null, cache_ratio:null, eyes:{can_switch:true, reads_pictures:true, source_tag:"fixture-model"},
    requirements, tuning, assets: deleteBytes ? {
      delete_bytes:deleteBytes, total:deleteBytes, completed:deleteBytes, status:"ready", required_free:0,
    } : undefined,
    paused_features:["끄면 Ollama 를 원래대로 되살립니다."],
    model:{key:"qwen4-fixture", name:"Qwen4 35B-A3B",vendor:"Alibaba",license:"Apache 2.0",download_gb:28.7,ram_gb:11.5,
      caution:"한국어 답에 한자가 섞인 적이 세 번 있습니다. 손자리 과제 비교 전입니다.", measurements:[["97–102 t/s","RTX 3090 · 100K"]]},
    ...extra };
  const api = { models:async()=>({models:[],pulls:{}}), profile:async()=>({gpus:[]}),
    engineStatus:vi.fn(async()=>({...data})), setEngine:vi.fn(async(enabled:boolean, wizardTune?:boolean)=>{
      data.enabled = enabled; data.running = enabled && !wizardTune;
      if (wizardTune) data.tuning = {state:"measuring", completed:2, total:6};
      return {...data};
    }),
    applyTag:vi.fn(async(_tag:string, _window:number, enabled:boolean)=>{
      data.eyes = {...data.eyes, reads_pictures:enabled};
      return {ok:true};
    }),
    engineAssets: assetApi ? vi.fn(async(action:"start"|"cancel")=>({
      status:action === "start" ? "downloading" : "cancelling", completed:20, total:100, required_free:80,
    })) : undefined,
    engineSkipWizard:vi.fn(async(_key:string)=>{
      data.tuning = {state:"default", reason:"interrupted", selected:null};
      return {ok:true, ...data.tuning};
    }),
    engineDeleteAssets:vi.fn(async()=>{
      data.installed = false;
      data.assets = undefined;
      return {...data};
    }),
    pull:vi.fn(), apply:vi.fn() };
  const host=document.createElement("div"); const root=createRoot(host);
  const setupApi = api as unknown as SetupApi;
  await act(async()=>root.render(wizard ? <EngineSection api={setupApi} wizard>{() => null}</EngineSection>
    : <ModelSection api={setupApi}/>));
  const button=(label:string)=>Array.from(host.querySelectorAll("button")).find(b=>b.textContent===label)!;
  const click=async(label:string)=>act(async()=>button(label).click());
  return {api,host,button,click, close:()=>act(async()=>root.unmount())};
}
it("requires confirmation and shows measured memory and empty receipts",async()=>{
  const {host,api,click,close}=await mount();
  await click("llama.cpp 켜고 쓰기"); expect(host.querySelector('[role="alertdialog"]')?.textContent).toContain("원래대로");
  expect(api.setEngine).not.toHaveBeenCalled(); await click("그대로 두기");
  await click("llama.cpp"); await click("llama.cpp 켜기");
  expect(host.textContent).toContain("23,700 MiB"); expect(host.textContent).toContain("아직 기록 없음");
  expect(host.querySelector('[role="meter"]')).toBeTruthy();
  expect(api.apply).not.toHaveBeenCalled(); expect(api.pull).not.toHaveBeenCalled(); await click("끄기"); await close();
});
it("blocks absent files and translates the English card",async()=>{
  setLangForTest("en"); const {host,button,close}=await mount(false);
  expect(button("Download in a future release")?.disabled).toBe(true);
  for (const panel of host.querySelectorAll(".engine-settings")) expect(panel.textContent).not.toMatch(/[가-힣]/);
  await close();
});
it("changes picture input and displays the state read back from the engine",async()=>{
  const {host,api,click,close}=await mount();
  await click("llama.cpp"); await click("llama.cpp 켜기");
  const toggle = () => host.querySelector<HTMLButtonElement>('button[role="switch"]')!;
  expect(toggle().getAttribute("aria-checked")).toBe("true");
  await act(async()=>toggle().click());
  expect(api.applyTag).toHaveBeenCalledWith("fixture-model",131072,false);
  expect(toggle().getAttribute("aria-checked")).toBe("false");
  api.applyTag.mockResolvedValueOnce({ok:false});
  await act(async()=>toggle().click());
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("그림 읽기");
  expect(toggle().getAttribute("aria-checked")).toBe("false");
  await close();
});
it("hides the engine and avoids its API on Mac",async()=>{
  platform.isMac=true; const {api,host,close}=await mount();
  expect(api.engineStatus).not.toHaveBeenCalled(); expect(host.textContent).not.toContain("llama.cpp"); await close();
});

it("shows requirements before receiving and blocks an old driver in English", async () => {
  setLangForTest("en");
  const req = {min_driver:"551.61", driver:"537.00", gpu_generations:["Ampere"],
    gpu_mib:11700, min_ram_gib:10, min_commit_gib:9, free_ram_gib:16, free_commit_gib:11, disk_free:100,
    blockers:["driver_old"]};
  const {api,host,button,close}=await mount(false,true,req);
  try {
    expect(host.textContent).toContain("551.61");
    expect(host.textContent).not.toMatch(/[가-힣]/);
    expect(button("Download").disabled).toBe(true);
    expect(api.engineAssets).not.toHaveBeenCalled();
  } finally { await close(); }
});

// 12-10 사용자 PC(RTX 5070 Ti · 드라이버 610.88): 「표시된 버전 이상으로」만 보여 이 PC 가 몇 판인지 몰랐다.
// 막힘마다 「이 PC 값 · 필요 값」을 같이 보인다. 같은 뜻의 줄(여유 RAM)이 두 번 나오지 않는다.
const blockedReq = (blockers: string[], extra: object = {}) => ({min_driver:"621.14", driver:"610.88",
  gpu_generations:["Blackwell"], gpu_mib:11700, min_ram_gib:16, min_commit_gib:16, free_ram_gib:41.2,
  free_commit_gib:9.5, physical_ram_gib:63.8, disk_free:118.8e9, blockers, ...extra});

it("shows this PC's driver next to the required one when the driver is old", async () => {
  const {host,button,close}=await mount(false,true,blockedReq(["driver_old"]));
  try {
    expect(host.textContent).toContain("610.88");
    expect(host.textContent).toContain("621.14");
    expect(host.textContent).not.toContain("표시된 버전");
    expect(button("받기").disabled).toBe(true);
  } finally { await close(); }
});

it("shows this PC's commit room next to the required one when commit is short", async () => {
  const {host,close}=await mount(false,true,blockedReq(["commit"], {pagefile:"fixed"}));
  try {
    expect(host.textContent).toContain("9.5");
    expect(host.textContent).toContain("16");
  } finally { await close(); }
});

it("does not repeat the free RAM requirement on the blocked card", async () => {
  const {host,close}=await mount(false,true,blockedReq(["driver_old"]),undefined,false,0,
    {planned_window:100000, min_free_ram_gib:16});
  try {
    const card = host.querySelector(".engine-model")!;
    expect((card.textContent!.match(/여유 RAM/g) ?? []).length).toBeLessThanOrEqual(1);
  } finally { await close(); }
});

it("keeps the blocked card free of Korean in English", async () => {
  setLangForTest("en");
  const {host,close}=await mount(false,true,blockedReq(["driver_old","commit"], {pagefile:"auto"}));
  try {
    expect(host.textContent).toContain("610.88");
    for (const panel of host.querySelectorAll(".engine-model")) expect(panel.textContent).not.toMatch(/[가-힣]/);
  } finally { await close(); }
});

it("asks the wizard to measure before starting and can skip to the defaults", async () => {
  const {api,host,click,close}=await mount(true,false,undefined,undefined,true);
  try {
    await click("llama.cpp");
    await click("llama.cpp 켜기");
    expect(api.setEngine).toHaveBeenCalledWith(true, true);
    expect(host.textContent).toContain("표본 2/6");
    await click("측정 건너뛰고 기본 설정 쓰기");
    expect(api.engineSkipWizard).toHaveBeenCalledWith("qwen4-fixture");
    expect(host.textContent).not.toContain("표본 2/6");
  } finally { await close(); }
});

it("hides the download on a 24 GB RAM PC and leaves Ollama selected", async () => {
  const req = {physical_ram_gib:24, min_driver:"551.61", driver:"610.88", gpu_generations:["Ampere"],
    gpu_mib:11700, min_ram_gib:12, min_commit_gib:12, free_ram_gib:14, free_commit_gib:30,
    disk_free:100, blockers:["physical_ram"]};
  const {host,button,close}=await mount(false,true,req);
  try {
    expect(host.textContent).toContain("RAM이 32GB보다 적어 기존 방식인 Ollama를 씁니다.");
    expect(button("받기")).toBeUndefined();
    expect(button("Ollama").getAttribute("aria-pressed")).toBe("true");
  } finally { await close(); }
});

it("downloads engine assets with real progress and cancels without switching engines",async()=>{
  const {api,host,click,close}=await mount(false,true);
  try {
    await click("받기");
    expect(api.engineAssets).toHaveBeenCalledWith("start");
    expect(host.querySelector('[role="progressbar"]')?.getAttribute("aria-valuenow")).toBe("20");
    await click("취소");
    expect(api.engineAssets).toHaveBeenCalledWith("cancel");
    expect(api.setEngine).not.toHaveBeenCalled();
  } finally { await close(); }
});

it("previews engine files, blocks removal while running, and confirms in English", async () => {
  setLangForTest("en");
  const {api,host,button,click,close}=await mount(true,false,undefined,undefined,false,30_000_000_000);
  try {
    expect(host.textContent).toContain("30 GB of engine files to delete");
    await click("llama.cpp");
    await click("Enable llama.cpp");
    expect(button("Delete engine files").disabled).toBe(true);
    await click("Turn off");
    await click("Delete engine files");
    expect(host.querySelector('[role="alertdialog"]')?.textContent).toContain("Download");
    expect(api.engineDeleteAssets).not.toHaveBeenCalled();
    await click("Delete files");
    expect(api.engineDeleteAssets).toHaveBeenCalledTimes(1);
    expect(button("Ollama").getAttribute("aria-pressed")).toBe("true");
    expect(button("Delete engine files")).toBeUndefined();
    expect(host.textContent).not.toMatch(/[가-힣]/);
  } finally { await close(); }
});

