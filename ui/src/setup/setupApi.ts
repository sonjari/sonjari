/**
 * 첫 실행 화면이 부르는 곳 — 백엔드 `/v1/setup/*` (전략안 §43, P1·P2).
 *
 * 화면은 **계산하지 않는다.** 들어가는지·무엇을 권하는지는 백엔드가 이 PC 를 재서
 * 정한다(`setup_profile.recommend`). 화면이 VRAM 을 따로 계산하면 두 벌이 되고,
 * 두 벌은 반드시 갈린다.
 */
import { t } from "../i18n";
import { isMac } from "../platform";
import type { BackendBootstrap, SkillDomainsView } from "../types";

/** 그래픽카드 쓰는 법 (2026-11-11 대표 · 백엔드 `gpu_mode`) — 속도 우선 · 자동 · 그래픽카드 비워 두기. */
export type GpuMode = "speed" | "auto" | "keep_free";
export interface GpuModeView {
  mode: GpuMode;
  modes: GpuMode[];
  keep_free_gb: number;
  /** 이 PC 에서 램 부스트를 쓸 수 있나(윈도우 · 본체). 맥 · 위성이면 칸을 안 보인다. */
  available: boolean;
  boost_active: boolean;
}

export interface GpuCard {
  index: number;
  name: string;
  vram_total_gb: number;
  vram_used_gb: number;
  driver: string;
  display_active: boolean;
  /** 화면 출력·드라이버가 가져가는 몫. 백엔드 규칙 한 곳에서 온다(annotate_gpus). */
  reserve_gb: number;
  usable_gb: number;
  /** M1: NVIDIA 밖의 카드도 본다. 레지스트리에서 온 카드는 화면 출력 여부를 몰라 보수적으로 잡는다. */
  vendor?: "nvidia" | "amd" | "intel" | "other" | "apple";
  integrated?: boolean;
  backend?: "cuda" | "rocm" | "vulkan" | "metal";
  source?: "nvidia-smi" | "registry" | "apple";
  /** 애플 칩(2026-11-03 맥판): 그래픽카드 메모리가 따로 없어 통합 메모리를 「모델에 남는 몫」으로 센다(`apple_memory_card`). */
  unified?: boolean;
  memory?: { total_gb: number; gpu_limit_gb: number; others_gb: number; self_gb: number; model_share_gb: number;
             limit_source: string; others_source: string; swap_used_gb?: number | null };
}

export interface PcProfile {
  measured_at: string;
  os: string;
  cpu: string;
  ram_gb: number | null;
  gpus: GpuCard[];
  gpu_error: string;
  /** 윈도우 장치 오류 코드로 가른 드라이버 상태(2026-09-17). 사람이 할 일이 상태마다 다르다. */
  gpu_driver?: {
    state: "ok" | "missing" | "broken" | "disabled" | "reboot_pending" | "mismatch" | "smi_only" | "no_nvidia" | "unknown";
    code?: number;
    cards?: { name: string; code: number; driver: string }[];
  };
  disk_free_gb: number | null;
  ollama: { reachable: boolean; version: string; installed: string[]; vulkan_enabled: boolean; vulkan_setting?: "" | "on" | "off" };
  /** 위성이면 위 `ollama` 는 **본체 PC** 의 것이다 — 이 PC 의 Ollama 는 `local_ollama`(2026-11-03 맥 마법사가 둘을 섞어 보였다). */
  ollama_remote?: boolean;
  ollama_host?: string;
  local_ollama?: { reachable: boolean; version: string; installed: string[] } | null;
  apple?: boolean;
}

export interface ModelLink {
  label: string;
  url: string;
}

/** 등급마다 검증 1 + 외부 1 (docs/모델_큐레이션_2026-09-15). 외부 칸은 반드시 「미검증」으로 보인다. */
export interface ModelPick {
  /** `open_alternative` = 추천 모델의 라이선스에 조건이 있을 때 같이 내미는 **조건 없는** 차선책(§55-24 덧붙임 2). */
  /** `ram_boost` = 카드에 통째로 안 들어가도 남는 램이 받치는 MoE(2026-11-11 · 「램 부스트」). */
  kind: "verified" | "external" | "open_alternative" | "ram_boost";
  /** 「똑똑함 · 빠름」 둘로 나눠 권할 때의 역할(2026-10-28 · 첫 추천이 Swift 27B 일 때만 온다). */
  role?: "smart" | "fast" | "ram_boost";
  model_key: string;
  name: string;
  ollama_tag: string;
  num_ctx: number;
  vram_gb?: number;
  vram_estimate_gb?: number;
  download_gb: number;
  installed: boolean;
  license: string;
  confidence?: "measured" | "memory_only" | "measured_once";
  chain?: { ok: number; total: number; ctx: number } | null;
  evidence?: string[];
  caution?: string;
  links?: ModelLink[];
  checked_at?: string;
}

export interface Recommendation {
  /** `no_gpu`·`too_small` 은 막다른 「준비 중」이 아니라 이유와 권장 사양을 말한다. CPU 경로는 없다. */
  mode: "local" | "no_gpu" | "too_small" | "satellite";
  model_key: string | null;
  ollama_tag?: string;
  num_ctx: number | null;
  installed?: boolean;
  confidence?: "measured" | "memory_only" | "external" | "hardware";
  reasons: string[];
  warnings: string[];
  /** 마법사가 모델을 올리기 전에 **직접** 맞출 것. `ollama_gpu_only` = Ollama 가 NVIDIA 카드만 쓰게. */
  fixes?: string[];
  alternatives?: { model_key: string; num_ctx: number; vram_gb: number }[];
  /** 추천이 「그림 부속을 뗀 채」 올리라는 것인가(2026-10-12 — 16GB 급). 화면이 「글만 읽기」를 골라 두고 그렇게 적용한다. */
  text_only?: boolean;
  budget_gb?: number;
  tier_gb?: number | null;
  picks?: ModelPick[];
  card?: { name: string; vendor: string; backend: string; vram_total_gb: number } | null;
}

export interface CatalogModel {
  engine?: "ollama" | "llamacpp";
  agent_grade?: { model: string; measured: boolean; label: string; detail: string };
  memory_device?: string;
  minimum_vram_gb?: number;
  key: string;
  name: string;
  vendor: string;
  ollama_tag: string;
  download_gb: number;
  vram_gb: Record<string, number>;
  chain: { ok: number; total: number; ctx: number } | null;
  roles: string[];
  vision: boolean;
  blurb: string;
  /** 잰 근거가 있는 것만 — 잘하는 일 / 약한 일(§55-13 기대 맞추기). */
  good_at?: string;
  weak_at?: string;
  /** 제작사 주장 · 참고용 — 공식 카드의 「큰 모델 ○○ 와 같은 시험에서 비슷한 점수」. 우리가 잰 숫자가 아니다. */
  vendor_claim?: string;
  vendor_claim_links?: { label: string; url: string }[];
  vendor_claim_checked?: string;
  installed: boolean;
  fits: boolean;
  largest_fitting_ctx: number | null;
  /** 「램 부스트」로 열리는 창 하나(2026-11-11) — 카드엔 통째로 안 들어가도 남는 램이 받친다. 그 PC 에서 잰 남은 램 · 필요한 램. */
  ram_boost?: { ctx: number; ram_gb: number; ram_free_gb: number };
  /** 그림을 켠 채로는 빠듯해 「글만 읽기」로 보이고 그렇게 올리는 칸(2026-10-15 · 백엔드가 정한다). */
  text_only?: boolean;
  text_only_need_gb?: number | null;
  status: "verified" | "external";
  license: string;
  evidence: string[];
  caution: string;
  links: ModelLink[];
  checked_at: string;
  /** false 면 `vram_gb` 는 받는 크기로 **추정**한 값이다. */
  vram_measured: boolean;
  ollama_vram_gb?: Record<string, number>;
  // ── 아래 여섯 칸은 2026-10-08 에 늘었다. 옛 백엔드는 안 준다 — 없으면 화면은 예전과 똑같이 그린다. ──
  /** true = 널리 알려진 자유 라이선스(Apache-2.0·MIT). false = 조건이 붙은 라이선스. 화면은 조건의 **내용**을 풀어 쓰지 않는다. */
  license_open?: boolean;
  /** 라이선스 원문 주소. 없으면 빈 글. */
  license_url?: string;
  /** 같은 모델의 다른 크기끼리 같은 값 — 화면이 카드 하나로 합친다. 빈 글이면 단독 모델. */
  family?: string;
  /** 묶음의 이름(크기 표기를 뺀 이름). */
  family_name?: string;
  /** 양자화 코드(`IQ3_S`) — 화면에서는 `title` 로만 보인다. */
  quant?: string;
  /** 쉬운 말(「3비트」·「3비트 작게」) — 「크기 고르기」 칩의 글. */
  quant_label?: string;
  /** 그림 읽기를 켜고 끌 수 있는 모델인가(그림 부속을 따로 붙이는 모델). 옛 백엔드는 이 칸을 안 준다 — 줄을 안 그린다. */
  pictures_optional?: boolean;
  /** 「글만 읽기」로 올렸을 때 Ollama 에 생기는 이름. */
  text_only_tag?: string;
  /** 그림 부속을 떼면 덜 쓰는 그래픽카드 메모리(GB) — 백엔드가 잰 값. */
  text_only_saves_gb?: number;
  /** 「글만 읽기」로 올렸을 때 **잰** 메모리 — 창(토큰) → GB. 없는 창은 `vram_gb − text_only_saves_gb` 로 어림한다. */
  text_only_vram_gb?: Record<string, number>;
}

