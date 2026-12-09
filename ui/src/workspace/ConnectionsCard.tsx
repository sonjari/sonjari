/**
 * 다른 AI 앱에 Sonjari 잇기 (12-01 W4 · connect2).
 *
 * ★ 12-01 대표: 「왜 설정이 이 안에 통합이 안 됐노」 — 처음 판은 클로드 칸(ConnectPanel) 밑에 따로 칸을 세우고
 *   줄마다 큰 「미리보기」 상자 단추를 달았다. 이제 `ConnectionRows` 가 ConnectPanel 의 같은 목록(`imp-list`) 안에
 *   같은 줄 모양(`imp-row` · 이름 + 상태 + 오른쪽 글자 단추)으로 들어간다. 미리보기 · 바뀔 줄은 그 줄 아래로 펼친다.
 */
import { Plug } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { t } from "../i18n";
import type { ConnectionPreview, ConnectionReceipt, ConnectionTarget, SetupApi } from "../setup/setupApi";
import "./externalSearch.css";

function reasonText(reason?: string) {
  switch (reason) {
    case "harness_unconfirmed": return t("VS Code에서 사용하는 하네스를 확인해 주세요.");
    case "not_installed": return t("설치를 확인할 수 없습니다.");
    case "server_name_conflict": return t("같은 이름의 서버가 있어 설정을 보존했습니다.");
    case "config_readonly": return t("읽기 전용 설정입니다.");
    case "unknown_plan":
    case "plan_changed":
    case "config_changed": return t("설정이 바뀌었습니다. 미리보기를 다시 열어 주세요.");
    default: return t("설정 파일과 프로필을 확인해 주세요.");
  }
}

function statusOf(row: ConnectionTarget): { tone: "ok" | "quiet" | "signal"; text: string } {
  if (row.registered) return { tone: "ok", text: t("연결됨") };
  if (!row.reason && row.detected) return { tone: "quiet", text: t("감지됨") };
  return { tone: "quiet", text: t("확인 전") };
}

