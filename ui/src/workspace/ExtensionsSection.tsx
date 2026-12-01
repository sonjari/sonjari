/**
 * 확장 미리보기 (12-01 시안 4 · W5 첫 조각).
 *
 * 문서\Sonjari\extensions\<id>\<판> 에 클로드가 만든 확장을 **실행하지 않고** 검사한 결과를 보인다(`GET /v1/extensions/previews`).
 * 대표 결정(가): 이 OS 에서 확장을 가둬 돌리는 장치를 증명하기 전에는 「허용」이 없다 — 단추는 잠그고 까닭을 그대로 말한다.
 * 작성자가 쓴 글(이름 · 요약)은 `author_quotes` 로 따로 오고, 화면은 그것을 **인용**으로만 보인다(판정 글과 섞지 않는다).
 */
import { t } from "../i18n";
import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import type { JarvisClient } from "../backend";
import "./externalSearch.css";

export interface ExtensionPreview {
  id?: string; version?: string; status: string; execution: string; folder: string;
  permission_lines: string[]; file_hashes: Record<string, string>; package_digest: string | null;
  license_findings: Array<Record<string, unknown>>; warnings: string[]; errors: string[];
  author_quotes: { name?: string; summary?: string };
}
export interface ExtensionPreviews { root: string; can_allow: boolean; isolation_proven: boolean; reason: string; extensions: ExtensionPreview[] }

export function ExtensionsSection({ client }: { client: JarvisClient }) {
  const [data, setData] = useState<ExtensionPreviews | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let alive = true;
    client.getExtensionPreviews().then((next) => alive && setData(next)).catch(() => alive && setError(true));
    return () => { alive = false; };
  }, [client]);
  if (error) return <p className="settings-error" role="alert">{t("확장 목록을 읽지 못했습니다. 손자리 본체가 켜져 있는지 확인해 주세요.")}</p>;
  if (!data) return <p className="settings-note"><Loader2 size={14} className="spin" /> {t("확장을 검사하는 중입니다")}</p>;
  return (
    <div className="settings-block xs-section">
      <p className="settings-note">{t("클로드가 이 PC에 만든 확장을 실행하지 않고 검사합니다. 넣을 폴더:")} <code>{data.root}</code></p>
      {!data.isolation_proven && (
        <p className="xs-guard">{t("이 PC에서는 확장을 가둬 돌리는 장치를 아직 증명하지 못했습니다 — 미리보기까지만 됩니다.")}</p>
      )}
      {data.extensions.length === 0 && <p className="settings-note">{t("아직 확장이 없습니다. 클로드에게 「손자리 확장 만들어 줘」라고 하면 이 폴더에 만듭니다.")}</p>}
      {data.extensions.map((ext) => {
        const ok = ext.status === "preview" && ext.errors.length === 0;
        return (
          <section key={ext.folder} className="xp-card" aria-label={ext.id ?? ext.folder}>
            <header className="xp-head">
              <strong>{ext.author_quotes.name ? <q>{ext.author_quotes.name}</q> : (ext.id ?? t("이름 없음"))}</strong>
              <small>{ext.id} {ext.version}</small>
              <span className={`xp-tag ${ok ? "ok" : "bad"}`}>{ok ? t("선언 검사 통과") : t("막힘")}</span>
            </header>
            {ext.author_quotes.summary && <p className="xp-quote">{t("만든 쪽 설명")} · <q>{ext.author_quotes.summary}</q></p>}
            <ul className="xp-perm">
              {ext.permission_lines.map((line) => <li key={line}>{line}</li>)}
              <li>{t("파일 지문 {0}개 잠금", Object.keys(ext.file_hashes).length)}</li>
              <li>{ext.execution === "not_run" ? t("아직 한 번도 실행하지 않음") : ext.execution}</li>
              {ext.execution === "not_run" && <li>{t("위 요청 수는 만든 쪽이 적어 낸 것입니다 — 코드가 실제로 하는 일은 아직 확인하지 않았습니다")}</li>}
            </ul>
            {[...ext.errors, ...ext.warnings].map((line) => <p key={line} className={ext.errors.includes(line) ? "settings-error" : "settings-note"}>{line}</p>)}
            <div className="settings-actions">
              <button type="button" className="setup-btn-go" disabled title={t("이 PC에서는 미리보기까지만 됩니다")}>{t("허용하고 넣기")}</button>
            </div>
          </section>
        );
      })}
      <p className="settings-note">{t("「허용」은 이 화면에서 사람만 누를 수 있습니다 — 클로드는 누를 수 없습니다.")}</p>
    </div>
  );
}
