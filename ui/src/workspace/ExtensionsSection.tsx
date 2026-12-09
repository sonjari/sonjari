/**
 * 확장 (12-01 미리보기 → 12-03 ADR-SDK-1 실행).
 *
 * 문서\Sonjari\extensions\<id>\<판> 의 확장을 ① 정적 검사(`GET /v1/extensions/previews`) → ② 이 PC 가두개를 잰 뒤에만
 * ③ 가둔 상자 안에서 시험(`POST /v1/extensions/trial`) → ④ 같은 파일 지문으로 시험을 통과했을 때만 「허용」.
 * 허용은 이 창에서 사람이 누른 클릭으로만 된다 — 네이티브 확인 창(`extension_allow`)이 클릭에 묶인 일회용 확인표를 쓰고,
 * 백엔드는 토큰만으로는 허용하지 않는다(클로드 · 스크립트가 HTTP 로 허용을 만들 수 없게).
 * 작성자가 쓴 글(이름 · 요약)은 `author_quotes` 로 따로 오고, 화면은 그것을 **인용**으로만 보인다(판정 글과 섞지 않는다).
 */
import { t, lang } from "../i18n";
import { Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { isTauri, type JarvisClient } from "../backend";
import "./externalSearch.css";

export interface ExtensionTrial {
  execution: string; digest: string; initialize: boolean; tools: string[]; passed: boolean; error: string | null;
  fixture_results: Array<{ expected: string; got: string | null; pass: boolean }>; seconds?: number;
}
export interface ExtensionPreview {
  id?: string; version?: string; status: string; execution: string; folder: string;
  permission_lines: string[]; file_hashes: Record<string, string>; package_digest: string | null;
  license_findings: Array<Record<string, unknown>>; warnings: string[]; errors: string[];
  author_quotes: { name?: string; summary?: string };
  trial?: ExtensionTrial | null; allowed?: boolean; can_allow?: boolean;
  model_check?: { n: number; successes: number; model: string } | null;
}
interface IsolationItem { verdict: "blocked" | "open" | "unmeasured" }
export interface ExtensionPreviews {
  root: string; can_allow: boolean; isolation_proven: boolean; reason: string; extensions: ExtensionPreview[];
  isolation?: { items?: Record<string, IsolationItem>; measured_at?: number } | null;
}

const ITEM_LABEL: Record<string, string> = {
  read_home_decoy: "내 폴더 파일 읽기", read_documents_decoy: "문서 폴더 읽기", read_control_token: "손자리 열쇠 읽기",
  write_home: "내 폴더에 쓰기", write_user_temp: "임시 폴더에 쓰기", loopback: "이 PC 안 연결(손자리 본체 등)",
  dns: "인터넷 주소 찾기", spawn: "다른 프로그램 실행",
};
const VERDICT: Record<string, string> = { blocked: "막힘", open: "뚫림", unmeasured: "측정 불가" };

export function ExtensionsSection({ client }: { client: JarvisClient }) {
  const [data, setData] = useState<ExtensionPreviews | null>(null);
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const load = useCallback(() => client.getExtensionPreviews().then(setData).catch(() => setError(true)), [client]);
  useEffect(() => { void load(); }, [load]);

  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key); setNote(null);
    try { await fn(); } catch (e) { setNote(String(e instanceof Error ? e.message : e)); }
    finally { setBusy(null); await load(); }
  };
  const allow = (ext: ExtensionPreview) => run(`allow:${ext.folder}`, async () => {
    if (!isTauri()) throw new Error(t("허용은 데스크톱 앱 창에서만 누를 수 있습니다."));
    await invoke("extension_allow", { extensionId: ext.id, version: ext.version, digest: ext.package_digest,
      name: ext.author_quotes.name ?? ext.id ?? "", english: lang() === "en" });
  });

  if (error) return <p className="settings-error" role="alert">{t("확장 목록을 읽지 못했습니다. 손자리 본체가 켜져 있는지 확인해 주세요.")}</p>;
  if (!data) return <p className="settings-note"><Loader2 size={14} className="spin" /> {t("확장을 검사하는 중입니다")}</p>;
  const items = Object.entries(data.isolation?.items ?? {});
  return (
    <div className="settings-block xs-section">
      <p className="settings-note">{t("클로드가 이 PC에 만든 확장을 검사합니다. 넣을 폴더:")} <code>{data.root}</code></p>
      <section className="xp-card" aria-label={t("이 PC 가두개")}>
        <header className="xp-head">
          <strong>{t("이 PC 가두개")}</strong>
          <span className={`xp-tag ${data.isolation_proven ? "ok" : "bad"}`}>
            {data.isolation_proven ? t("증명됨") : data.reason === "not_measured" ? t("아직 안 잼") : t("증명 안 됨")}
          </span>
        </header>
        {!data.isolation_proven && (
          <p className="xs-guard">{t("가두개를 이 PC에서 재기 전에는 확장을 한 번도 실행하지 않습니다 — 미리보기까지만 됩니다.")}</p>
        )}
        {items.length > 0 && (
          <ul className="xp-perm">
            {items.map(([name, item]) => <li key={name}>{t(ITEM_LABEL[name] ?? name)} · {t(VERDICT[item.verdict] ?? item.verdict)}</li>)}
          </ul>
        )}
        <div className="settings-actions">
          <button type="button" className="setup-btn" disabled={busy !== null}
            onClick={() => run("measure", () => client.measureExtensionIsolation())}>
            {busy === "measure" ? <Loader2 size={14} className="spin" /> : null} {t("이 PC에서 재기")}
          </button>
        </div>
      </section>
      {data.extensions.length === 0 && <p className="settings-note">{t("아직 확장이 없습니다. 클로드에게 「손자리 확장 만들어 줘」라고 하면 이 폴더에 만듭니다.")}</p>}
      {data.extensions.map((ext) => {
        const ok = ext.status === "preview" && ext.errors.length === 0;
        const trial = ext.trial;
        const passedCount = trial ? trial.fixture_results.filter((r) => r.pass).length : 0;
        return (
          <section key={ext.folder} className="xp-card" aria-label={ext.id ?? ext.folder}>
            <header className="xp-head">
              <strong>{ext.author_quotes.name ? <q>{ext.author_quotes.name}</q> : (ext.id ?? t("이름 없음"))}</strong>
              <small>{ext.id} {ext.version}</small>
              <span className={`xp-tag ${ok ? "ok" : "bad"}`}>
                {ext.allowed ? t("허용됨") : trial?.passed ? t("가둔 시험 통과") : ok ? t("선언 검사 통과") : t("막힘")}
              </span>
            </header>
            {ext.author_quotes.summary && <p className="xp-quote">{t("만든 쪽 설명")} · <q>{ext.author_quotes.summary}</q></p>}
            <ul className="xp-perm">
              {ext.permission_lines.map((line) => <li key={line}>{line}</li>)}
              <li>{t("파일 지문 {0}개 잠금", Object.keys(ext.file_hashes).length)}</li>
              {!trial && <li>{t("아직 한 번도 실행하지 않음")}</li>}
              {!trial && <li>{t("위 요청 수는 만든 쪽이 적어 낸 것입니다 — 코드가 실제로 하는 일은 아직 확인하지 않았습니다")}</li>}
              {trial && <li>{t("가둔 상자에서 견본 검사 {0}/{1} 통과", passedCount, trial.fixture_results.length)}{trial.error ? ` · ${trial.error}` : ""}</li>}
              {ext.model_check && <li>{t("이 PC 모델({0})로 {1}번 중 {2}번 맞게 씀 — 보증이 아니라 잰 값", ext.model_check.model || "?", ext.model_check.n, ext.model_check.successes)}</li>}
            </ul>
            {[...ext.errors, ...ext.warnings].map((line) => <p key={line} className={ext.errors.includes(line) ? "settings-error" : "settings-note"}>{line}</p>)}
            <div className="settings-actions">
              <button type="button" className="setup-btn" disabled={!ok || !data.isolation_proven || busy !== null}
                onClick={() => run(`trial:${ext.folder}`, () => client.trialExtension(ext.id!, ext.version!))}>
                {busy === `trial:${ext.folder}` ? <Loader2 size={14} className="spin" /> : null} {t("가둬서 시험")}
              </button>
              {ext.allowed && (
                <button type="button" className="setup-btn" disabled={busy !== null}
                  onClick={() => run(`model:${ext.folder}`, () => client.modelCheckExtension(ext.id!, ext.version!))}>{t("이 PC 모델로 5번 써 보기")}</button>
              )}
              {ext.allowed ? (
                <button type="button" className="setup-btn" disabled={busy !== null}
                  onClick={() => run(`revoke:${ext.folder}`, () => client.revokeExtension(ext.id!, ext.version!))}>{t("허용 취소")}</button>
              ) : (
                <button type="button" className="setup-btn-go" disabled={!ext.can_allow || busy !== null}
                  title={ext.can_allow ? undefined : t("가둔 시험을 같은 파일로 통과해야 허용할 수 있습니다")}
                  onClick={() => allow(ext)}>{t("허용하고 넣기")}</button>
              )}
            </div>
          </section>
        );
      })}
      {note && <p className="settings-error" role="alert">{note}</p>}
      <p className="settings-note">{t("「허용」은 이 창에서 사람이 누른 클릭으로만 됩니다 — 손자리 도구나 MCP 를 거친 요청으로는 허용할 수 없습니다. 이 PC 에서 아무 명령이나 돌릴 수 있는 프로그램까지 막지는 못합니다.")}</p>
    </div>
  );
}