/** ConnectPanel 의 `imp-list` 안에 들어가는 줄들. 마지막에 「지울 때 뺄까요?」 줄 하나. */
export function ConnectionRows({ api, target, onTargets }: { api: SetupApi | null; target?: string; onTargets?: (rows: ConnectionTarget[]) => void }) {
  const [targets, setTargets] = useState<ConnectionTarget[]>([]);
  const [receipts, setReceipts] = useState<ConnectionReceipt[]>([]);
  const [shown, setShown] = useState<{ id: string; plan: ConnectionPreview } | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ id: string; text: string } | null>(null);
  const refresh = useCallback(async () => {
    if (!api) return;
    const [rows, ledger] = await Promise.all([api.connectionTargets(), api.connectionReceipts()]);
    setTargets(rows.targets);
    onTargets?.(rows.targets);
    setReceipts(ledger.receipts);
    setLoaded(true);
    setSelected(ids => ids.filter(id => ledger.receipts.some(r => r.receipt_id === id)));
  }, [api, onTargets]);
  useEffect(() => { void refresh().catch(() => setMessage({ id: "", text: t("연결 목록을 읽지 못했습니다.") })); }, [refresh]);
  if (!api) return null;

  async function run(id: string, action: () => Promise<void>) {
    setBusy(true);
    setMessage(null);
    try { await action(); }
    catch { setMessage({ id, text: t("연결 요청을 마치지 못했습니다. 다시 시도해 주세요.") }); }
    finally { setBusy(false); }
  }
  async function undo(id: string, ids: string[]) {
    setShown(null);
    for (const receiptId of ids) {
      const result = await api!.connectionUndo(receiptId);
      if (!result.ok) { setMessage({ id, text: reasonText(result.error) }); break; }
    }
    await refresh();
  }
  async function connect(id: string, planId: string, match: boolean) {
    const result = await api!.connectionApply(planId, match);
    setShown(null);
    if (!result.ok) setMessage({ id, text: reasonText(result.error) });
    await refresh();
  }

  if (target === "") return null;
  const visible = targets.filter(row => target === undefined || row.client === target);
  return <>
    {message?.id === "" && <li className="imp-row"><span className="imp-note is-signal" role="status">{message.text}</span></li>}
    {target === "receipts" && loaded && receipts.length === 0 && !message && <li className="imp-row">{t("저장된 연결 기록이 없습니다.")}</li>}
    {visible.map(row => {
      const plan = shown?.id === row.profile_id ? shown.plan : null;
      const receipt = receipts.find(r => r.profile_id === row.profile_id);
      const overlap = plan?.model_overlap;
      const status = statusOf(row);
      const several = targets.filter(r => r.client === row.client).length > 1;
      return <li key={row.profile_id} className={`imp-row${row.detected || row.registered ? "" : " is-off"}`}>
        <span className="firstrun-logo" aria-hidden="true"><Plug size={16} strokeWidth={1.6} /></span>
        <span className="imp-name">
          <b>{row.name}</b>
          <span className={`imp-note is-${status.tone}`}>{status.text}</span>
          {(plan || several) && row.path && <span className="imp-path-text">{row.path}</span>}
          {message?.id === row.profile_id && <span className="imp-note is-signal" role="status">{message.text}</span>}
        </span>
        <span className="imp-row-actions">
          {plan
            ? <button type="button" className="imp-link is-quiet" disabled={busy} onClick={() => setShown(null)}>{t("접기")}</button>
            : <button type="button" className="imp-link is-quiet" disabled={busy} onClick={() => void run(row.profile_id, async () => {
              setShown({ id: row.profile_id, plan: await api.connectionPreview(row.profile_id) });
            })}>{t("미리보기")}</button>}
          {receipt && <>
            <button type="button" className="imp-link is-quiet" disabled={busy} onClick={() => void run(row.profile_id, async () => {
              const result = await api.connectionCheck(receipt.receipt_id);
              setMessage({ id: row.profile_id, text: result.ok ? t("설정 확인됨 · 앱에서 호출 확인 대기") : reasonText(result.error) });
            })}>{t("연결 확인")}</button>
            <button type="button" className="imp-link is-stop" disabled={busy}
              onClick={() => void run(row.profile_id, () => undo(row.profile_id, [receipt.receipt_id]))}>{t("풀기")}</button>
          </>}
        </span>
        {plan && <div className="cn-plan">
          {!plan.can_connect && <p className="imp-hint">{reasonText(plan.error ?? row.reason)}</p>}
          {plan.redacted_diff && <pre className="hm-diff">{plan.redacted_diff}</pre>}
          {overlap && <p className="hm-warn">
            {t("모델이 달라 멈출 수 있습니다.")}{" "}
            {t("이 PC는 모델을 한 번에 하나만 올립니다. Hermes({0})와 손자리({1})가 서로 밀어내면 Hermes가 결과를 기다리다 멈춥니다.", overlap.hermes.name, overlap.sonjari.name)}
          </p>}
          {plan.can_connect && plan.plan_id && (!receipt || overlap) && <div className="imp-row-actions">
            <button type="button" className="imp-link" disabled={busy}
              onClick={() => void run(row.profile_id, () => connect(row.profile_id, plan.plan_id!, false))}>
              {overlap ? t("모델은 그대로 두고 잇기") : t("잇기")}
            </button>
            {overlap && <button type="button" className="imp-link" disabled={busy}
              onClick={() => void run(row.profile_id, () => connect(row.profile_id, plan.plan_id!, true))}>
              {t("손자리와 같은 모델로 맞추고 잇기")}
            </button>}
          </div>}
        </div>}
      </li>;
    })}
    {(target === undefined || target === "receipts") && receipts.length > 0 && <li className="imp-row cn-uninstall">
      <details>
        <summary>{t("손자리를 지울 때 꽂아 둔 곳에서도 뺄까요?")}</summary>
        <p className="imp-hint">{t("선택하지 않은 연결은 남깁니다.")}</p>
        {receipts.map(r => <label key={r.receipt_id}>
          <input type="checkbox" disabled={busy} checked={selected.includes(r.receipt_id)}
            onChange={e => setSelected(e.target.checked ? [...selected, r.receipt_id] : selected.filter(id => id !== r.receipt_id))} />
          <span className="imp-name"><b>{r.name}</b><span className="imp-path-text">{r.path}</span></span>
        </label>)}
        <button type="button" className="imp-link is-stop" disabled={busy || selected.length === 0}
          onClick={() => void run("", () => undo("", selected))}>{t("선택한 연결 풀기")}</button>
      </details>
    </li>}
  </>;
}

/** 따로 쓰는 자리(시험 · 옛 호출)용 — 같은 줄을 목록 하나에 담는다. */
export function ConnectionsCard({ api }: { api: SetupApi | null }) {
  if (!api) return null;
  return <section className="imp"><ul className="imp-list"><ConnectionRows api={api} /></ul></section>;
}