/** 허깅페이스에서 직접 고르기 (2026-10-01 밤) — 내려받기 **전에** 허깅페이스가 알려 준 것만. 크기 판정은 추정이다. */
export interface HfModel {
  repo: string;
  author: string;
  name: string;
  params_b: number | null;
  architecture: string;
  context_max: number;
  tools: boolean;
  /** 이 카드에 들어갈 가장 높은 비트(추정). */
  best_bits: number;
  downloads: number;
  likes: number;
  updated: string;
  vision: boolean;
  /** 규칙으로 고른 추천(잰 것 아님) — 믿을 만한 제작자 · 개조판 아님 · 3비트 이상 · 많이 받은 순. */
  recommended?: boolean;
  /** 이 제품에서 실제로 잰 계열이면 그 이름. */
  measured_family?: string;
  /** 안전 장치를 걷어 냈거나 역할극용으로 바꾼 개조판. */
  modded?: boolean;
  /** 확인한 사실만(2026-10-03) — official · official_base · pc_measured. 「추천」 대신 이것을 적는다. */
  checks?: HfCheck[];
  /** 이 PC 에서 실제로 올려 보고 잰 기록(그 저장소의 양자화 중 하나). */
  pc_measured?: PcMeasured & { quant: string };
}

export type HfCheck = "official" | "official_base" | "pc_measured";

export interface PcMeasured {
  /** GPU 에 다 올라간다고 잰 가장 큰 컨텍스트. */
  ceiling: number;
  tokens_per_sec: number | null;
}

export interface HfSearch {
  ok: boolean;
  error?: string;
  query?: string;
  sort?: "downloads" | "trending";
  models: HfModel[];
  hidden?: { no_tools: number; too_big: number };
}

export interface HfFile {
  quant: string;
  file: string;
  gb: number;
  bits: number;
  /** fits = 여유 있게 · tight = 컨텍스트를 줄여야 할 수 있음 · over = 안 들어감(추정). */
  fit: "fits" | "tight" | "over";
  /** Ollama 받기 이름 — `hf.co/작성자/저장소:양자화`. */
  tag: string;
  /** 여유 있게 들어가는 것 중 가장 큰 양자화(1비트 제외). */
  recommended?: boolean;
  /** 모델 파일만의 크기 · 화면 읽기 부속(mmproj) 크기 — `gb` 는 둘을 더한 받기 크기. */
  file_gb?: number;
  projector_gb?: number;
  /** 이 PC 에서 이 양자화를 실제로 잰 기록. */
  pc_measured?: PcMeasured;
}

export interface HfFiles {
  ok: boolean;
  error?: string;
  repo?: string;
  files: HfFile[];
  margin_gb?: number;
  /** 여유를 잰 대화 길이. */
  ctx?: number;
}

/** 이 PC Ollama 에 이미 있는 모델 — 도구 호출 여부는 Ollama `/api/show` 가 말한 것. */
/** 대화·코드는 **서로 다른 모델**을 쓴다 — 고르개는 어느 역할의 것인지 알고 있어야 한다. */
export type ModelRole = "chat" | "code";

/** 고르개 한 줄. `listed:false` 는 사용자가 직접 받아 둔 모델(우리가 능력을 잰 적 없음). */
export interface PickerModel {
  tag: string;
  name: string;
  vendor: string;
  listed: boolean;
  installed: boolean;
  fits: boolean;
  size_gb: number;
  num_ctx: number | null;
  vision: boolean;
  roles: string[];
  grade: { model: string; measured: boolean; label: string; detail: string };
  current: boolean;
  /** 빈 문자열이면 고를 수 있다. 값이 있으면 **그 이유를 적어서** 못 누르게 한다. */
  blocked: string;
  /** 고를 수는 있지만 알릴 것(예: 카드에 다 안 들어가 램과 나눠 돌림 · 2026-12-05). */
  note?: string;
  spill_possible?: boolean;
}

export interface ModelPickerView {
  role: ModelRole;
  current: string;
  budget_gb: number;
  satellite: boolean;
  models: PickerModel[];
  pulls: Record<string, PullState>;
  /** 코드 고르개에서만 — 지금 코드 모델보다 훨씬 큰 모델이 이 카드에 들어가면 그 하나(규칙 추천, 2026-10-01 밤). */
  suggestion?: CodeUpgrade | null;
}

export interface CodeUpgrade {
  tag: string;
  name: string;
  size_gb: number;
  params_b: number;
  current: string;
  current_params_b: number;
  installed: boolean;
  /** 왜 이것인가 — 규칙인지 잰 것인지 그대로 적는다. */
  basis: string;
  measured: boolean;
}

export interface SelectResult {
  ok: boolean;
  error?: string;
  role?: string;
  model?: string;
  num_ctx?: number;
  kept?: string;
  warnings?: string[];
}

/** 받아 둔 Ollama 모델 묶음 — 같은 가중치 파일을 쓰는 이름들(백엔드 ollama_storage.py · 2026-12-07). */
export interface StoredModelGroup {
  key: string;
  label: string;
  names: string[];
  size_bytes: number;
  /** 지우면 실제로 비는 크기 — 이 묶음만 쓰는 파일의 합. */
  frees_bytes: number;
  /** 지울 수 없는 까닭 — 비면 지울 수 있다. */
  protected: "" | "in_use" | "fallback" | "embedding" | "loaded";
  shared_only: boolean;
}

export interface ModelStorageView {
  dir: string;
  via: "ollama" | "files";
  busy: boolean;
  disk_free_bytes: number | null;
  total_bytes: number;
  groups: StoredModelGroup[];
}

export interface ModelRemoveResult {
  ok: boolean;
  error?: "busy" | "pulling" | "not_found" | "changed" | "protected" | "in_use" | "ollama_refused";
  removed?: string[];
  freed_bytes?: number;
}

export interface InstalledModel {
  name: string;
  size_gb: number;
  capabilities: string[];
  tools: boolean;
  embedding_only: boolean;
  catalog_key: string;
  status: "verified" | "external" | "unlisted";
}

export interface GpuFixResult {
  ok: boolean;
  error?: string;
  setting_written?: boolean;
  restarted?: "not_running" | "managed" | "external";
}

export interface PullState {
  model_key: string;
  status: "pulling" | "done" | "failed";
  completed: number;
  total: number;
  detail: string;
  /** 무슨 단계인가 — 받기 · 받은 파일 확인(크기 없음, 1~2분) · 마무리. 옛 백엔드는 안 보낸다(2026-09-29). */
  phase?: "downloading" | "verifying" | "finishing";
  /** 백엔드가 받은 뒤 바로 적용했으면 그 결과. */
  applied?: ApplyResult;
  /** 실패 원인 갈래(2026-10-01). 「ollama_not_running」이면 인터넷이 아니라 이 PC 의 Ollama 가 꺼진 것이다. */
  reason?: "ollama_not_running" | "disk_full" | "";
}

