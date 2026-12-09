// 답 속 코드 칸 중 「실행 단추를 붙일 셸 칸」을 가린다 (2026-12-07). 서버(run_api.py)가 한 번 더 가린다 — 여기는 단추를 붙일지만 정한다.
import { t } from "../i18n";

const SHELL_LANGS = new Set(["powershell", "pwsh", "ps1", "bash", "sh", "cmd"]);

/** 코드 칸의 언어 표시(```powershell) → 셸 이름. 셸이 아니면 빈 글자. */
export function shellOfFence(lang: string, text = ""): string {
  const name = String(lang || "").trim().toLowerCase();
  if (!name && /^(?:python3?|py)[ \t]+-m[ \t]+http\.server(?:[ \t]+[0-9]{1,5})?$/.test(text.trim())) return "auto";
  return SHELL_LANGS.has(name) ? name : "";
}

/** 셸 칸 머리글자 (복사 줄 왼쪽). */
export function shellLabel(shell: string): string {
  if (shell === "auto") return t("미리보기");
  if (shell === "powershell" || shell === "pwsh" || shell === "ps1") return "PowerShell";
  if (shell === "cmd") return "cmd";
  return shell === "bash" ? "bash" : "sh";
}

/** 답 글에서 `ms-settings:<화면>` 주소를 모은다(링크든 코드 칸이든 글이든). 중복 없이 나온 순서대로, 소문자. */
export function settingsUrisIn(markdown: string): string[] {
  const found: string[] = [];
  for (const match of markdown.matchAll(/ms-settings:([a-z0-9-]+)/gi)) {
    const uri = `ms-settings:${match[1].toLowerCase()}`;
    if (!found.includes(uri)) found.push(uri);
  }
  return found.slice(0, 4);
}

/** 설정 화면 사람 이름. 목록에 없는 것은 주소 뒷부분 그대로. */
export function settingsLabel(uri: string): string {
  switch (uri) {
    case "ms-settings:powersleep": return t("전원 및 절전");
    case "ms-settings:display": return t("디스플레이");
    case "ms-settings:sound": return t("소리");
    case "ms-settings:storagesense": return t("저장소");
    case "ms-settings:about": return t("시스템 정보");
    case "ms-settings:network-status": return t("네트워크");
    case "ms-settings:bluetooth": return t("블루투스");
    case "ms-settings:appsfeatures": return t("설치된 앱");
    case "ms-settings:windowsupdate": return t("Windows 업데이트");
    case "ms-settings:defaultapps": return t("기본 앱");
    case "ms-settings:startupapps": return t("시작 프로그램");
    case "ms-settings:notifications": return t("알림");
    default: return uri.replace("ms-settings:", "");
  }
}
