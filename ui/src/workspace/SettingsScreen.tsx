import { lang, setLang, t, type Lang } from "../i18n";
import { invoke } from "@tauri-apps/api/core";
import { Brain, Cpu, Link2, Loader2, MessagesSquare, Mic, RotateCcw, Search, Settings2, ShieldCheck, Monitor, Undo2, X, Package } from "lucide-react";
import { MoverStart } from "./Mover";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { isTauri, loadBootstrap, type JarvisClient } from "../backend";
import { readNotifyEnabled, writeNotifyEnabled } from "../notify";
import { ImportPanel } from "../setup/ImportPanel";
import { ImportPreview } from "../setup/ImportPreview";
import { SkillDomainPicker } from "../setup/SkillDomainPicker";
import { createSetupApi, type SetupApi } from "../setup/setupApi";
import { ModelSection } from "./ModelSection";
import { REASONING_OPTIONS } from "./ReasoningPicker";
import { useInstructionImport } from "../setup/useInstructionImport";
import "../setup/setup.css";
import type { BackupSummary, SettingRow, SettingValue, SettingsView } from "../types";
import { LearnedPanel } from "./LearnedPanel";
import { PacksSection } from "./PacksSection";
import { AboutMeSection } from "./AboutMeSection";
import { ScribeSection } from "./ScribeSection";
import { TakeoverHowTo } from "./TakeoverHowTo";
import { StrataCard } from "./StrataCard";

import { SettingsConnections } from "./SettingsConnections";
import { GenImageModelsCard } from "./GenImageModelsCard";
import { resolveSection, sections, settingsIndex, type Destination } from "./settingsNavigation";
type FieldStatus = { state: "saving" | "saved" | "error"; message: string };

const icons = { general: Settings2, model: Cpu, connect: Link2, packs: Package, personal: Brain, permissions: ShieldCheck, voice: Mic, app: Monitor };

export function describeSource(row: SettingRow): string {
  if (row.restart_required) return t("저장됨 · 다시 시작하면 적용");
  if (row.source === "user") return row.live ? t("직접 바꿈 · 바로 적용됨") : t("직접 바꿈");
  return row.live ? t("기본값") : t("기본값 · 바꾸면 다시 시작해야 적용");
}

