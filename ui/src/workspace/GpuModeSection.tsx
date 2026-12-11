/** 켜 둔 램 부스트를 사용자가 직접 끄고 Ollama의 기본 배치로 돌아가는 길. */
import { t } from "../i18n";
import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import type { GpuModeView, SetupApi } from "../setup/setupApi";

export function GpuModeSection({ api }: { api: SetupApi | null }) {
  const [view, setView] = useState<GpuModeView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!api?.gpuMode) return;
    let alive = true;
    api.gpuMode().then((next) => { if (alive) setView(next); }).catch(() => undefined);
    return () => { alive = false; };
  }, [api]);

  if (!api?.setGpuMode || !view?.boost_active) return null;

  const release = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      setView(await api.setGpuMode!("speed"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="gpu-mode">
      <p className="settings-note" role="status">{t("지금 램 부스트가 켜져 있습니다.")}</p>
      <button type="button" className="model-row-btn" disabled={busy} onClick={() => void release()}>
        {busy && <Loader2 size={12} className="spin" />}
        {t("램 부스트 끄기")}
      </button>
      {error && <p className="settings-error" role="alert">{error}</p>}
    </div>
  );
}