/** 받기 실패를 사람의 다음 할 일로 (2026-10-01 베타 첫 사용자: 연결 거부인데 「인터넷을 확인하라」고 했다). */
/**
 * 돌려 보기는 됐는데 그래픽카드에 얼마나 올라갔는지 못 읽었을 때 할 말 (2026-10-05).
 *
 * 화면에 내부 코드(`gpu_measurement_unavailable`)가 그대로 나왔다. 이 PC 에서는 마법사가 재는 바로 그 순간 다른 손자리가
 * 자기 모델을 올려 밀어낸 것이었다 — Ollama 를 같이 쓰는 프로그램이 있으면 새 사용자도 똑같이 본다. 다시 누르면 된다는 것을 말한다.
 */
export function pushedOutReason(seen?: string[]): string {
  const others = (seen ?? []).filter(Boolean);
  return others.length
    ? t("돌려 보기는 됐는데, 재는 순간 다른 모델({0})이 올라와 이 모델이 내려갔습니다 — 다른 프로그램이 같은 때 Ollama 를 쓴 것입니다. 기존 모델을 그대로 둡니다. 잠시 뒤 다시 적용해 주세요.", others.join(" · "))
    : t("돌려 보기는 됐는데 그래픽카드에 얼마나 올라갔는지 읽지 못했습니다. 기존 모델을 그대로 둡니다 — 잠시 뒤 다시 적용해 주세요.");
}

export function pullFailureText(pull: PullState): string {
  if (pull.reason === "ollama_not_running") {
    return (isMac ? t("Ollama 가 켜져 있지 않아 받지 못했습니다 — 위의 「Ollama 설치」를 먼저 눌러 주세요. 이미 깔았다면 응용 프로그램 폴더에서 Ollama 를 켠 뒤 다시 누르세요. ") : t("Ollama 가 켜져 있지 않아 받지 못했습니다 — 위의 「Ollama 설치」를 먼저 눌러 주세요. 이미 깔았다면 시작 메뉴에서 Ollama 를 켠 뒤 다시 누르세요. "))
      + t("회사 PC 라면 보안 프로그램이 Ollama 실행을 막았을 수 있습니다.");
  }
  if (pull.reason === "disk_full") {
    return t("디스크 공간이 모자라 받지 못했습니다({0}). 공간을 비운 뒤 다시 누르세요.", pull.detail);
  }
  return t("받지 못했습니다: {0}. 인터넷 연결과 디스크 여유를 확인한 뒤 다시 누르세요.", pull.detail);
}

export interface ModelsView {
  models: CatalogModel[];
  selection: { catalog_key: string; chat_model: string; num_ctx: number; reads_pictures?: boolean } | null;
  current_chat_model: string;
  /**
   * 지금 쓰는 대화 모델의 그림 읽기 — 목록 밖 모델(허깅페이스에서 고른 것)도 켜고 끌 수 있게 백엔드가 알려 준다.
   * `source_tag` 는 그림을 읽는 쪽 이름이다: 이 이름에 `eyes` 를 실어 `applyTag` 를 부른다. 옛 백엔드는 이 칸이 없다.
   */
  eyes?: { tag: string; reads_pictures: boolean; can_switch: boolean; source_tag: string; saves_gb: number; listed: boolean };
  pulls: Record<string, PullState>;
  satellite: boolean;
  source: "env" | "setup";
}

/** 고른 모델을 그래픽카드에 다 못 올렸을 때 사람이 고를 두 길(백엔드 `model_setup.way_out`). 모르는 값은 null 이다. */
export interface WayOutInfo {
  model_key: string;
  model_name: string;
  /** 이 모델이 가장 작은 창으로도 필요한 그래픽 메모리. */
  needs_gb: number;
  card: { total_gb: number | null; used_gb: number | null; free_gb: number | null };
  /** 닫을 수 있는 프로그램(윈도우 기본은 빠져 있다)과, 다 닫으면 들어가는가. 닫는 것은 사람이 한다. */
  close: { apps: string[]; would_fit: boolean | null };
  /** 지금 빈 자리에 들어가는 한 단계 작은 모델. 없으면 null. */
  smaller: {
    model_key: string; name: string; num_ctx: number; needs_gb: number; download_gb: number;
    installed: boolean; weak_at?: string; good_at?: string;
    /** 그림 부속을 뗀 채(글만 읽기)로 올리는 칸인가 — 그러면 적용 · 받기에 eyes=false 를 준다(2026-10-26). */
    text_only?: boolean;
  } | null;
}

export interface ApplyResult {
  ok: boolean;
  error?: string;
  bench?: { ok: boolean; tokens_per_sec?: number; load_sec?: number; error?: string };
  kept?: string;
  /** 올린 뒤 실제로 그래픽카드에 올라간 비율(`/api/ps`). 낮으면 CPU 로 돈다. */
  offload?: { gpu_share: number | null; /** 못 읽었을 때 그 순간 Ollama 에 떠 있던 모델들. */ seen?: string[] };
  spill?: { cpu_gib: number; gpu_share: number } | null;
  warnings?: string[];
  capabilities?: string[];
  /** 적용된 선택 — 모델 태그와 컨텍스트(백엔드 `_measure_and_save`). */
  selection?: { chat_model: string; num_ctx: number };
  /** 메모리가 모자라 못 올렸을 때 그 카드를 지금 쓰는 프로그램(백엔드 `gpu_users`). 윈도우는 프로그램별 양을 안 준다. */
  gpu_users?: { used_gb?: number; total_gb?: number; apps?: string[] };
  /** 그래픽카드에 다 못 올렸을 때의 두 길. 재료를 못 만들었으면 빈 객체다 — 화면은 예전 글을 쓴다. */
  way_out?: WayOutInfo | Record<string, never>;
}

export function appliedModelSpeed(result: ApplyResult): string {
  const speed = result.bench?.tokens_per_sec;
  if (!result.ok || speed === undefined) return "";
  return t("실측 초당 {0}토큰", Number(speed.toFixed(1)));
}

export function appliedModelSpill(result: ApplyResult): string {
  if (!result.ok || !result.spill) return "";
  return result.spill.cpu_gib > 0
    ? t("일부({0}GiB)가 CPU 램으로 넘쳤습니다. 느려질 수 있습니다.", result.spill.cpu_gib.toFixed(1))
    : t("일부가 CPU 램으로 넘쳤습니다. 느려질 수 있습니다.");
}

// ── 지침 가져오기 (P4) ──────────────────────────────────────────────────────
// 미리보기·넣기는 **경로가 아니라 후보 id** 를 보낸다. 후보 목록은 백엔드만 만든다.

export type ImportStatus = "same" | "changed" | "missing" | "unreadable";
// Claude Desktop 의 지침(사용자 지정 › 지침·프로젝트 지침)은 계정에 있어 PC 에 파일이 없다 — 붙여 넣어 받는다(2026-09-16).
export type PasteTool = "claude_desktop" | "manus" | "windsurf" | "other";

export interface ImportCandidate {
  id: string;
  tool: string;
  tool_name: string;
  scope: "global" | "project";
  path: string;
  exists: boolean;
  size: number;
  modified_at: number | null;
  readable: boolean;
  skip_reason: "" | "settings_file" | "sensitive_location";
  too_large: boolean;
  imported?: { import_id: number; status: ImportStatus };
}

export interface ImportScan {
  project: string;
  project_error: "" | "project_not_found";
  candidates: ImportCandidate[];
  max_bytes: number;
}

/** 걷은 자리(`secret`)의 `v` 는 표시 글자다 — 원문 비밀은 화면에 오지 않는다. */
export interface ImportSegment {
  t: "text" | "secret" | "contact";
  v: string;
  label?: string;
}

export interface ImportPreviewItem {
  id: string;
  tool?: string;
  tool_name?: string;
  scope?: string;
  path?: string;
  error?: string;
  sha256?: string;
  chars?: number;
  segments?: ImportSegment[];
  secrets?: Record<string, number>;
  secret_total?: number;
  contacts?: Record<string, number>;
  contact_total?: number;
}