export function SettingsScreen({ client, open, onClose, initialSection = "general" }: {
  client: JarvisClient | null;
  open: boolean;
  onClose: () => void;
  initialSection?: string;
}) {
  const [route, setRoute] = useState(() => resolveSection(initialSection));
  const section = route.page;
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLElement>(null);
  const [view, setView] = useState<SettingsView | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState<Record<string, FieldStatus>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const draftRef = useRef<Record<string, string>>({});
  const viewRef = useRef(view);
  viewRef.current = view;
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const inFlight = useRef(new Map<string, Promise<boolean>>());
  const closing = useRef(false);
  const [isClosing, setIsClosing] = useState(false);
  const [setupApi, setSetupApi] = useState<SetupApi | null>(null);

  useEffect(() => {
    if (open) {
      setRoute(resolveSection(initialSection));
      setQuery("");
      setError("");
      setStatus({});
      draftRef.current = {};
      setDrafts({});
    }
  }, [open, initialSection]);

  useEffect(() => {
    if (!open || !client) return;
    let alive = true;
    client.getSettings()
      .then((next) => alive && setView(next))
      .catch((reason) => alive && setError(settingErrorText(reason instanceof Error ? reason.message : String(reason))));
    setSetupApi(null);
    loadBootstrap().then((bootstrap) => alive && bootstrap.controlToken && setSetupApi(createSetupApi(bootstrap))).catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [open, client]);

  const clearDraft = useCallback((key: string) => {
    const next = { ...draftRef.current };
    delete next[key];
    draftRef.current = next;
    setDrafts(next);
  }, []);

  // 요청을 순서대로 보낸다. 응답의 전체 설정 표가 다른 칸의 새 값을 덮어쓰지 않게 한다.
  const perform = useCallback((key: string, work: () => Promise<string>): Promise<boolean> => {
    const running = inFlight.current.get(key);
    if (running) return running;
    setStatus((previous) => ({ ...previous, [key]: { state: "saving", message: t("저장하는 중입니다") } }));
    const operation = queue.current.then(async () => {
      try {
        const message = await work();
        clearDraft(key);
        setStatus((previous) => ({ ...previous, [key]: { state: "saved", message } }));
        return true;
      } catch (reason) {
        clearDraft(key);
        setStatus((previous) => ({ ...previous, [key]: { state: "error", message: settingErrorText(reason instanceof Error ? reason.message : String(reason)) } }));
        return false;
      } finally {
        inFlight.current.delete(key);
      }
    });
    inFlight.current.set(key, operation);
    queue.current = operation;
    return operation;
  }, [clearDraft]);

  const save = useCallback((key: string, value: SettingValue): Promise<boolean> => {
    if (!client) return Promise.resolve(false);
    return perform(key, async () => {
      const next = await client.patchSettings({ [key]: value });
      viewRef.current = next;
      setView(next);
      if (key === "google_write_enabled" && value === true) {
        try {
          await client.startGoogleOAuth();
        } catch {
          throw new Error(SAVED_BUT_GOOGLE_FAILED());
        }
        return t("저장됨 · 브라우저에서 Google 권한 연결을 완료해 주세요");
      }
      return next.settings.find((row) => row.key === key)?.restart_required ? t("저장됨 · 다시 시작하면 적용") : t("저장됨");
    });
  }, [client, perform]);

  const reset = useCallback((key: string): Promise<boolean> => {
    if (!client) return Promise.resolve(false);
    return perform(key, async () => {
      const next = await client.resetSettings([key]);
      viewRef.current = next;
      setView(next);
      return next.settings.find((row) => row.key === key)?.restart_required ? t("기본값으로 돌렸습니다 · 다시 시작하면 적용") : t("기본값으로 돌렸습니다");
    });
  }, [client, perform]);

  const saveDraft = useCallback((key: string): Promise<boolean> => {
    const row = viewRef.current?.settings.find((candidate) => candidate.key === key);
    const text = draftRef.current[key];
    if (!row || text === undefined || text === draftOf(row)) return Promise.resolve(true);
    try {
      return save(key, settingDraftValue(row, text));
    } catch (reason) {
      clearDraft(key);
      setStatus((previous) => ({ ...previous, [key]: { state: "error", message: settingErrorText(String(reason)) } }));
      return Promise.resolve(false);
    }
  }, [save, clearDraft]);

  const requestClose = useCallback(async () => {
    if (closing.current) return;
    closing.current = true;
    setIsClosing(true);
    try {
      const results = await Promise.all([...Object.keys(draftRef.current).map(saveDraft), ...inFlight.current.values()]);
      if (results.every(Boolean)) onClose();
      else setError(t("저장하지 못한 설정이 있습니다. 해당 칸의 안내를 확인해 주세요."));
    } finally {
      closing.current = false;
      setIsClosing(false);
    }
  }, [saveDraft, onClose]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f") {
        event.preventDefault();
        searchRef.current?.focus();
        searchRef.current?.select();
      }
      if (event.key === "Escape" && !event.defaultPrevented) { event.preventDefault(); void requestClose(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, requestClose]);

  const control = (row: SettingRow) => <SettingControl key={row.key} row={row} status={status[row.key]}
    draft={drafts[row.key] ?? draftOf(row)} onDraft={(text) => {
      const next = { ...draftRef.current, [row.key]: text };
      draftRef.current = next;
      setDrafts(next);
    }} onSave={(value) => void save(row.key, value)} onSaveDraft={() => void saveDraft(row.key)} onReset={() => void reset(row.key)} />;

  const navigate = (next: Destination) => { setRoute(next); setQuery(""); setError(""); };
  const rowsFor = (group: string) => (view?.settings ?? []).filter(row => row.group === group);
  const rowList = (rows: SettingRow[]) => rows.length > 0 && <ul className="settings-rows">{rows.map(control)}</ul>;
  const entries = useMemo(() => settingsIndex(view?.settings ?? []), [view]);
  const matches = query.trim() ? entries.filter(item => item.label.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())) : [];
  const loaded = !!view;
  useLayoutEffect(() => {
    const body = bodyRef.current;
    if (!open || !body) return;
    const target = route.anchor ? Array.from(body.querySelectorAll<HTMLElement>("[id]")).find(el => el.id === route.anchor) : null;
    if (!target) { body.scrollTop = 0; return; }
    const fold = target.closest("details");
    if (fold) fold.open = true;
    target.scrollIntoView?.({ block: "start" });
    if (!target.matches("input, select, textarea, button")) target.tabIndex = -1;
    target.focus({ preventScroll: true });
  }, [route, open, loaded]);
  const restartCount = (view?.settings ?? []).filter((row) => row.restart_required).length;

  if (!open) return null;
  const groupLabel = sections.find(item => item.id === section)?.label;

  return (
    <div className="settings-veil" role="dialog" aria-modal="true" aria-label={t("설정")}>
      <div className="settings-screen">
        <nav className="settings-nav" aria-label={t("설정 분류")}>
          <label className="settings-search"><Search size={15} aria-hidden="true" />
            <input ref={searchRef} type="search" aria-label={t("설정 찾기")} placeholder={t("설정 찾기")} value={query}
              onChange={event => setQuery(event.target.value)}
              onKeyDown={event => { if (event.key === "Enter" && matches[0]) navigate(matches[0].route); }} />
            <kbd>Ctrl F</kbd>
          </label>
          {query.trim() ? <>
            {matches.map(({ label, route: result }, index) => <button type="button" key={index} className="settings-nav-item"
              onClick={() => navigate(result)}>{label}</button>)}
            {!matches.length && <p className="settings-note" role="status">{t("일치하는 설정이 없습니다.")}</p>}
          </> : sections.map(item => {
            const Icon = icons[item.id];
            return <button key={item.id} type="button" aria-current={section === item.id ? "page" : undefined}
              className={`settings-nav-item${section === item.id ? " active" : ""}`} onClick={() => navigate(resolveSection(item.id))}>
              <Icon size={15} /><span>{item.label}</span>
            </button>;
          })}
        </nav>

        <section ref={bodyRef} className="settings-body" aria-labelledby="settings-title">
          <header className="settings-head">
            <h2 id="settings-title">{groupLabel}</h2>
            {restartCount > 0 && (
              <span className="settings-restart"><RotateCcw size={13} /> {t("다시 시작해야 적용되는 값")} {restartCount}{t("개")}</span>
            )}
            <button className="settings-close" type="button" onClick={() => void requestClose()} disabled={isClosing} aria-label={t("설정 닫기")}><X size={16} /></button>
          </header>
          {error && <p className="settings-error" role="alert">{error}</p>}
          {!view && !error && <p className="settings-note"><Loader2 size={14} className="spin" /> {t("설정을 읽는 중입니다")}</p>}

          <div className="settings-content">
            {section === "general" && <>
              <h3>{t("나를 부르는 법")}</h3>
              <ul className="settings-rows">{rowsFor("general").filter(row => row.key === "user_label").map(control)}<LanguageBlock /></ul>
              <h3>{t("알림과 시작")}</h3>
              <ul className="settings-rows">
                {rowsFor("general").filter(row => row.key !== "user_label" && row.key !== "pack_files_dir").map(control)}
                <NotifyBlock /><StartupRow />
              </ul>
              {rowsFor("general").some(row => row.key === "pack_files_dir") && <details className="settings-advanced">
                <summary>{t("고급")}</summary>{rowList(rowsFor("general").filter(row => row.key === "pack_files_dir"))}
              </details>}
            </>}
            {section === "model" && <>
              <div id="strata">{client && <StrataCard client={client} />}</div>
              <ModelSection api={setupApi} onChanged={() => window.dispatchEvent(new Event("ontelic:model-changed"))} />
              <div id="image-models">{client && <GenImageModelsCard client={client} />}</div>
              {rowList(rowsFor("model").filter(row => row.key === "agent_thinking_policy"))}
              <details className="settings-advanced"><summary>{t("고급")}</summary>
                {rowList(rowsFor("model").filter(row => row.key !== "agent_thinking_policy"))}
              </details>
            </>}
            {section === "connect" && <SettingsConnections client={client} api={setupApi} route={route} navigate={navigate}
              claudeSettings={<>
                {rowsFor("connect").length > 0 && <section className="settings-handoff">
                  <h3>{t("반대 방향 · 손자리가 막히면 내 클로드에게")}</h3>
                  <p className="settings-note">{t("넘긴 일은 답에 「클로드(내 구독)에게 넘겨 처리했습니다」와 그 이유가 적힙니다. 손자리 실력을 재는 판은 켜 둬도 넘기지 않습니다.")}</p>
                  {rowList(rowsFor("connect"))}
                </section>}
                <section id="scribe"><h3>{t("서기")}</h3>
                  {client && <ScribeSection client={client} rows={rowsFor("scribe")} control={control} save={save} />}
                </section>
              </>} />}
            {section === "packs" && client && <PacksSection client={client} />}
            {section === "personal" && <>
              <section id="about_me"><h3>{t("나에 대한 지침")}</h3><AboutMeSection api={setupApi} /></section>
              <section id="memory"><h3>{t("메모리")}</h3>{rowList(rowsFor("memory"))}<LearnedPanel client={client} open /></section>
              <section id="import"><h3>{t("지침 가져오기")}</h3><ImportSection api={setupApi} /></section>
              <section id="mover"><h3>{t("AI 이사")}</h3>{client && <MoverStart client={client} onStarted={onClose} />}</section>
            </>}
            {section === "permissions" && <>
              {rowList(rowsFor("permissions"))}
              <div id="folders">{client && <GrantedPaths client={client} />}</div>
              <section id="takeover"><h3>{t("이어받기")}</h3>{rowList(rowsFor("takeover"))}<TakeoverHowTo /></section>
            </>}
            {section === "voice" && rowList(rowsFor("voice"))}
            {section === "app" && <>
              {client && <AppSection client={client} onClose={() => void requestClose()} />}
              <section id="data"><h3>{t("데이터와 백업")}</h3>{client && <DataSection client={client} />}</section>
              <section id="skills"><h3>{t("주로 무엇에 쓰시나요")}</h3>
                {client && <SkillDomainPicker load={() => client.getSkillDomains()} apply={async domains => {
                  const next = await client.applySkillDomains(domains);
                  setView(await client.getSettings());
                  return next;
                }} />}
                {rowList(rowsFor("skills").filter(row => row.key !== "skills_domains"))}
              </section>
              <details className="settings-advanced"><summary>{t("고급")}</summary>
                <section id="labs"><h3>{t("실험실")}</h3>{rowList(rowsFor("labs"))}</section>
                {/* F2 · G4 — 제거가 제품 흐름의 마지막 칸이다. 무엇이 남는지 말하지 않으면 수 GB 가 조용히 남는다. */}
                <h3>{t("앱을 지우면")}</h3>
                <ul className="settings-note settings-list">
                  <li>{t("스토어가 앱 안의 데이터(대화·설정·Sonjari가 설치한 Ollama)를 지웁니다.")}</li>
                  <li>{t("남는 것 ①")} <strong>{t("기억 복제본")}</strong> {t("— 사용자 폴더에 둡니다. 「데이터」에서 지울 수 있습니다.")}</li>
                  <li>{t("남는 것 ②")} <strong>{t("받은 AI 모델 파일")}</strong> {t("— Ollama 모델 폴더(보통")} <code>%USERPROFILE%\.ollama\models</code>{t("), 모델마다 수 GB 입니다. 다른 앱과 같이 쓰는 폴더라 Sonjari가 지우지 않습니다.")}</li>
                  <li>{t("따로 설치해 쓰던 Ollama 는 그대로입니다.")}</li>
                </ul>
              </details>
            </>}
          </div>
        </section>
      </div>
    </div>
  );
}

