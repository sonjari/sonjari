import { useState, type ReactNode } from "react";
import { t } from "../i18n";
import type { JarvisClient } from "../backend";
import { ConnectPanel, desktopAwaitingRestart } from "../setup/ConnectPanel";
import type { ConnectScan, ConnectionTarget, SetupApi } from "../setup/setupApi";
import { ClaudeFreshCard } from "./ClaudeFreshCard";
import { ConnectionRows } from "./ConnectionsCard";
import { DelegationHookSection } from "./DelegationHookSection";
import { SavingsCard } from "./SavingsCard";
import { McpSection } from "./McpSection";
import { ExtensionsSection } from "./ExtensionsSection";
import { ExternalSearchSection } from "./ExternalSearch";
import { DiscordSection } from "./DiscordSection";
import { GithubSection } from "./GithubSection";
import { inboundTools, products, type Destination } from "./settingsNavigation";

type Props = {
  client: JarvisClient | null;
  api: SetupApi | null;
  route: Destination;
  navigate: (route: Destination) => void;
  claudeSettings: ReactNode;
};

const needsAttention = new Set([
  "harness_unconfirmed", "profile_unconfirmed", "server_name_conflict", "config_readonly",
  "config_unreadable", "config_not_json", "config_not_toml", "msix_new_file_hidden",
]);

export function connectionStatus(id: string, scan: ConnectScan | null, targets: ConnectionTarget[], stale: boolean) {
  if (id === "claude_desktop" && (stale || desktopAwaitingRestart(scan))) {
    return { tone: "signal", label: t("다시 켜기 필요") };
  }
  if (id.startsWith("claude_")) {
    const row = scan?.clients.find(item => item.id === id);
    if (row?.registered) return { tone: "ok", label: t("연결됨") };
    if (row?.reason === "cli_missing" || row?.reason === "msix_new_file_hidden") return { tone: "signal", label: t("확인 필요") };
    return { tone: "neutral", label: row ? t("아직 안 함") : t("확인 전") };
  }
  const profiles = targets.filter(row => row.client === id);
  if (profiles.some(row => row.registered)) return { tone: "ok", label: t("연결됨") };
  if (profiles.some(row => needsAttention.has(row.reason))) return { tone: "signal", label: t("확인 필요") };
  return { tone: "neutral", label: profiles.some(row => !row.reason || row.reason === "not_installed") ? t("아직 안 함") : t("확인 전") };
}

export function SettingsConnections({ client, api, route, navigate, claudeSettings }: Props) {
  const [scan, setScan] = useState<ConnectScan | null>(null);
  const [targets, setTargets] = useState<ConnectionTarget[]>([]);
  const [stale, setStale] = useState(false);
  const [more, setMore] = useState(false);
  const tab = route.tab ?? "ai";
  const detail = route.detail;
  const go = (tab: "ai" | "tools", detail?: string) => navigate({ page: "connect", tab, detail });
  const cards = products.map(product => ({ ...product, status: connectionStatus(product.id, scan, targets, stale) }));
  const connected = cards.filter(card => card.status.tone === "ok");
  const remaining = cards.filter(card => card.status.tone !== "ok");
  const aiDetail = detail ?? "";
  const cardButton = (card: typeof cards[number]) => <button type="button" key={card.id} className="settings-product"
    onClick={() => go("ai", card.id)} aria-label={card.label}>
    <span className="settings-monogram" aria-hidden="true">{card.mono}</span>
    <span><strong>{card.label}</strong>
      <span className="settings-pill" data-tone={card.status.tone}>{card.status.label}</span>
      <small>{card.description}</small>
    </span>
  </button>;
  const tools = { mcp: McpSection, extensions: ExtensionsSection, search: ExternalSearchSection, discord: DiscordSection, github: GithubSection };
  const Tool = detail && Object.prototype.hasOwnProperty.call(tools, detail) ? tools[detail as keyof typeof tools] : null;
  const ledger = t("연결 기록");
  const detailTitle = [...products, ...inboundTools].find(item => item.id === detail)?.label ?? ledger;
  return <>
    {detail ? <>
      <button type="button" className="settings-back" onClick={() => go(tab)}>{t("‹ 연결")}</button>
      <h3 className="settings-detail-title">{detailTitle}</h3>
    </> : <div className="settings-tabs" role="tablist" aria-label={t("연결 방향")} onKeyDown={event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === "Home" ? "ai" : event.key === "End" ? "tools" : tab === "ai" ? "tools" : "ai";
      go(next);
      event.currentTarget.querySelector<HTMLButtonElement>("#settings-tab-" + next)?.focus();
    }}>
      <button id="settings-tab-ai" type="button" role="tab" tabIndex={tab === "ai" ? 0 : -1} aria-controls="settings-connection-panel" aria-selected={tab === "ai"} onClick={() => go("ai")}>{t("손자리를 다른 AI 에")}</button>
      <button id="settings-tab-tools" type="button" role="tab" tabIndex={tab === "tools" ? 0 : -1} aria-controls="settings-connection-panel" aria-selected={tab === "tools"} onClick={() => go("tools")}>{t("다른 도구를 손자리에")}</button>
    </div>}
    <div id="settings-connection-panel" role={detail ? undefined : "tabpanel"} aria-labelledby={detail ? undefined : "settings-tab-" + tab}>
      {tab === "ai" && <>
        {!detail && <>
          {connected.length > 0 && <section><h3>{t("연결됨")}</h3><div className="settings-grid">{connected.map(cardButton)}</div></section>}
          {remaining.length > 0 && <section><h3>{t("더 연결하기")}</h3>
            <div className="settings-grid">{(more ? remaining : remaining.slice(0, 4)).map(cardButton)}</div>
            {remaining.length > 4 && <button type="button" className="settings-more" aria-expanded={more}
              onClick={() => setMore(!more)}>{more ? t("접기") : t("더 보기")}</button>}
          </section>}
          <button type="button" className="settings-back" onClick={() => go("ai", "receipts")}>{ledger}</button>
        </>}
        {client && <ClaudeFreshCard client={client} setupApi={api} onStale={setStale} visible={detail === "claude_desktop"} />}
        <ConnectPanel api={api} target={aiDetail} onScan={setScan} />
        <ul className="imp-list" hidden={!detail || detail.startsWith("claude_")}>
          <ConnectionRows api={api} target={aiDetail} onTargets={setTargets} />
        </ul>
        {detail && !detail.startsWith("claude_") && (!api || (detail !== "receipts" && !targets.some(row => row.client === detail))) &&
          <p className="settings-note">{t("이 앱의 연결 정보를 확인할 수 없습니다.")}</p>}
        {detail === "claude_code" && <>
          {client && <SavingsCard client={client} />}
          <div id="delegation"><DelegationHookSection api={api} /></div>
          {claudeSettings}
        </>}
      </>}
      {tab === "tools" && (!detail ? <div className="settings-tool-list">
        {inboundTools.map(tool => <button type="button" key={tool.id} onClick={() => go("tools", tool.id)}>
          {tool.label}<span aria-hidden="true">›</span></button>)}
      </div> : client && Tool && <Tool client={client} />)}
    </div>
  </>;
}