export interface PasteInput {
  tool: PasteTool;
  text: string;
  sha256?: string;
}

export interface ImportCommitResult {
  ok: boolean;
  saved: { import_id: number; id: string; source_path: string; secret_total: number }[];
  refused: { id: string; error?: string }[];
}

export interface ImportedItem {
  import_id: number;
  tool: string;
  tool_name: string;
  scope: string;
  source_path: string;
  imported_at: number;
  updated_at: number;
  chars: number;
  text: string;
  secrets: Record<string, number>;
  secret_total: number;
  status: ImportStatus;
}

// ── 다른 도구에 잇기 (P5) ───────────────────────────────────────────────────
// 설정 파일에 넣는 것에는 비밀이 없다(토큰 파일 경로만). 무엇을 넣는지는 백엔드가 정한다.

export type ConnectClientId = "claude_desktop" | "claude_code" | "cursor" | "codex";

export interface ConnectClient {
  id: ConnectClientId;
  name: string;
  installed: boolean;
  registered: boolean | null;
  can_apply: boolean;
  reason: string;
  running?: boolean;
  /** Claude Desktop 이 닫히면 잇겠다고 기다리는 중. */
  waiting_for_close?: boolean;
  config_paths?: string[];
  cli?: string;
  /** 12-01 위임 훅 — Claude Code · Codex 행에만 실린다. */
  delegation_hook?: DelegationHookStatus;
}

/** 위임 훅 상태(백엔드 `delegate_install.claude_status` · `codex_status`). effective: 이 프로젝트에서 실제로 도는지(null = 아직 모름). */
export interface DelegationHookStatus {
  enabled: boolean;
  installed: boolean;
  effective?: boolean | null;
  project_allows_hooks?: boolean | null;
  last_observed_at?: number | null;
  reason: string;
  profile?: string;
}

export interface ConnectScan {
  server_name: string;
  clients: ConnectClient[];
  hooks: { claude_code_session_start: boolean; can_apply: boolean };
  not_supported: { name: string; reason: string }[];
}

export interface ConnectResult {
  ok: boolean;
  error?: string;
  detail?: string;
  manual?: string;
  backups?: string[];
}

export interface ConnectionTarget {
  client: string; name: string; profile_id: string; path: string;
  detected: boolean; registered: boolean; reason: string; receipt_id?: string;
}
export interface ConnectionReceipt {
  receipt_id: string; profile_id: string; name: string; path: string;
}
export type ConnectionPreview = import("../workspace/HermesCard").HermesPreview & {
  redacted_diff: string;
};

/** Claude Desktop 을 닫고 → 잇고 → 다시 켠 결과. `desktop` 은 그 앱에 일어난 일이다(잇기의 성패는 `ok`). */
export interface ConnectRestartResult extends ConnectResult {
  desktop?: "was_not_running" | "restarted" | "closed_only";
}

// ── 첫 실행 판정 · Ollama 한 번 설치 · 기억 복제 폴더 (W1·W2) ──────────────────────

export interface SetupStateView {
  completed: boolean;
  steps: string[];
  completed_at?: number | null;
}

export type OllamaPhase = "idle" | "resolving" | "downloading" | "verifying" | "extracting" | "starting" | "ready" | "error";

export interface OllamaStatus {
  running: boolean;
  version: string;
  bundled: string;
  /** 우리가 깐 Ollama 에 모델을 돌리는 `llama-server.exe` 가 없다 — 서버는 켜져도 모델은 하나도 못 올린다(2026-09-18 노트북). */
  runner_missing?: boolean;
  manual_reinstall?: boolean;
  managed: boolean;
  can_install: boolean;
  source: string;
  install: { phase: OllamaPhase; received?: number; total?: number; version?: string; error?: string };
}

export interface BackupGeneration {
  generation: string;
  created_at: number;
  reason: string;
  tables: Record<string, number>;
  files: string[];
}

export interface BackupStatus {
  enabled: boolean;
  root: string;
  keep: number;
  generations: BackupGeneration[];
  latest: BackupGeneration | null;
  memory_empty: boolean;
  delete_confirmation: string;
}

/** 가이드 스킬 `sonjari-guide` (인수인계 H1-b) — Claude 가 온텔릭을 언제·어떻게 부르는지. */
export interface GuideSkillStatus {
  name: string;
  /** plugin: 클로드에 깔린 손자리 플러그인의 가이드 경로(없으면 "" · 옛 백엔드는 칸 없음) — 있으면 앱은 사본을 넣지 않는다(2026-11-13). */
  claude_code: { installed: boolean; path: string; available: boolean; foreign: boolean; plugin?: string };
  zip: { exists: boolean; path: string };
  notes?: Record<string, GuideNoteRow>;
}
export type GuideSkillAction =
  | "install_claude_code"
  | "remove_claude_code"
  | "build_zip"
  | "install_note"
  | "remove_note"
  | "manual_note";
/** 전역 지침(CLAUDE.md · AGENTS.md) — 스킬과 달리 **매번 읽힌다**. 온텔릭 관련이면 스킬 파일을 보라고 가리킨다. */
export interface GuideNoteRow {
  path: string;
  exists: boolean;
  installed: boolean;
  guide_path: string;
  guide_exists: boolean;
}
export interface GuideSkillResult {
  ok: boolean;
  path?: string;
  backup?: string;
  error?: string;
  text?: string;
  guide_path?: string;
}

/** 컨텍스트 상한 한 칸 — 이 PC 에서 그 크기로 **실제로 올려 본** 결과(2026-09-23). */
export interface ContextRung {
  num_ctx: number;
  passed: boolean;
  /** 떨어진 까닭: not_fully_on_gpu · context_clamped · too_slow · load_failed 류 */
  why: string;
  gpu_share?: number | null;
  tokens_per_sec?: number;
  vram_gb?: number;
  error?: string;
}
export interface ContextCeiling {
  ok: boolean;
  model: string;
  ceiling: number;
  model_max: number;
  stopped: string;
  steps: ContextRung[];
  took_sec: number;
  measured_at: string;
  error?: string;
  /** 「더 쥐어짜기」를 했으면 — 어디서 어디까지 올렸나. */
  squeezed?: { from: number; to: number; below: number; stopped: string; took_sec: number; at: string };
}
export interface ContextView {
  chat_model: string;
  num_ctx: number;
  ceilings: Record<string, ContextCeiling>;
  measuring: boolean;
  /** 재는 중이면 지금까지의 칸과 올리는 중인 크기(-1 = 상한으로 다시 올리는 중). */
  live: { model: string; model_max: number; steps: ContextRung[]; loading: number } | null;
  /** Ollama 전체 기본값(`OLLAMA_CONTEXT_LENGTH`). `ours` = 온텔릭이 넣은 값. */
  global: { value: string; ours: boolean };
  /** 30분마다 보는 감시 — 잴 때와 모델 카드에 붙은 프로그램이 달라졌나. GB 추정은 없다(역검증에서 틀림). */
  watch?: { state: "changed" | "steady" | "unknown"; left?: string[]; joined?: string[]; measured_at?: string };
}
export interface ContextApplyResult {
  ok: boolean;
  error?: string;
  num_ctx?: number;
  global?: { ok: boolean; error?: string; current?: string; restarted?: string };
}

// ── 「나에 대한 지침」 (2026-10-18) ─────────────────────────────────────────────
// ★ 매 턴 실리는 프로필 파일(`JARVIS_PROFILE.md`)에 화면이 없었고, 지침 가져오기는 아무 데도 안 쓰였다. 둘을 파일 하나로
//   모은다(백엔드 `about_me.py`). 화면은 줄을 **만들지 않는다** — 카드 답 → 줄은 백엔드 결정론 코드 한 곳이다.
export type AboutMeLength = "" | "short" | "normal" | "long";
export type AboutMeTone = "" | "casual" | "polite";

export interface AboutMeAnswers {
  user_label: string;
  work_text: string;
  length: AboutMeLength;
  tone: AboutMeTone;
  sites: string[];
  avoid_text: string;
}

