import { useEffect, useRef, useState } from "react";
import { t } from "../i18n";
import { moverError, nativeClick, type Item, type MoveIndex, type Notes, type Turn } from "./moverApi";

export function MoverReview({ card, onChange, onReload, onCancel, busy }: {
  card: Turn; onChange: (card: Turn) => void; onReload: () => Promise<void>; onCancel: () => void; busy: boolean;
}) {
  const [items, setItems] = useState<Item[] | null>(null);
  const [selected, setSelected] = useState<string[]>(card.review?.selected_ids ?? []);
  const [notes, setNotes] = useState<Notes>({ instructions: "", memory: "" });
  const [preview, setPreview] = useState<Item | null>(null);
  const [page, setPage] = useState(0);
  const [reload, setReload] = useState(0);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);
  const [working, setWorking] = useState(false);
  const lock = useRef(false);
  const prepared = !editing && card.step === "review_output" && !!card.review;
  const disabled = busy || working;

  useEffect(() => {
    let alive = true;
    setError("");
    Promise.resolve().then(() => nativeClick<MoveIndex>(card, { action: "index" })).then(index => {
      if (!alive || !index) return;
      setItems(index.items);
      setSelected(card.review?.selected_ids ?? []);
      setNotes({ instructions: index.notes?.instructions ?? "", memory: index.notes?.memory ?? "" });
    }).catch(e => { if (alive) setError(moverError(e)); });
    return () => { alive = false; };
  }, [card.id, card.revision, reload]);

  async function run(work: () => Promise<void>) {
    if (lock.current) return;
    lock.current = true;
    setWorking(true);
    setError("");
    try { await work(); } catch (e) { setError(moverError(e)); }
    finally { lock.current = false; setWorking(false); }
  }

  const selectedSet = new Set(selected);
  const visibleItems = prepared ? (items ?? []).filter(item => selectedSet.has(item.id)) : items ?? [];
  const pageSize = 15;
  const lastPage = Math.max(0, Math.ceil(visibleItems.length / pageSize) - 1);
  const currentPage = Math.min(lastPage, page);

  return <>
    <h3>{prepared ? t("저장할 문서 미리보기") : t("대화 색인")}</h3>
    {items === null && !error && <p role="status">{t("색인을 읽는 중…")}</p>}
    {items !== null && <>
      <p>{t("대화 {0}개 · 선택 {1}개", items.length, selected.length)}</p>
      {selected.length > 0 && <p>{t("선택한 대화의 텍스트 전체를 저장합니다. 미리보기는 첫 인용입니다.")}</p>}
      {items.length === 0 && <p>{t("읽을 대화가 없습니다.")}</p>}
      <ul className="mover-items">{visibleItems.slice(currentPage * pageSize, (currentPage + 1) * pageSize).map(item =>
        <li key={item.id}><label>
          {!prepared && <input type="checkbox" checked={selected.includes(item.id)} disabled={disabled}
            onChange={e => setSelected(e.target.checked ? [...selected, item.id] : selected.filter(id => id !== item.id))} />}
          {item.title || t("제목 없음")} <small>{item.date ?? t("확인 전")} · {t("메시지 {0}개", item.count)}</small>
        </label><button type="button" className="imp-link is-quiet" disabled={disabled} onClick={() => void run(async () => {
          setPreview(await nativeClick<Item>(card, { action: "index", item_id: item.id }));
        })}>{t("인용 미리보기")}</button></li>)}</ul>
      {lastPage > 0 && <div className="decision-actions">
        <button className="deny" disabled={disabled || currentPage === 0} onClick={() => setPage(currentPage - 1)}>{t("이전")}</button>
        <button className="deny" disabled={disabled || currentPage === lastPage} onClick={() => setPage(currentPage + 1)}>{t("다음")}</button>
      </div>}
      {preview && <blockquote>{preview.title}<br />{preview.preview || t("텍스트 없음")}</blockquote>}
      {(["instructions", "memory"] as const).map(key => <label className="mover-note" key={key}>
        {key === "instructions" ? t("지침") : t("메모리")} · {notes[key] ? t("직접 입력") : t("내보내기에서 확인 전")}
        {prepared ? <span>{notes[key]}</span> :
          <textarea disabled={disabled} maxLength={16000} value={notes[key]} placeholder={t("직접 추가 (선택)")}
            onChange={e => setNotes({ ...notes, [key]: e.target.value })} />}
      </label>)}
      {prepared && <><p>{t("저장 위치")} · {card.review?.destination}</p>
        <button className="imp-link is-quiet mover-inline" disabled={disabled} onClick={() => setEditing(true)}>{t("선택 수정")}</button></>}
    </>}
    {error && <><p role="alert">{error}</p>
      <button className="imp-link mover-inline" disabled={disabled} onClick={() => void run(async () => {
        await onReload();
        setReload(n => n + 1);
      })}>{t("다시 읽기")}</button></>}
    <div className="decision-actions">
      <button className="deny" disabled={disabled} onClick={onCancel}>{t("취소")}</button>
      {items !== null &&
        <button className="approve" disabled={disabled || (!selected.length && !notes.instructions.trim() && !notes.memory.trim())}
          onClick={() => void run(async () => {
            const result = prepared && card.review
              ? await nativeClick<Turn>(card, { action: "publish", review_id: card.review.id })
              : await nativeClick<Turn>(card, { action: "destination", selected_ids: selected, ...notes });
            if (result) { setEditing(false); setPage(0); setPreview(null); onChange(result); }
          })}>{prepared ? t("문서 저장") : t("저장 폴더 선택")}</button>}
    </div>
  </>;
}