function GrantedPaths({ client }: { client: JarvisClient }) {
  const [paths, setPaths] = useState<{ read: string[]; write: string[] } | null>(null);
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState("");

  useEffect(() => {
    let alive = true;
    client.getGrantedPaths()
      .then((next) => { if (alive) setPaths(next); })
      .catch(() => { if (alive) setError(t("승인된 폴더 목록을 읽지 못했습니다.")); });
    return () => { alive = false; };
  }, [client]);

  const revoke = async (path: string, mode: "read" | "write") => {
    setRemoving(`${mode}:${path}`);
    setError("");
    try {
      const result = await client.revokeGrantedPath(path, mode);
      if (!result.ok) throw new Error(t("이미 승인 목록에서 사라졌습니다."));
      setPaths(result.granted_paths);
    } catch {
      setError(t("승인을 지우지 못했습니다. 다시 열어 확인해 주세요."));
    } finally {
      setRemoving("");
    }
  };

  return <div className="settings-block">
    <h3>{t("승인해 준 폴더")}</h3>
    <p className="settings-note">{t("승인 카드로 추가한 폴더만 표시합니다. 위의 직접 설정한 폴더와는 별개입니다. 지우면 다음 접근부터 막힙니다.")}</p>
    {error && <p className="settings-error" role="alert">{error}</p>}
    {!paths && !error && <p className="settings-note">{t("목록을 읽는 중입니다")}</p>}
    {paths && (paths.read.length || paths.write.length ? (["read", "write"] as const).map((mode) =>
      <div key={mode}>
        <h4>{mode === "read" ? t("읽기 승인") : t("쓰기 승인")}</h4>
        <ul className="settings-list">
          {paths[mode].map((path) => <li key={path}>
            <code>{path}</code>{" "}
            <button type="button" className="setup-btn-quiet" disabled={Boolean(removing)}
              aria-label={t("{0} 승인 지우기: {1}", mode === "read" ? t("읽기") : t("쓰기"), path)}
              onClick={() => void revoke(path, mode)}>{t("승인 지우기")}</button>
          </li>)}
        </ul>
      </div>
    ) : <p className="settings-note">{t("승인 카드로 추가한 폴더가 없습니다.")}</p>)}
  </div>;
}