/** 길이 자 — 대화 판에 실제로 실리는 블록을 우리가 잰 글자/토큰 비율로 잰다. */
export interface AboutMeMeter {
  sent_chars: number;
  tokens: number;
  num_ctx: number;
  share: number;
  share_pct: number;
  warn: boolean;
  warn_share: number;
  chars_per_token: number;
}

export interface AboutMeView extends AboutMeMeter {
  ok: boolean;
  error?: string;
  message?: string;
  path: string;
  exists: boolean;
  content_raw: string;
  chars: number;
  max_chars: number;
  truncated: boolean;
  has_card: boolean;
  answers: AboutMeAnswers;
  saved?: boolean;
  card_lines?: string[];
  added?: number;
  refused?: { index: number; reason: string }[];
}

export interface AboutMeCardPreview extends AboutMeMeter {
  ok: boolean;
  error?: string;
  answers: AboutMeAnswers;
  card_lines: string[];
  content_raw: string;
  chars: number;
  max_chars: number;
  fits: boolean;
}

/** 「보내는 답」 — 사이트는 쉼표 글 그대로 보내도 백엔드가 나눈다. */
export type AboutMeAnswersInput = Omit<AboutMeAnswers, "sites"> & { sites: string[] | string };

export interface AboutMeImportLine {
  index: number;
  raw: string;
  allowed: boolean;
  reason: "" | "blank" | "secret" | "already";
}

export interface AboutMeImportLines {
  ok: boolean;
  error?: string;
  import_id: number;
  tool_name: string;
  source_path: string;
  lines: AboutMeImportLine[];
  allowed_count: number;
}

export interface EngineAssets {
  status: "missing" | "downloading" | "retrying" | "verifying" | "unpacking" | "cancelling" | "cancelled" | "ready" | "failed";
  completed: number;
  total: number;
  required_free: number;
  delete_bytes?: number;
  variant?: "cuda12" | "cuda13";
  retry_in_sec?: number;
  error?: string | null;
}

export interface EngineRequirements {
  min_driver: string;
  driver: string | null;
  gpu_generations: string[];
  gpu_mib: number;
  physical_ram_gib: number;
  min_ram_gib: number;
  min_commit_gib: number;
  free_ram_gib: number | null;
  free_commit_gib: number | null;
  disk_free: number;
  blockers: string[];
  /** 커밋 부족일 때만: 가상 메모리 꺼짐 · 크기 고정 · 시스템 관리 (12-10) */
  pagefile?: "off" | "fixed" | "auto" | null;
}

export interface EngineTuning {
  state: "disabled" | "waiting" | "measuring" | "default" | "saved";
  reason: string | null;
  selected: string | null;
  completed?: number;
  total?: number;
  profile?: string | null;
  tokens_per_sec?: number;
}

export interface EngineStatus {
  eyes?: {reads_pictures: boolean; can_switch: boolean; source_tag: string} | null;
  supported: boolean;
  installed: boolean;
  executable: boolean;
  enabled: boolean;
  running: boolean;
  assets?: EngineAssets | null;
  requirements?: EngineRequirements | null;
  tuning?: EngineTuning | null;
  fallback_error?: string | null;
  ollama_recovery_pending?: boolean;
  planned_window?: number | null;
  min_free_ram_gib?: number | null;
  state: "off" | "starting" | "running" | "paused" | "failed";
  card: string | null;
  total_mib: number | null;
  used_mib: number | null;
  threshold_mib: number | null;
  profile: string | null;
  slots: number | null;
  window: number | null;
  saved: number;
  saved_bytes: number;
  first_chunk_s: number | null;
  cache_ratio: number | null;
  paused_features: string[];
  model: { key?: string; name: string; vendor: string; license: string; download_gb: number; ram_gb: number;
    measurements: [string, string][]; caution: string; sources?: string[]; primary?: boolean; status?: string };
}

/** 엔진을 바꾸는 동안 지금 실제로 하고 있는 단계(`GET /v1/engine/progress` · 12-05). 바이트는 `verify_model` 에서만 온다. */
export interface EngineProgress {
  stage: string;
  read_bytes?: number;
  total_bytes?: number;
}

export interface ByokStatus {
  enabled: boolean;
  version: number;
  selection: { endpoint: string; model: string; custom: boolean } | null;
  recommendations: { id: string; name: string; input: string; cached: string; output: string }[];
  /** 무료 모델(12-07) — 옛 백엔드엔 없다. `needs_key: false` 면 키 없이 부른다(Kilo). */
  free_models?: { id: string; name: string; provider: "kilo" | "openrouter"; needs_key: boolean }[];
  /** 오픈라우터 키가 보안 저장소에 있나(로그인으로 받았거나 붙여 넣은 것). */
  has_openrouter_key?: boolean;
  /** 켜진 무료 사슬 — 먼저 쓸 것부터(12-07). 옛 백엔드엔 없다. */
  free_chain?: ByokProvider[];
  /** 공급자별 한도가 풀리는 때(epoch 초) — 쉬는 중이 아니면 null. */
  free_cooldowns?: Partial<Record<ByokProvider, number | null>>;
  /** 오픈라우터 키의 한도 · 사용량(GET /api/v1/key · 5분 캐시) — 아직 모르면 null. */
  openrouter_key_info?: OpenRouterKeyInfo | null;
  /** 「로컬이 준비되는 동안만 무료로 메우기」(12-07) — 켜져 있으면 무료 모델은 그동안에만 쓴다. 기본 꺼짐 · 옛 백엔드엔 없다. */
  warm_bridge?: boolean;
  /** 「긴 페이지는 무료 모델이 필요한 부분만 골라 주기」(12-08) — 번호만 고르고 읽기는 이 PC. 기본 꺼짐 · 옛 백엔드엔 없다. */
  section_helper?: boolean;
}

export type ByokProvider = "kilo" | "openrouter";

export interface OpenRouterKeyInfo {
  limit: number | null;
  usage: number | null;
  limit_remaining: number | null;
  is_free_tier: boolean | null;
  checked_at: number;
  free_daily?: { used: number; limit: number; remaining: number };
}

/** 무료 사슬 켜기 — 한 번 누르면 동의 + 켜짐(12-07). */
export interface ByokChainChoice {
  chain: ByokProvider[];
  consent: boolean;
  version: number;
  free_consent: boolean;
}

export interface ByokChoice {
  consent: boolean;
  version: number;
  model: string;
  custom: boolean;
  endpoint?: string;
  key?: string;
  /** 무료 모델은 「공급자가 기록 · 학습에 쓸 수 있음」에 따로 동의해야 켜진다. */
  free_consent?: boolean;
}

export interface OpenRouterLoginState {
  state: "idle" | "waiting" | "exchanging" | "done" | "failed" | "expired";
  url?: string;
  error?: string;
}

