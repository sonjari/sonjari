// 답 속 「▶ 실행」 · 「설정 열기」의 서버 문 (2026-12-07 · run_api.py). 사람 화면 전용 — 토큰은 앱 부트스트랩에서 온다.
import { t } from "../i18n";
import { loadBootstrap } from "../backend";

export type RunCategory = "read" | "change" | "high";

export interface Prepared {
  ticket: string;
  expires_in_sec: number;
  command: string;
  shell: string;
  risk: string;
  category: RunCategory;
  high: boolean;
}

export interface RunResult {
  ok: boolean;
  exit_code: number | null;
  timed_out: boolean;
  output: string;
  took_ms: number | null;
  preview_url?: string;
}

export interface RunApi {
  prepare(command: string, shell: string, jobId?: string): Promise<Prepared>;
  execute(ticket: string, command: string, confirmedHigh: boolean): Promise<RunResult>;
  settingsPages(): Promise<string[]>;
  openSettings(name: string): Promise<void>;
}

/** 서버가 준 까닭 코드를 사람 말로. 모르는 코드는 코드째 보인다(숨기지 않는다). */
export function explainRunError(detail: string): string {
  const code = String(detail || "").split(":")[0].trim();
  switch (code) {
    case "ticket_expired":
    case "ticket_unknown":
      return t("확인 시간(60초)이 지났습니다. ▶ 실행을 다시 눌러 주세요.");
    case "ticket_used":
      return t("이미 한 번 실행한 확인입니다. 다시 하려면 ▶ 실행을 다시 눌러 주세요.");
    case "command_changed":
      return t("명령이 바뀌어 실행하지 않았습니다. ▶ 실행을 다시 눌러 주세요.");
    case "high_risk_confirmation_required":
      return t("무엇이 바뀌는지 확인했다는 체크가 필요합니다.");
    case "shell_not_supported_here":
      return t("이 PC 에서는 이 종류의 셸을 실행하지 않습니다. 복사해서 직접 실행해 주세요.");
    case "security_setting_change_blocked":
    case "system_folder_blocked":
    case "own_install_blocked":
      return t("보안 설정이나 시스템 폴더, 손자리 자신을 건드리는 명령이라 여기서 실행하지 않습니다. 직접 하셔야 합니다.");
    case "command_has_hidden_characters":
      return t("보이지 않는 글자가 섞여 있어 실행하지 않습니다.");
    case "command_too_long":
      return t("명령이 너무 깁니다. 복사해서 직접 실행해 주세요.");
    case "too_many_running":
      return t("다른 명령이 실행 중입니다. 끝난 뒤에 다시 눌러 주세요.");
    case "loopback_only":
    case "invalid_control_token":
      return t("Sonjari 앱 안에서만 실행할 수 있습니다.");
    default:
      return t("실행하지 못했습니다 ({0})", code || "?");
  }
}

async function call<T>(path: string, init: RequestInit): Promise<T> {
  const bootstrap = await loadBootstrap(0);
  if (!bootstrap.controlToken) throw new Error("invalid_control_token");
  const response = await fetch(`${bootstrap.baseUrl}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", "X-JARVIS-TOKEN": bootstrap.controlToken },
  });
  if (!response.ok) {
    let detail = String(response.status);
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // 본문이 없으면 상태 코드만.
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

/** 실제 서버를 부르는 판. 시험은 같은 꼴의 가짜를 `runApi` 로 넘긴다. */
export const httpRunApi: RunApi = {
  prepare: (command, shell, jobId) => call<Prepared>("/v1/run/prepare", { method: "POST", body: JSON.stringify({ command, shell, job_id: jobId }) }),
  execute: (ticket, command, confirmedHigh) =>
    call<RunResult>("/v1/run/execute", { method: "POST", body: JSON.stringify({ ticket, command, confirmed_high: confirmedHigh }) }),
  settingsPages: async () => (await call<{ pages: string[] }>("/v1/settings-pages", { method: "GET" })).pages,
  openSettings: async (name) => {
    await call("/v1/settings-page", { method: "POST", body: JSON.stringify({ name }) });
  },
};