const SAVED_BUT_GOOGLE_FAILED = () => t("설정은 저장했습니다. Google 권한 연결을 완료하지 못했습니다. 연결 메뉴에서 다시 연결해 주세요.");

export function settingErrorText(message: string): string {
  if (/Failed to fetch|NetworkError|Load failed|fetch failed|ECONNREFUSED|network request failed/i.test(message)) {
    return t("Sonjari 서버에 연결하지 못했습니다. 앱이 실행 중인지 확인한 뒤 다시 저장해 주세요.");
  }
  // 이미 사람이 읽을 문장(저장은 됐고 구글만 못 이음)은 그대로 — 화면 언어에 따라 글이 달라서 같은 문장과 비교한다.
  if (message === SAVED_BUT_GOOGLE_FAILED()) return message;
  message = message.replace(/^Error:\s*/, "");
  const code = message.replace(/^\d+\s*/, "").replace(/^\{"detail":"?|"?\}$/g, "");
  const [kind] = code.split(":");
  switch (kind) {
    case "too_small": return t("허용 범위보다 작습니다.");
    case "too_large": return t("허용 범위보다 큽니다.");
    case "expected_int": return t("숫자로 적어 주세요.");
    case "too_long": return t("너무 깁니다.");
    case "empty_model": return t("모델 이름을 비울 수 없습니다.");
    case "not_allowed": return t("이 화면에서는 바꿀 수 없는 값입니다.");
    case "unavailable": return t("지금은 켤 수 없습니다. 아래 안내를 확인해 주세요.");
    default: return t("저장하지 못했습니다: {0}", message);
  }
}