export interface SetupApi {
  byokStatus?(): Promise<ByokStatus>;
  /** 오픈라우터 로그인으로 키 받기 — 백엔드가 브라우저를 연다. 옛 백엔드엔 없다. */
  openrouterLogin?(): Promise<OpenRouterLoginState>;
  openrouterLoginStatus?(): Promise<OpenRouterLoginState>;
  /** 오픈라우터 키 정보를 새로 묻는다(5분 안엔 캐시) · 연결 끊기는 이 PC 의 키만 지운다(오픈라우터 쪽 키는 그대로). */
  openrouterKeyInfo?(): Promise<ByokStatus>;
  openrouterDisconnect?(): Promise<ByokStatus>;
  byokSet?(choice: (ByokChoice & { enabled: true }) | (ByokChainChoice & { enabled: true }) | { enabled: false } | { warm_bridge: boolean } | { section_helper: boolean }): Promise<ByokStatus>;
  byokTest?(choice: ByokChoice): Promise<{ text: boolean; tools: boolean }>;
  engineStatus?(): Promise<EngineStatus>;
  setEngine?(enabled: boolean, wizardTune?: boolean): Promise<EngineStatus>;
  engineProgress?(): Promise<EngineProgress>;
  engineAssets?(action: "start" | "cancel"): Promise<EngineAssets>;
  engineDeleteAssets?(): Promise<EngineStatus>;
  enginePagefileSettings?(): Promise<{opened: boolean}>;
  engineSkipWizard?(modelKey: string): Promise<EngineTuning & {ok: boolean}>;
  connectionTargets(): Promise<{ targets: ConnectionTarget[] }>;
  connectionReceipts(): Promise<{ receipts: ConnectionReceipt[] }>;
  connectionPreview(profile: string): Promise<ConnectionPreview>;
  connectionApply(plan: string, match: boolean): Promise<ConnectResult>;
  connectionCheck(receipt: string): Promise<ConnectResult>;
  connectionUndo(receipt: string): Promise<ConnectResult>;
  setupState(): Promise<SetupStateView>;
  finishSetup(steps: string[]): Promise<SetupStateView>;
  ollamaStatus(): Promise<OllamaStatus>;
  ollamaInstall(): Promise<{ ok: boolean; error?: string; phase?: OllamaPhase }>;
  /** 고장난 우리 Ollama 를 끄고 새 자리로 옮겨 켠다. 사람이 깐 Ollama 는 `not_ours` 로 거절한다. */
  ollamaRepair(): Promise<{ ok: boolean; error?: string; phase?: OllamaPhase; stopped?: number }>;
  ollamaGpuOnly(): Promise<GpuFixResult>;
  backupStatus(): Promise<BackupStatus>;
  backupRestore(generation: string): Promise<{ ok: boolean; error?: string; tables?: Record<string, number> }>;
  /** 「문제 보내기」 — 마법사에서 막힌 사람도 보낼 수 있게(2026-10-06). 작업 화면과 같은 백엔드 문이다. */
  reportPreview(jobId?: string): Promise<{ id: string; text: string; to: string }>;
  reportSend(id: string, note: string, consent: boolean): Promise<{ ok: boolean; id?: string; error?: string }>;
  skillDomains(): Promise<SkillDomainsView>;
  applySkillDomains(domains: string[]): Promise<SkillDomainsView>;
  connectScan(): Promise<ConnectScan>;
  connectApply(client: ConnectClientId): Promise<ConnectResult>;
  connectRemove(client: ConnectClientId): Promise<ConnectResult>;
  /** 사람이 「다시 켤까요?」에 누른 뒤에만 부른다 — Claude Desktop 에서 돌던 일이 끊긴다. */
  connectRestartDesktop(): Promise<ConnectRestartResult>;
  connectVerify(): Promise<{ ok: boolean; tool_count?: number; error?: string }>;
  connectHook(enabled: boolean): Promise<ConnectResult>;
  /** 헤르메스 미리보기 · 계획(12-01 W4) — model_overlap 이 있으면 화면이 맞추기를 묻는다. */
  hermesPreview(): Promise<import("../workspace/HermesCard").HermesPreview>;
  hermesConnect(planId: string, matchModel: boolean): Promise<ConnectResult>;
  /** 위임 훅 켜기/끄기 — 돌려받는 `delegation_hook` 이 새 상태다. */
  connectDelegationHook(client: "claude_code" | "codex", enabled: boolean): Promise<ConnectResult & { delegation_hook?: DelegationHookStatus }>;
  guideSkillStatus(): Promise<GuideSkillStatus>;
  guideSkill(action: GuideSkillAction, client?: string): Promise<GuideSkillResult>;
  openGuideSkillFolder(): Promise<{ ok: boolean; path?: string }>;
  profile(fresh?: boolean): Promise<PcProfile>;
  recommendation(): Promise<Recommendation>;
  models(): Promise<ModelsView>;
  /** `applyCtx` 를 주면 다 받은 뒤 **백엔드가** 적용한다 — 마법사를 닫아도 적용된다. */
  pull(modelKey: string, applyCtx?: number, eyes?: boolean, ramBoost?: boolean, wizardTune?: boolean): Promise<PullState & { ok: boolean; error?: string }>;
  /** `eyes: false` — 그림 부속을 뺀 「글만 읽기」로 올린다. 안 주면 예전 그대로 그림을 읽게 올린다. */
  apply(modelKey: string, numCtx: number, eyes?: boolean, ramBoost?: boolean): Promise<ApplyResult>;
  installedModels(): Promise<{ models: InstalledModel[] }>;
  /** 받아 둔 모델 정리 — 옛 백엔드엔 없다(2026-12-07). */
  modelStorage?(): Promise<ModelStorageView>;
  /** 사람이 확인 창에서 누를 때만. `names` 는 화면이 본 묶음 — 그사이 바뀌었으면 백엔드가 `changed` 로 거절한다. */
  removeStoredModel?(key: string, names: string[]): Promise<ModelRemoveResult>;
  /** 모델 자리 — 이 맥(이 PC) / 집 PC. 옛 백엔드엔 없다(2026-11-03 설계_짝짓기_모델자리 순서 1). */
  modelPlace?(): Promise<ModelPlaceView>;
  setModelPlace?(place: "this_pc" | "home_pc"): Promise<ModelPlaceResult>;
  setHomeModel?(tag: string, numCtx?: number): Promise<ModelPlaceResult>;
  /** 짝짓기(2026-11-03 설계_짝짓기_모델자리 순서 2). 집 PC 쪽: 띠 · 연결된 기기. 이 맥 쪽: 찾기 · 청하기 · 코드 넣기 · 끊기. */
  pairPending?(): Promise<{ requests: PairRequestView[] }>;
  pairReject?(requestId: string): Promise<{ ok: boolean }>;
  pairDevices?(): Promise<{ devices: PairedDevice[] }>;
  pairRevoke?(deviceId: string): Promise<{ ok: boolean }>;
  pairDiscover?(address?: string): Promise<{ found: FoundHome[] }>;
  pairStart?(home: FoundHome): Promise<{ ok: boolean; error?: string; expires_in?: number }>;
  pairFinish?(code: string): Promise<ModelPlaceResult & { tries_left?: number }>;
  pairForget?(): Promise<ModelPlaceResult>;
  /** 밖에서도 쓰기 — 테일스케일 체크 목록(설계_밖에서도쓰기_테일스케일 §2-2). */
  outsideStatus?(): Promise<OutsideStatus>;
  gpuMode?(): Promise<GpuModeView>;
  setGpuMode?(mode: GpuMode): Promise<GpuModeView>;
  outsideStep?(step: OutsideStepName): Promise<{ ok: boolean; url?: string; error?: string }>;
  /** 머리의 모델 이름을 눌렀을 때 — 카탈로그 + 이 PC 가 받아 둔 것을 합친 한 번의 답. */
  modelPicker(role: ModelRole): Promise<ModelPickerView>;
  selectModel(tag: string, role: ModelRole, numCtx?: number): Promise<SelectResult>;
  contextStatus(): Promise<ContextView>;
  measureContext(model?: string): Promise<{ ok: boolean; error?: string }>;
  /** 잰 상한과 그 위 첫 불합격 칸 사이를 두 번 더 올려 본다(10-25 「더 쥐어짜기」). */
  squeezeContext(model?: string): Promise<{ ok: boolean; error?: string }>;
  /** `numCtx` = 잰 칸 하나(09-29 칸별 고르기). 비우면 잰 상한. */
  applyContext(model: string, alsoGlobal: boolean, numCtx?: number): Promise<ContextApplyResult>;
  /** `role: "code"` 면 다 받은 뒤 코드 역할에만 적용한다(대화 모델은 그대로). */
  /** `eyes: false` — 다 받은 뒤 그림 부속을 뺀 「글만 읽기」로 적용한다. 안 주면 예전 그대로다. */
  pullTag(tag: string, applyCtx?: number, role?: ModelRole, eyes?: boolean): Promise<PullState & { ok: boolean; error?: string }>;
  applyTag(tag: string, numCtx?: number, eyes?: boolean): Promise<ApplyResult>;
  hfSearch(query: string, usableGb: number, sort?: "downloads" | "trending"): Promise<HfSearch>;
  /** `ctx` = 받은 뒤 적용할 대화 길이 — 여유를 그 길이에서 잰다(2026-10-03). */
  hfFiles(repo: string, usableGb: number, ctx?: number): Promise<HfFiles>;
  importScan(project: string): Promise<ImportScan>;
  importPreview(project: string, ids: string[], paste: PasteInput | null, redactContacts: boolean): Promise<{ items: ImportPreviewItem[] }>;
  importCommit(
    project: string,
    items: { id: string; sha256: string }[],
    paste: PasteInput | null,
    redactContacts: boolean,
  ): Promise<ImportCommitResult>;
  importList(): Promise<{ count: number; items: ImportedItem[] }>;
  importRemove(importId: number): Promise<{ ok: boolean; error?: string }>;
  aboutMe(): Promise<AboutMeView>;
  /** 원문 저장(개발자 편집기). 상한을 넘으면 `{ok:false, error:"too_long"}` — 파일은 그대로다. */
  aboutMeSave(content: string): Promise<AboutMeView>;
  aboutMeCardPreview(answers: AboutMeAnswersInput, lang: string): Promise<AboutMeCardPreview>;
  aboutMeCardSave(answers: AboutMeAnswersInput, lang: string): Promise<AboutMeView>;
  aboutMeImportLines(importId: number): Promise<AboutMeImportLines>;
  aboutMeAppendImport(importId: number, lines: number[]): Promise<AboutMeView>;
  aboutMeOpen(): Promise<{ ok: boolean; path?: string; error?: string }>;
}

