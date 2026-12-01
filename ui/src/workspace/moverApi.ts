import { invoke } from "@tauri-apps/api/core";
import { isTauri } from "../backend";
import { lang, t } from "../i18n";

export const providers = { chatgpt: "ChatGPT", claude: "Claude", gemini: "Gemini" } as const;
export type Provider = keyof typeof providers;
export interface Turn {
  kind: "human_turn";
  id: string;
  provider: Provider | null;
  revision: number;
  signal: "human_ack" | "new_archive";
  instruction: string;
  requested?: boolean;
  status: string;
  step: string;
  link?: string | null;
  coverage: { field: string; status: string; reason: string }[];
  review?: { id: string; destination: string; selected_ids: string[] };
  output?: string;
}
export interface Item { id: string; title: string; date: string | null; count: number; preview?: string }
export interface Notes { instructions: string; memory: string }
export interface MoveIndex { items: Item[]; notes?: Partial<Notes> }
type Click = { action: "index"; item_id?: string } | { action: "choose" | "acknowledge" | "reveal" }
  | { action: "destination"; selected_ids: string[]; instructions: string; memory: string }
  | { action: "publish"; review_id: string };

export function nativeClick<T>(card: Turn, click: Click): Promise<T | null> {
  if (!isTauri()) throw new Error("human_ui_required");
  return invoke<T | null>("mover_click", { id: card.id, revision: card.revision, click, english: lang() === "en" });
}

export function moverError(error: unknown) {
  const code = String(error);
  if (code.includes("path_not_granted")) return t("설정에서 읽기 또는 쓰기가 허용된 폴더를 선택하세요.");
  if (code.includes("human_ui_required")) return t("파일 검토는 데스크톱 앱의 작업 창에서 열어 주세요.");
  if (code.includes("unsafe_archive") || code.includes("unsupported_format") || code.includes("zip_required"))
    return t("이 ZIP을 읽을 수 없습니다. 공급자와 파일 형식, 크기를 확인하세요.");
  if (code.includes("stale") || code.includes("changed")) return t("카드나 파일이 바뀌었습니다. 현재 내용을 다시 확인하세요.");
  return t("작업을 마치지 못했습니다. 다시 시도하세요.");
}