export function settingDraftValue(row: SettingRow, draft: string): SettingValue {
  if (row.kind === "int") {
    if (!draft.trim() || !Number.isFinite(Number(draft)) || !Number.isInteger(Number(draft))) throw new Error("expected_int");
    return Number(draft);
  }
  if (row.kind === "list") return draft.split("\n").map((line) => line.trim()).filter(Boolean);
  return draft.trim();
}

function SettingControl({ row, status, draft, onDraft, onSaveDraft, onSave, onReset }: {
  row: SettingRow;
  status?: FieldStatus;
  draft: string;
  onDraft: (text: string) => void;
  onSaveDraft: () => void;
  onSave: (value: SettingValue) => void;
  onReset: () => void;
}) {
  const busy = status?.state === "saving";
  const id = `setting-${row.key}`;
  // 이 판에 그 기능이 안 실려 있으면 **켜짐으로 보이면 안 된다.** 사람은 자기가 뭘 잘못한 줄 안다
  // (2026-09-18 노트북: 「소리 내어 답하기 켜짐」인데 한마디도 못 했다).
  const unavailable = String(row.unavailable || "");
  return (
    <li className={`settings-row${row.restart_required ? " is-pending" : ""}${unavailable ? " is-unavailable" : ""}`}>
      <div className="settings-row-text">
        <label htmlFor={id}>{row.label}{row.lab && <em className="settings-lab">{t("실험실")}</em>}</label>
        {row.help && <small>{row.help}</small>}
        {row.key === "agent_thinking_policy" && thinkingHelp(String(row.value)) && <small className="settings-choice-help">{thinkingHelp(String(row.value))}</small>}
        {unavailable && <small className="settings-unavailable">{unavailable}</small>}
        <span className="settings-source">
          {unavailable ? (row.unavailable_short || t("이 판에서는 못 씁니다")) : (row.source === "user" || !row.live || row.restart_required) && describeSource(row)}
          {row.source === "user" && !unavailable && (
            <button type="button" className="settings-reset" onClick={onReset} disabled={busy}><Undo2 size={12} /> {t("기본값으로")}</button>
          )}
        </span>
      </div>
      <div className="settings-row-control">
        {busy && <Loader2 size={14} className="spin" aria-label={t("저장하는 중")} />}
        {row.kind === "bool" && (
          <button id={id} type="button" role="switch" aria-checked={unavailable ? false : Boolean(row.value)} disabled={busy || !!unavailable}
            className={`settings-switch${!unavailable && row.value ? " is-on" : ""}`} onClick={() => onSave(!row.value)}>
            <span />
          </button>
        )}
        {row.kind === "choice" && (
          <select id={id} value={String(row.value)} disabled={busy || !!unavailable} onChange={(event) => onSave(event.target.value)}>
            {row.choices.map((choice) => <option key={choice} value={choice}>{choiceLabel(row.key, choice)}</option>)}
          </select>
        )}
        {(row.kind === "str" || row.kind === "model" || row.kind === "int") && (
          <input id={id} type={row.kind === "int" ? "number" : "text"} value={draft} disabled={busy || !!unavailable}
            min={row.min ?? undefined} max={row.max ?? undefined}
            aria-describedby={status ? `${id}-status` : undefined}
            onChange={(event) => onDraft(event.target.value)}
            onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); onSaveDraft(); } }} />
        )}
        {row.kind === "list" && (
          <textarea id={id} value={draft} rows={Math.min(6, Math.max(2, draft.split("\n").length))} disabled={busy || !!unavailable}
            aria-describedby={status ? `${id}-status` : undefined}
            onChange={(event) => onDraft(event.target.value)} placeholder={t("한 줄에 하나씩")} />
        )}
        {["str", "model", "int", "list"].includes(row.kind) && (
          <button type="button" className="settings-save" disabled={busy || !!unavailable || draft === draftOf(row)} onClick={onSaveDraft}>{t("저장")}</button>
        )}
        {status && <span id={`${id}-status`} className={`settings-field-status is-${status.state}`}
          role={status.state === "error" ? "alert" : "status"} aria-live="polite">{status.message}</span>}
      </div>
    </li>
  );
}