export function createSetupApi(bootstrap: BackendBootstrap): SetupApi {
  async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
    if (!bootstrap.controlToken) {
      throw new Error(t("Sonjari에 연결하지 못했습니다. 앱 백엔드를 다시 시작해 주세요."));
    }
    const headers = new Headers(init.headers);
    headers.set("Content-Type", "application/json");
    headers.set("X-JARVIS-TOKEN", bootstrap.controlToken);
    const response = await fetch(`${bootstrap.baseUrl}${path}`, { ...init, headers });
    if (!response.ok) throw new Error(`${response.status} ${await response.text()}`.trim());
    return response.json() as Promise<T>;
  }
  return {
    setupState: () => call("/v1/setup/state"),
    byokStatus: () => call("/v1/settings/model-api"),
    byokSet: body => call("/v1/settings/model-api", { method: "PUT", body: JSON.stringify(body) }),
    byokTest: body => call("/v1/settings/model-api/test", { method: "POST", body: JSON.stringify(body) }),
    openrouterLogin: () => call("/v1/settings/model-api/openrouter-login", { method: "POST", body: "{}" }),
    openrouterLoginStatus: () => call("/v1/settings/model-api/openrouter-login"),
    openrouterKeyInfo: () => call("/v1/settings/model-api/openrouter-key"),
    openrouterDisconnect: () => call("/v1/settings/model-api/openrouter-key", { method: "DELETE" }),
    engineStatus: () => call("/v1/engine"),
    engineAssets: action => call("/v1/engine/assets", {method: "POST", body: JSON.stringify({action})}),
    engineDeleteAssets: () => call("/v1/engine/assets", {method: "DELETE"}),
    enginePagefileSettings: () => call("/v1/engine/pagefile-settings", {method: "POST"}),
    engineSkipWizard: model_key => call("/v1/setup/benchmark", {method: "POST", body: JSON.stringify({model_key, skip_wizard:true})}),
    setEngine: (enabled, wizard_tune) => call("/v1/engine", {method: "POST", body: JSON.stringify({enabled, wizard_tune})}),
    engineProgress: () => call("/v1/engine/progress"),
    finishSetup: (steps) => call("/v1/setup/state", { method: "POST", body: JSON.stringify({ completed: true, steps }) }),
    ollamaStatus: () => call("/v1/setup/ollama"),
    ollamaInstall: () => call("/v1/setup/ollama/install", { method: "POST", body: "{}" }),
    ollamaRepair: () => call("/v1/setup/ollama/repair", { method: "POST", body: "{}" }),
    ollamaGpuOnly: () => call("/v1/setup/ollama/gpu-only", { method: "POST", body: "{}" }),
    backupStatus: () => call("/v1/backup"),
    backupRestore: (generation) => call("/v1/backup/restore", { method: "POST", body: JSON.stringify({ generation }) }),
    reportPreview: (jobId = "") => call(`/v1/report/preview?job_id=${encodeURIComponent(jobId)}`),
    reportSend: (id, note, consent) => call("/v1/report/send", { method: "POST", body: JSON.stringify({ id, note, consent }) }),
    skillDomains: () => call("/v1/skills/domains"),
    applySkillDomains: (domains) => call("/v1/skills/domains", { method: "POST", body: JSON.stringify({ domains }) }),
    profile: (fresh = false) => call(`/v1/setup/profile${fresh ? "?fresh=true" : ""}`),
    recommendation: () => call("/v1/setup/recommendation"),
    models: () => call("/v1/setup/models"),
    modelPlace: () => call("/v1/model-place"),
    setModelPlace: (place) => call("/v1/model-place", { method: "POST", body: JSON.stringify({ place }) }),
    setHomeModel: (tag, numCtx = 0) => call("/v1/model-place/home-model", { method: "POST", body: JSON.stringify({ tag, num_ctx: numCtx }) }),
    pairPending: () => call("/v1/pair/pending"),
    pairReject: (requestId) => call("/v1/pair/reject", { method: "POST", body: JSON.stringify({ request_id: requestId }) }),
    pairDevices: () => call("/v1/pair/devices"),
    pairRevoke: (deviceId) => call("/v1/pair/revoke", { method: "POST", body: JSON.stringify({ device_id: deviceId }) }),
    pairDiscover: (address = "") => call("/v1/pair/discover", { method: "POST", body: JSON.stringify({ address }) }),
    pairStart: (home) => call("/v1/pair/start", { method: "POST", body: JSON.stringify(home) }),
    pairFinish: (code) => call("/v1/pair/finish", { method: "POST", body: JSON.stringify({ code }) }),
    pairForget: () => call("/v1/pair/forget", { method: "POST", body: "{}" }),
    outsideStatus: () => call("/v1/outside/status"),
    outsideStep: (step) => call(`/v1/outside/step/${step}`, { method: "POST", body: "{}" }),
    pull: (modelKey, applyCtx, eyes, ramBoost, wizardTune) =>
      call("/v1/setup/models/pull", { method: "POST", body: JSON.stringify({ model_key: modelKey, apply_ctx: applyCtx ?? 0, ...(eyes === undefined ? {} : { eyes }),
        ...(ramBoost ? { ram_boost: true } : {}), ...(wizardTune ? { wizard_tune: true } : {}) }) }),
    apply: (modelKey, numCtx, eyes, ramBoost) =>
      call("/v1/setup/models/apply", {
        method: "POST",
        body: JSON.stringify({ model_key: modelKey, num_ctx: numCtx, ...(eyes === undefined ? {} : { eyes }),
          ...(ramBoost ? { ram_boost: true } : {}) }),
      }),
    installedModels: () => call("/v1/setup/models/installed"),
    modelStorage: () => call("/v1/setup/models/storage"),
    removeStoredModel: (key, names) =>
      call("/v1/setup/models/storage/remove", { method: "POST", body: JSON.stringify({ key, names }) }),
    modelPicker: (role) => call(`/v1/setup/models/picker?role=${encodeURIComponent(role)}`),
    gpuMode: () => call("/v1/setup/gpu-mode"),
    setGpuMode: (mode) => call("/v1/setup/gpu-mode", { method: "POST", body: JSON.stringify({ mode }) }),
    selectModel: (tag, role, numCtx = 0) =>
      call("/v1/setup/models/select", { method: "POST", body: JSON.stringify({ tag, role, num_ctx: numCtx }) }),
    contextStatus: () => call("/v1/setup/context"),
    measureContext: (model) =>
      call("/v1/setup/context/measure", { method: "POST", body: JSON.stringify({ model: model ?? "" }) }),
    squeezeContext: (model) =>
      call("/v1/setup/context/squeeze", { method: "POST", body: JSON.stringify({ model: model ?? "" }) }),
    applyContext: (model, alsoGlobal, numCtx) =>
      call("/v1/setup/context/apply", { method: "POST", body: JSON.stringify({ model, also_global: alsoGlobal, num_ctx: numCtx ?? 0 }) }),
    pullTag: (tag, applyCtx, role = "chat", eyes) =>
      call("/v1/setup/models/pull-tag", { method: "POST", body: JSON.stringify({ tag, apply_ctx: applyCtx ?? 0, role, ...(eyes === undefined ? {} : { eyes }) }) }),
    applyTag: (tag, numCtx = 32768, eyes) =>
      call("/v1/setup/models/apply-tag", { method: "POST", body: JSON.stringify({ tag, num_ctx: numCtx, ...(eyes === undefined ? {} : { eyes }) }) }),
    hfSearch: (query, usableGb, sort = "downloads") =>
      call(`/v1/setup/hf/search?q=${encodeURIComponent(query)}&usable_gb=${usableGb}&sort=${sort}`),
    hfFiles: (repo, usableGb, ctx = 32768) =>
      call(`/v1/setup/hf/files?repo=${encodeURIComponent(repo)}&usable_gb=${usableGb}&ctx=${ctx}`),
    importScan: (project) => call(`/v1/setup/import/scan?project=${encodeURIComponent(project)}`),
    importPreview: (project, ids, paste, redactContacts) =>
      call("/v1/setup/import/preview", {
        method: "POST",
        body: JSON.stringify({ project, ids, paste, redact_contacts: redactContacts }),
      }),
    importCommit: (project, items, paste, redactContacts) =>
      call("/v1/setup/import/commit", {
        method: "POST",
        body: JSON.stringify({ project, items, paste, redact_contacts: redactContacts }),
      }),
    importList: () => call("/v1/setup/import/list"),
    connectScan: () => call("/v1/setup/connect/scan"),
    connectionTargets: () => call("/v1/setup/connect/targets"),
    connectionReceipts: () => call("/v1/setup/connect/receipts"),
    connectionPreview: profile => call("/v1/setup/connect/preview", {
      method: "POST", body: JSON.stringify({ profile_id: profile }),
    }),
    connectionApply: (id, match) => call(`/v1/setup/connect/plans/${encodeURIComponent(id)}/connect`, {
      method: "POST", body: JSON.stringify({ match_model: match }),
    }),
    connectionCheck: id => call(`/v1/setup/connect/receipts/${encodeURIComponent(id)}/verify`, { method: "POST" }),
    connectionUndo: id => call(`/v1/setup/connect/receipts/${encodeURIComponent(id)}`, { method: "DELETE" }),
    connectApply: (client) =>
      call("/v1/setup/connect/apply", { method: "POST", body: JSON.stringify({ client }) }),
    connectRemove: (client) =>
      call("/v1/setup/connect/remove", { method: "POST", body: JSON.stringify({ client }) }),
    connectRestartDesktop: () => call("/v1/setup/connect/restart-desktop", { method: "POST", body: "{}" }),
    connectVerify: () => call("/v1/setup/connect/verify", { method: "POST", body: "{}" }),
    hermesPreview: () => call("/v1/setup/connect/hermes/preview", { method: "POST", body: "{}" }),
    hermesConnect: (planId, matchModel) =>
      call(`/v1/setup/connect/hermes/plans/${encodeURIComponent(planId)}/connect`, { method: "POST", body: JSON.stringify({ match_model: matchModel }) }),
    connectDelegationHook: (client, enabled) =>
      call("/v1/setup/connect/delegation-hook", { method: "PUT", body: JSON.stringify({ client, enabled }) }),
    connectHook: (enabled) =>
      call("/v1/setup/connect/hook", { method: "POST", body: JSON.stringify({ enabled }) }),
    guideSkillStatus: () => call("/v1/setup/guide-skill"),
    guideSkill: (action, client) =>
      call("/v1/setup/guide-skill", { method: "POST", body: JSON.stringify({ action, client }) }),
    openGuideSkillFolder: () =>
      call("/v1/desktop/open-folder", { method: "POST", body: JSON.stringify({ which: "guide_skill" }) }),
    importRemove: (importId) =>
      call("/v1/setup/import/remove", { method: "POST", body: JSON.stringify({ import_id: importId }) }),
    aboutMe: () => call("/v1/about-me"),
    aboutMeSave: (content) => call("/v1/about-me", { method: "PUT", body: JSON.stringify({ content }) }),
    aboutMeCardPreview: (answers, lang) =>
      call("/v1/about-me/card/preview", { method: "POST", body: JSON.stringify({ answers, lang }) }),
    aboutMeCardSave: (answers, lang) =>
      call("/v1/about-me/card", { method: "POST", body: JSON.stringify({ answers, lang }) }),
    aboutMeImportLines: (importId) => call(`/v1/about-me/import-lines?import_id=${importId}`),
    aboutMeAppendImport: (importId, lines) =>
      call("/v1/about-me/import-lines", { method: "POST", body: JSON.stringify({ import_id: importId, lines }) }),
    aboutMeOpen: () => call("/v1/about-me/open", { method: "POST", body: "{}" }),
  };
}

