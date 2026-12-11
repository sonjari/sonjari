/**
 * 설정 › 모델 › 받아 둔 모델 — 지우기 (2026-12-07 대표: 「저장소 관리에서 모델을 지울 수 있는 설정이 아예 없더라」).
 *
 * 한 줄 = 같은 가중치 파일을 쓰는 이름 묶음(백엔드 `ollama_storage.py`). 이름 하나씩 보이면 「글만 읽기」 이름을 지워도
 * 0GB 가 비어 사람이 헷갈린다 — 그래서 묶음으로 보이고, 크기는 「지우면 실제로 비는 크기」만 적는다.
 * 쓰는 중 · 엔진을 끄면 돌아갈 모델 · 코드 찾기 모델 · 올라가 있는 모델은 보이되 못 누른다(까닭을 적는다).
 */
import { t } from "../i18n";
import { useCallback, useEffect, useRef, useState } from "react";
import type { ModelRemoveResult, ModelStorageView, SetupApi, StoredModelGroup } from "../setup/setupApi";

const gb = (bytes: number) => (bytes / 2 ** 30).toFixed(1);

const REASONS: Record<string, string> = {
  in_use: "지금 쓰는 모델",
  fallback: "엔진을 끄면 돌아갈 모델",
  embedding: "코드 찾기에 쓰는 모델",
  loaded: "지금 올라가 있음",
};

const ERRORS: Record<string, string> = {
  in_use: "모델 파일을 다른 프로그램이 쓰고 있어 지우지 않았습니다. 아무것도 바뀌지 않았습니다.",
  protected: "지금 쓰는 모델이라 지우지 않았습니다.",
  changed: "그사이 목록이 바뀌었습니다. 다시 확인한 뒤 지워 주세요.",
  not_found: "그사이 목록이 바뀌었습니다. 다시 확인한 뒤 지워 주세요.",
  pulling: "모델을 받는 중에는 지울 수 없습니다. 받기가 끝난 뒤 다시 해 주세요.",
  busy: "다른 정리가 끝난 뒤 다시 해 주세요.",
  ollama_refused: "Ollama가 지우기를 거절했습니다. Ollama를 다시 켠 뒤 해 주세요.",
};

export function ModelStorage({ api }: { api: SetupApi }) {
  const [view, setView] = useState<ModelStorageView | null>(null);
  const [asking, setAsking] = useState<StoredModelGroup | null>(null);
  const [removing, setRemoving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);

  const load = useCallback(async () => {
    if (!api.modelStorage) return;
    try {
      setView(await api.modelStorage());
    } catch {
      setView(null);
    }
  }, [api]);
  useEffect(() => { void load(); }, [load]);

  if (!api.modelStorage || !api.removeStoredModel || !view || view.groups.length === 0) return null;

  function cancel() {
    setAsking(null);
    trigger.current?.focus();
  }

  async function remove(group: StoredModelGroup) {
    if (!api.removeStoredModel) return;
    setRemoving(true);
    setMessage(null);
    let result: ModelRemoveResult;
    try {
      result = await api.removeStoredModel(group.key, group.names);
    } catch {
      result = { ok: false };
    }
    setRemoving(false);
    setAsking(null);
    setMessage(result.ok
      ? { ok: true, text: t("{0}GB를 비웠습니다.", gb(result.freed_bytes ?? 0)) }
      : { ok: false, text: t(ERRORS[result.error ?? ""] ?? "모델을 지우지 못했습니다.") });
    await load();
  }

  return (
    <section className="model-storage" aria-labelledby="model-storage-title">
      <h3 id="model-storage-title">{t("받아 둔 모델 정리")}</h3>
      <p className="settings-note">
        {t("지우면 디스크가 비고, 다시 쓰려면 다시 받아야 합니다. 같은 파일을 쓰는 이름은 한 줄로 묶어 같이 지웁니다.")}
        {view.disk_free_bytes !== null && <> {t("남은 공간 {0}GB", gb(view.disk_free_bytes))}</>}
      </p>
      <ul className="model-rows">
        {view.groups.map((group) => {
          const reason = group.protected ? t(REASONS[group.protected] ?? "지금 쓰는 모델") : "";
          const cannot = !!group.protected || group.shared_only || view.busy || removing;
          return (
            <li key={group.key} className="model-row model-stored">
              <span className="model-row-name">
                <b>{group.label}</b>
                <small>
                  {group.names.length > 1 ? t("이름 {0}개 같이", group.names.length) : group.names[0]}
                  {reason && <> · <span className="model-stored-why">{reason}</span></>}
                </small>
              </span>
              <span className="model-row-fit num">
                {group.shared_only
                  ? t("다른 모델과 같은 파일 · 지워도 공간이 안 생김")
                  : t("지우면 {0}GB 비움", gb(group.frees_bytes))}
              </span>
              <span className="model-row-action">
                <button type="button" className="model-row-btn" disabled={cannot}
                  onClick={(event) => { trigger.current = event.currentTarget; setMessage(null); setAsking(group); }}>
                  {t("지우기…")}
                </button>
              </span>
            </li>
          );
        })}
      </ul>
      {asking && (
        <div className="engine-confirm" role="alertdialog" aria-labelledby="model-remove-title"
          onKeyDown={(event) => { if (event.key === "Escape" && !removing) cancel(); }}>
          <strong id="model-remove-title">{t("{0}을(를) 지울까요?", asking.label)}</strong>
          <ul>{asking.names.map((name) => <li key={name}><code>{name}</code></li>)}</ul>
          <p>{t("{0}GB가 비워집니다. 되돌릴 수 없습니다 — 다시 쓰려면 다시 받아야 합니다.", gb(asking.frees_bytes))}</p>
          <button type="button" className="model-row-btn" disabled={removing} onClick={cancel} autoFocus>
            {t("그대로 두기")}
          </button>{" "}
          <button type="button" className="model-row-btn" disabled={removing} onClick={() => void remove(asking)}>
            {removing ? t("지우는 중…") : t("지우기")}
          </button>
        </div>
      )}
      {message && <p className={message.ok ? "settings-note" : "settings-error"} role={message.ok ? "status" : "alert"}>{message.text}</p>}
    </section>
  );
}