function draftOf(row: SettingRow): string {
  if (Array.isArray(row.value)) return row.value.join("\n");
  return row.value === null || row.value === undefined ? "" : String(row.value);
}

function choiceLabel(key: string, choice: string): string {
  if (key === "ollama_num_ctx") return `${Math.round(Number(choice) / 1024)}K`;
  if (key === "agent_thinking_policy") return THINKING_LABELS[choice] ?? choice;
  return choice;
}

// 고른 깊이의 한 줄 설명 — 입력창 칩(REASONING_OPTIONS)과 같은 글을 그대로 쓴다(설정 값 이름 → 칩 이름).
const THINKING_CHIP_ID: Record<string, string> = { auto: "auto", off: "fast", adaptive: "normal", always: "deep" };

export function thinkingHelp(choice: string): string {
  return REASONING_OPTIONS.find((row) => row.id === THINKING_CHIP_ID[choice])?.help ?? "";
}

// 입력창 「추론」 칩(ReasoningPicker)과 같은 말이다. 자동 = 보통으로 시작해 막히면 깊게.
export const THINKING_LABELS: Record<string, string> = {
  auto: t("자동"),
  off: t("빠르게"),
  adaptive: t("보통"),
  always: t("깊게"),
};

function ImportSection({ api }: { api: SetupApi | null }) {
  const imp = useInstructionImport(api);
  return (
    <div className="settings-block settings-import">
      <ImportPanel imp={imp} />
      <ImportPreview imp={imp} />
    </div>
  );
}

