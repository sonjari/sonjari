import { t } from "../i18n";
import type { SettingRow } from "../types";

export const sections = [
  { id: "general", label: t("일반") }, { id: "model", label: t("모델") },
  { id: "connect", label: t("연결") }, { id: "packs", label: t("팩") },
  { id: "personal", label: t("나와 기억") }, { id: "permissions", label: t("권한·안전") },
  { id: "voice", label: t("음성") }, { id: "app", label: t("앱") },
] as const;

export type Page = typeof sections[number]["id"];
export type Destination = {
  page: Page;
  tab?: "ai" | "tools";
  detail?: string;
  anchor?: string;
};

export const inboundTools = [
  { id: "mcp", label: t("MCP 서버 꽂기") }, { id: "extensions", label: t("확장") },
  { id: "search", label: t("바깥 검색") }, { id: "discord", label: t("디스코드로 일 시키기") },
  { id: "github", label: t("깃허브") },
];

export const products = [
  { id: "claude_code", label: "Claude Code", mono: "CC", description: t("명령줄에서 손자리에 일을 맡깁니다.") },
  { id: "claude_desktop", label: "Claude Desktop", mono: "CD", description: t("데스크톱 대화에서 손자리를 부릅니다.") },
  { id: "codex", label: "Codex", mono: "Cx", description: t("코드 작업에서 손자리 도구를 씁니다.") },
  { id: "cursor", label: "Cursor", mono: "Cu", description: t("편집기 안에서 손자리에 일을 맡깁니다.") },
  { id: "hermes", label: "Hermes", mono: "H", description: t("프로필별로 손자리와 모델을 연결합니다.") },
  { id: "antigravity", label: "Antigravity", mono: "Ag", description: t("에이전트에 손자리 도구를 연결합니다.") },
  { id: "gemini", label: "Gemini CLI", mono: "G", description: t("터미널에서 손자리 도구를 씁니다.") },
  { id: "vscode", label: "VS Code", mono: "VS", description: t("프로젝트의 MCP 설정을 확인합니다.") },
];

const aliases: Record<string, Destination> = {
  memory: { page: "personal", anchor: "memory" },
  about_me: { page: "personal", anchor: "about_me" },
  import: { page: "personal", anchor: "import" },
  mover: { page: "personal", anchor: "mover" },
  data: { page: "app", anchor: "data" },
  labs: { page: "app", anchor: "labs" },
  skills: { page: "app", anchor: "skills" },
  takeover: { page: "permissions", anchor: "takeover" },
  connect: { page: "connect", tab: "ai" },
  scribe: { page: "connect", tab: "ai", detail: "claude_code", anchor: "scribe" },
  ...Object.fromEntries(inboundTools.map(({ id }) => [id, { page: "connect", tab: "tools", detail: id }])),
};

export function resolveSection(id: string): Destination {
  return aliases[id] ?? { page: sections.find(section => section.id === id)?.id ?? "general" };
}

export function settingsIndex(rows: SettingRow[]) {
  const entries = [
    ...sections.map(({ id, label }) => ({ label, route: resolveSection(id) })),
    ...inboundTools.map(({ id, label }) => ({ label, route: resolveSection(id) })),
    ...products.map(({ id, label }) => ({ label, route: { page: "connect", tab: "ai", detail: id } as Destination })),
    ...[
      ["about_me", t("나에 대한 지침")], ["memory", t("메모리")], ["import", t("지침 가져오기")],
      ["mover", t("AI 이사")], ["data", t("데이터와 백업")], ["skills", t("주로 무엇에 쓰시나요")],
      ["labs", t("실험실")], ["takeover", t("이어받기")], ["scribe", t("서기")],
      ["about_me", t("3분 카드")], ["about_me", t("나에 대한 지침 원문")],
      ["discord", t("디스코드 기본 모델")], ["discord", t("모델 별명 표")], ["search", t("내 열쇠로")],
      ["github", t("깃허브 연결")], ["packs", t("내 스킬팩")], ["packs", t("팩 켜기는 클로드에게 맡기기")],
      ["model", t("그래픽카드 쓰는 법")], ["model", t("허깅페이스에서 고르기")],
    ].map(([id, label]) => ({ label, route: resolveSection(id) })),
    ...([
      ["general", "language", t("화면 언어")], ["general", "notification", t("윈도우 알림 받기")],
      ["general", "startup", t("Windows 시작 시 켜기")], ["permissions", "folders", t("승인해 준 폴더")],
      ["app", "diagnostics", t("진단·다시 시작")], ["app", "diagnostics", t("진단 내보내기")], ["app", "setup", t("첫 실행 다시 하기")], ["app", "info", t("정보")],
      ["model", "image-models", t("그림 모델")], ["model", "strata", "Strata"],
    ] as const).map(([page, anchor, label]) => ({ label, route: { page, anchor } })),
    { label: t("위임 훅"), route: { page: "connect", tab: "ai", detail: "claude_code", anchor: "delegation" } as Destination },
    ...rows.map(row => {
      const route = row.group === "connect" ? { ...resolveSection("connect"), detail: "claude_code" } : resolveSection(row.group);
      const anchor = row.key === "skills_domains" ? "skills" : row.key === "scribe_folders" ? "scribe" : "setting-" + row.key;
      return { label: row.label, route: { ...route, anchor } };
    }),
  ];
  return entries;
}
