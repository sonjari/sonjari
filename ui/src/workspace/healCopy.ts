// 점검 띠의 「고치기」 앞 · 도중 · 뒤에 사람이 읽는 말 (2026-12-10 RTX 3050 노트북 실사용).
//
// 그날 본 것: ① 「Ollama 고치기」 한 번이 아무 안내 없이 1.5GB 넘게 받기 시작했다(0.35.0 → 0.40.21).
// ② 몇 분 동안 「고치는 중입니다 — 끝나면 다시 점검합니다」만 떠 있었다. ③ 고쳐졌는데 「점검 통과 · 아직 그대로입니다」로 끝났다.
// 말을 화면 밖 순수 함수로 모아 시험이 직접 부른다. 숫자는 백엔드가 준 것만 쓴다 — 모르면 「모른다」고 말한다.
import { t } from "../i18n";
import type { SelfHealPlan, SelfHealProgress, SelfHealResult } from "../types";

/** 바이트를 사람 말로 — 1GB 이상은 소수 한 자리 GB, 그 아래는 MB. 0 이하는 빈칸(모름). */
export function sizeLabel(bytes: number | undefined): string {
  const value = Number(bytes || 0);
  if (!(value > 0)) return "";
  const gib = value / 1024 ** 3;
  if (gib >= 1) return `${gib.toFixed(1)}GB`;
  return `${Math.max(1, Math.round(value / 1024 ** 2))}MB`;
}

/** `v0.40.21` 과 `0.40.21` 은 같은 판이다. */
function bare(version: string | undefined): string {
  return String(version || "").trim().replace(/^v(?=\d)/i, "");
}

/** 누르기 전 확인 — 할 일 · 크기 · 판 바뀜, 그리고 확인 단추 글. */
export function planText(plan: SelfHealPlan | null): { lines: string[]; confirm: string } {
  if (!plan || plan.downloads === false) {
    return {
      lines: [t("이 PC에 이미 있는 Ollama를 옮겨 다시 켭니다 — 새로 받지 않습니다.")],
      confirm: t("고치기"),
    };
  }
  const size = sizeLabel(plan.download_bytes);
  const lines = [
    size
      ? t("Ollama를 처음부터 다시 받아 깝니다 — 받을 크기 약 {0}.", size)
      : t("Ollama를 처음부터 다시 받아 깝니다 — 받을 크기는 받기 시작해야 알 수 있습니다."),
    t("인터넷 속도에 따라 몇 분 걸릴 수 있고, 그동안 손자리는 답하지 못합니다."),
  ];
  const from = bare(plan.current_version);
  const to = bare(plan.next_version);
  if (from && to && from !== to) lines.push(t("Ollama 판이 바뀝니다: {0} → {1}", from, to));
  return { lines, confirm: t("받고 고치기") };
}

/** 고치는 동안의 한 줄. `seenBusy` — 이번 고치기에서 설치기가 일하는 단계를 한 번이라도 봤나(그 전의 「끝남」은 지난 설치의 것). */
export function progressText(progress: SelfHealProgress | null, seenBusy: boolean): { line: string; percent: number | null } {
  const phase = String(progress?.phase || "");
  if (!seenBusy || !phase) return { line: t("고칠 준비를 하는 중입니다 — 지금 Ollama를 끄고 있습니다"), percent: null };
  if (phase === "resolving") return { line: t("받을 Ollama 판을 확인하는 중입니다"), percent: null };
  if (phase === "downloading") {
    const received = Number(progress?.received || 0);
    const total = Number(progress?.total || 0);
    if (total > 0) {
      const percent = Math.min(100, Math.floor((received / total) * 100));
      return { line: t("Ollama 받는 중 — {0} / {1} ({2}%)", sizeLabel(received) || "0MB", sizeLabel(total), percent), percent };
    }
    return { line: t("Ollama 받는 중 — {0} 받음", sizeLabel(received) || "0MB"), percent: null };
  }
  if (phase === "verifying") return { line: t("받은 파일이 공식 파일과 같은지 확인하는 중입니다"), percent: null };
  if (phase === "extracting") return { line: t("압축을 푸는 중입니다"), percent: null };
  if (phase === "starting") return { line: t("Ollama를 다시 켜는 중입니다"), percent: null };
  return { line: t("다시 점검하는 중입니다 — 모델이 실제로 답을 만드는지 봅니다"), percent: null };
}

export const BUSY_PHASES = new Set(["resolving", "downloading", "verifying", "extracting", "starting"]);

/**
 * 고치기가 끝난 뒤의 띠. `stillDown` — 고친 뒤 **다시 받은 점검**에 고장이 남았나.
 * kind: fixed(고쳐서 확인함) · clear(고칠 것이 없었거나 지금은 괜찮음) · failed(아직 고장).
 */
export function outcomeText(
  action: string, result: SelfHealResult, stillDown: boolean,
): { kind: "fixed" | "clear" | "failed"; head: string; body: string } {
  if (stillDown) {
    const installError = result.detail?.install_error;
    return {
      kind: "failed",
      head: t("Sonjari 점검에서 문제가 보입니다"),
      body: result.why || result.error || (installError ? t("고치기가 도중에 멈췄습니다 — {0}", installError) : t("아직 그대로입니다")),
    };
  }
  if (result.ran && result.fixed) {
    if (action === "repair_ollama") {
      const from = bare(result.detail?.version_before);
      const to = bare(result.detail?.version_after);
      const body = result.detail?.downloaded
        ? from && to && from !== to
          ? t("Ollama를 다시 깔았고({0} → {1}), 모델이 실제로 답을 만드는 것까지 확인했습니다.", from, to)
          : to
            ? t("Ollama를 다시 깔았고({0}), 모델이 실제로 답을 만드는 것까지 확인했습니다.", to)
            : t("Ollama를 다시 깔았고, 모델이 실제로 답을 만드는 것까지 확인했습니다.")
        : t("Ollama를 다시 켰고, 모델이 실제로 답을 만드는 것까지 확인했습니다.");
      return { kind: "fixed", head: t("고쳤습니다"), body };
    }
    return { kind: "fixed", head: t("고쳤습니다"), body: t("고쳤습니다. 다시 점검해 보니 괜찮습니다.") };
  }
  if (!result.ran) {
    return { kind: "clear", head: t("점검 통과"), body: result.why || t("다시 점검해 보니 고칠 것이 없습니다.") };
  }
  // 고치기는 돌았지만 그 안의 확인은 안 됐고, 뒤의 점검에는 고장이 없다 — 「고쳤다」고 단정하지 않는다.
  return { kind: "clear", head: t("점검 통과"), body: t("다시 점검해 보니 지금은 문제가 보이지 않습니다.") };
}