export function DataSection({ client }: { client: JarvisClient }) {
  const [backup, setBackup] = useState<BackupSummary | null>(null);
  const [message, setMessage] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(() => client.getBackup().then(setBackup).catch((reason) => setMessage(String(reason))), [client]);
  useEffect(() => { void refresh(); }, [refresh]);

  const run = async (work: () => Promise<string>) => {
    setBusy(true);
    try {
      setMessage(await work());
      await refresh();
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="settings-block">
      <h3>{t("기억 복제본")}</h3>
      <p className="settings-note">
        {t("앱을 지워도 대화와 배운 사실이 남도록 사용자 폴더에 복제본을 둡니다(최근")} {backup?.keep ?? 3}{t("개). 토큰·구글 연결·브라우저 기록·모델은 담지 않습니다.")}
      </p>
      {backup && !backup.enabled && <p className="settings-note">{t("지금은 꺼져 있습니다. 「메모리 › 기억 복제본 두기」에서 켤 수 있습니다.")}</p>}
      {backup?.enabled && (
        <>
          <p className="settings-path"><code>{backup.root}</code></p>
          <ul className="settings-generations">
            {backup.generations.length === 0 && <li>{t("아직 복제본이 없습니다.")}</li>}
            {backup.generations.map((row) => (
              <li key={row.generation}>
                <span className="tabular">{new Date(row.created_at * 1000).toLocaleString()}</span>
                <span>{reasonLabel(row.reason)}</span>
                <span className="tabular">{t("대화")} {row.tables.conversation_messages ?? 0}{t("줄 · 사실")} {row.tables.facts ?? 0}{t("개")}</span>
              </li>
            ))}
          </ul>
          <div className="settings-actions">
            <button type="button" className="setup-btn-go" disabled={busy}
              onClick={() => void run(async () => ((await client.backupNow()).ok ? t("지금 복제본을 만들었습니다.") : t("만들지 못했습니다.")))}>
              {t("지금 백업")}
            </button>
            <button type="button" className="setup-btn-quiet" onClick={() => void client.openFolder("backup")}>{t("폴더 열기")}</button>
          </div>
          <div className="settings-danger">
            <h4>{t("백업까지 지우기")}</h4>
            <p>
              {t("앱을 지울 때 스토어는 앱 안의 데이터만 지웁니다. 사용자 폴더의 복제본까지 없애려면 여기서 지우세요. 지우면 되살릴 수 없습니다. 지금 대화 기록은 그대로 남습니다.")}
            </p>
            {!confirming ? (
              <button type="button" className="settings-stop" disabled={busy || !backup.generations.length} onClick={() => setConfirming(true)}>
                {t("복제본")} {backup.generations.length}{t("개 지우기…")}
              </button>
            ) : (
              <div className="settings-actions">
                <button type="button" className="settings-stop" disabled={busy}
                  onClick={() => void run(async () => {
                    const done = await client.deleteBackups(backup.delete_confirmation);
                    setConfirming(false);
                    return done.ok ? t("복제본 {0}개를 지웠습니다.", done.removed?.length ?? 0) : t("지우지 못했습니다.");
                  })}>
                  {t("정말 지우기")}
                </button>
                <button type="button" className="setup-btn-quiet" onClick={() => setConfirming(false)}>{t("그만두기")}</button>
              </div>
            )}
          </div>
        </>
      )}
      <h3>{t("데이터 폴더")}</h3>
      <div className="settings-actions">
        <button type="button" className="setup-btn-quiet" onClick={() => void client.openFolder("data")}>{t("데이터 폴더 열기")}</button>
      </div>
      {message && <p className="settings-note" aria-live="polite">{message}</p>}
    </div>
  );
}

function reasonLabel(reason: string): string {
  return { shutdown: t("앱 닫을 때"), daily: t("하루 한 번"), manual: t("직접") }[reason] ?? reason;
}

function AppSection({ client, onClose }: { client: JarvisClient; onClose: () => void }) {
  const [message, setMessage] = useState("");
  const [diagnostic, setDiagnostic] = useState("");
  const [build, setBuild] = useState("");

  useEffect(() => {
    client.getHealth().then((health) => setBuild(health.build ?? "")).catch(() => setBuild(""));
  }, [client]);

  return (
    <div className="settings-block">
      <h3>{t("진단·다시 시작")}</h3>
      <ul className="settings-rows">
        <LocalRow id="diagnostics" label={t("진단 내보내기")} description={t("문제를 알릴 때 쓸 파일을 이 PC 에 만듭니다. 어디로도 보내지 않습니다. 대화·파일·토큰은 담지 않고 사용자 폴더 이름은 가립니다.")}>
          <button type="button" className="setup-btn-go" onClick={() => void client.exportDiagnostics()
            .then((made) => setDiagnostic(made.path)).catch((reason) => setMessage(String(reason)))}>
            {t("진단 파일 만들기")}
          </button>
          {diagnostic && <button type="button" className="setup-btn-quiet" onClick={() => void client.openFolder("diagnostics")}>{t("폴더 열기")}</button>}
        </LocalRow>
        <LocalRow id="setup" label={t("첫 실행 다시 하기")} description={t("PC 확인 · 모델 · 쓰임 · 연결을 처음부터 다시 봅니다. 대화·기억·설정은 지우지 않습니다.")}>
          <button type="button" className="setup-btn-quiet" onClick={() => void client.resetSetupState().then(async () => {
            if (isTauri()) {
              await invoke("open_setup");
              onClose();
            } else {
              window.location.search = "?mode=setup";
            }
          }).catch((reason) => setMessage(String(reason)))}>
            {t("첫 실행 다시 하기")}
          </button>
        </LocalRow>
      </ul>
      {diagnostic && <p className="settings-path"><code>{diagnostic}</code></p>}

      {/* F2 · G7 — 앱 정보. 목록은 packaging/THIRD_PARTY_NOTICES.md 와 같은 순서·같은 라이선스로 둔다. */}
      <h3 id="info">{t("정보")}</h3>
      <dl className="settings-about">
        <div><dt>{t("앱")}</dt><dd>Sonjari · RoboMetaFit</dd></div>
        <div><dt>{t("빌드")}</dt><dd><code>{build || t("확인 중")}</code></dd></div>
        <div><dt>{t("제3자 구성요소")}</dt><dd>
          {t("Ollama(MIT, 첫 실행에서 받음) · CPython(PSF) · Tauri(Apache-2.0/MIT) · WebView2(Microsoft) · 스킬 묶음(각 폴더의 LICENSE·SOURCE.json — MIT·Apache-2.0·CC-BY-4.0)")}
        </dd></div>
      </dl>
      {message && <p className="settings-error" role="alert">{message}</p>}
      <p className="settings-foot"><MessagesSquare size={13} /> {t("설정 파일은")} <code>data/settings.json</code> {t("한 곳에 삽니다.")}</p>
    </div>
  );
}

export function startupLabel(state: string): string {
  return {
    enabled: t("켜져 있습니다."),
    disabled: t("꺼져 있습니다."),
    disabled_by_user: t("작업 관리자 › 시작 앱에서 꺼 두셨습니다. 거기서 켜야 합니다."),
    disabled_by_policy: t("회사 정책으로 꺼져 있습니다."),
    enabled_by_policy: t("회사 정책으로 켜져 있습니다."),
    error: t("상태를 읽지 못했습니다."),
  }[state] ?? state;
}


function LocalRow({ id, label, description, children, changed }: {
  id: string; label: string; description: string; children?: ReactNode; changed?: boolean;
}) {
  return <li id={id} className="settings-row">
    <div className="settings-row-text"><span>{label}{changed && <em className="settings-pill">{t("바꿈")}</em>}</span><small>{description}</small></div>
    {children && <div className="settings-row-control">{children}</div>}
  </li>;
}

function StartupRow() {
  const [startup, setStartup] = useState("");
  useEffect(() => {
    if (!isTauri()) {
      setStartup("unpackaged");
      return;
    }
    invoke<{ state: string }>("startup_task", { enable: null }).then((next) => setStartup(next.state)).catch(() => setStartup("error"));
  }, []);

  const label = t("Windows 시작 시 켜기");
  return <LocalRow id="startup" label={label} description={startup === "unpackaged"
    ? t("이 설치는 스토어 패키지가 아니라서 시작 프로그램을 여기서 바꾸지 않습니다.")
    : startupLabel(startup) || t("확인 중")}>
    {(startup === "disabled" || startup === "enabled") && <button type="button" role="switch" aria-label={label}
      aria-checked={startup === "enabled"} className={`settings-switch${startup === "enabled" ? " is-on" : ""}`}
      onClick={() => void invoke<{ state: string }>("startup_task", { enable: startup !== "enabled" })
        .then(next => setStartup(next.state)).catch(() => setStartup("error"))}><span /></button>}
  </LocalRow>;
}

function LanguageBlock() {
  return <LocalRow id="language" label={t("화면 언어")} description={t("바꾸면 화면을 다시 엽니다. 처음에는 윈도우 언어를 따릅니다.")}>
    <select aria-label={t("화면 언어")} value={lang()} onChange={event => setLang(event.target.value as Lang)}>
      <option value="ko">한국어</option>
      <option value="en">English</option>
    </select>
  </LocalRow>;
}

function NotifyBlock() {
  const [on, setOn] = useState(readNotifyEnabled);
  return <LocalRow id="notification" label={t("윈도우 알림 받기")} changed={!on}
    description={t("창을 내려 둔 동안 일이 끝나거나 사람의 확인이 필요하면 알립니다.")}>
    <button id="setting-notify-enabled" type="button" role="switch" aria-label={t("윈도우 알림 받기")} aria-checked={on}
      className={`settings-switch${on ? " is-on" : ""}`} onClick={() => { writeNotifyEnabled(!on); setOn(!on); }}><span /></button>
  </LocalRow>;
}