/** `131072` → `128K`. 화면 어디서나 같은 표기. */
export function ctxLabel(ctx: number): string {
  return `${Math.round(ctx / 1024)}K`;
}

export interface ModelPlaceView {
  place: "this_pc" | "home_pc";
  /** 집 PC 를 아는가 — 모르면 자리 고르기가 없다. */
  home_known: boolean;
  /** 짝지은 집 PC 인가(옛 위성 설치본이면 false). */
  paired?: boolean;
  home_gpu?: string;
  home_host: string;
  /** 이 기기가 집 PC 에서 쓸 모델(고른 적 없으면 집 PC 가 쓰는 것). */
  home_model: string;
  home_model_chosen_here: boolean;
  /** 지금 대화에 쓰는 모델 — 자리를 따른다. */
  chat_model: string;
  num_ctx: number;
  satellite?: boolean;
  home?: {
    reachable: boolean;
    models: HomeModel[];
    error?: string;
    /** 어느 길로 닿았나 — 집 와이파이(lan) · 테일스케일(tailnet). */
    via?: "lan" | "tailnet" | "";
    /** 밖에서 안 닿을 때 까닭(테일넷 길을 아는 기기만). */
    why?: OutsideWhy;
  };
}

export interface HomeModel {
  tag: string;
  gb: number;
  family: string;
  params: string;
  quant: string;
  /** 집 PC 가 지금 쓰는 대화 모델(11-04 · 목록에서 「집 PC 기본」). */
  home_default?: boolean;
}

export interface ModelPlaceResult extends Partial<ModelPlaceView> {
  ok: boolean;
  /** 일하는 중이라 그 일이 끝난 뒤 바뀐다. */
  pending?: boolean;
  error?: string;
}

export interface PairRequestView {
  request_id: string;
  child_name: string;
  code: string;
  expires_at: number;
}

export interface PairedDevice {
  device_id: string;
  name: string;
  paired_at: number;
  last_used: number;
}

export interface FoundHome {
  address: string;
  name: string;
  gpu: string;
  version: string;
  remembered: boolean;
  via?: "lan" | "tailnet";
}

export type OutsideStage = "idle" | "install" | "login" | "same_account" | "door" | "reach" | "done";
export type OutsideReason =
  | "" | "pc_unknown" | "not_installed_mac" | "not_installed_pc" | "sign_in_mac" | "sign_in_pc"
  | "turn_on_mac" | "turn_on_pc" | "different_account" | "serve_failed";
export type OutsideWhy = "" | "tailscale_off" | "sign_in_again" | "pc_asleep" | "pc_not_answering";
export type OutsideStepName = "start" | "later" | "install" | "login" | "switch_account" | "turn_on" | "recheck";

export interface OutsideSide {
  installed: boolean;
  signed_in: boolean;
  state: string;
  tailnet_id: string;
  dns_name: string;
}

/** 백엔드가 정한 단계 — 화면은 이것만 그린다(누른다고 앞서 가지 않는다). mac · pc 는 체크 목록의 두 칸. */
export interface OutsideStatus {
  role: "mac" | "pc";
  stage: OutsideStage;
  reason: OutsideReason;
  mac: OutsideSide | null;
  pc: OutsideSide | null;
  other_name?: string;
  offer?: boolean;
  later?: boolean;
  started?: boolean;
  pc_answered?: boolean;
}
