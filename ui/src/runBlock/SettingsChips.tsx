// 답에 `ms-settings:<화면>` 이 있으면 「설정 열기」 칩 (2026-12-07). 서버가 아는 화면만 — 목록은 서버(`/v1/settings-pages`)가 정한다.
import { useEffect, useState } from "react";
import { t } from "../i18n";
import { explainRunError, httpRunApi, type RunApi } from "./runApi";
import { settingsLabel, settingsUrisIn } from "./shellFence";
import "./runBlock.css";

export function SettingsChips({ markdown, api = httpRunApi }: { markdown: string; api?: RunApi }) {
  const wanted = settingsUrisIn(markdown);
  const key = wanted.join(" ");
  const [known, setKnown] = useState<string[]>([]);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    if (!key) return undefined;
    let alive = true;
    api.settingsPages().then((pages) => alive && setKnown(pages)).catch(() => alive && setKnown([]));
    return () => { alive = false; };
  }, [key, api]);
  const shown = wanted.filter((uri) => known.includes(uri));
  if (!shown.length) return null;
  return (
    <div className="run-settings">
      {shown.map((uri) => (
        <button
          key={uri}
          type="button"
          className="run-settings-chip"
          onClick={() => {
            setProblem("");
            api.openSettings(uri).catch((error: unknown) => setProblem(explainRunError(error instanceof Error ? error.message : String(error))));
          }}
        >
          <span aria-hidden>⚙</span>{t("{0} 설정 열기", settingsLabel(uri))}<span aria-hidden>›</span>
        </button>
      ))}
      {problem && <span className="run-settings-error" role="alert">{problem}</span>}
    </div>
  );
}
