/**
 * 「내 API 키로 빠르게」가 켜져 있나 — 머리의 모델 칩이 **실제로 일하는 모델**을 적게 하려고 읽는다 (2026-12-07 대표).
 *
 * 켜져 있으면 대화 · 코드 일이 전부 클라우드 모델로 돈다(`byok.py`). 그런데 칩은 내 PC 모델 이름만 적어서
 * 「무료 모델을 켰는데 왜 아직 qwen 이지?」로 읽혔다. 이름은 백엔드가 준 표(무료 · 추천)에서 가져오고,
 * 표에 없으면(직접 넣은 주소) 모델 아이디를 그대로 적는다 — 지어내지 않는다.
 */
import { useEffect, useState } from "react";
import type { ByokStatus, SetupApi } from "../setup/setupApi";

export interface ByokActive {
  on: boolean;
  /** 칩에 적을 이름(번역 전 원문). */
  name: string;
  /** free = 키 없이 쓰는 무료 · paid = 추천 유료 · custom = 직접 넣은 주소. */
  kind: "free" | "paid" | "custom";
  /** 이름에 공급자가 안 들어 있을 때 칩 옆에 붙이는 짧은 꼬리표. */
  tag: string;
}

export const BYOK_OFF: ByokActive = { on: false, name: "", kind: "paid", tag: "" };

/** 상태 표에서 칩에 쓸 값을 뽑는다. 꺼져 있거나 선택이 없으면 꺼진 것으로 본다. */
export function byokActiveFrom(status: ByokStatus | null | undefined): ByokActive {
  // 「데우는 동안만 무료」가 켜져 있으면 평소엔 내 PC 모델이 일한다 — 칩에 무료 모델을 적지 않는다.
  const picked = status?.enabled && !status.warm_bridge ? status.selection : null;
  if (!status || !picked) return BYOK_OFF;
  const free = (status.free_models ?? []).find((row) => row.id === picked.model);
  if (free) return { on: true, name: free.name, kind: "free", tag: "" };
  if (picked.custom) return { on: true, name: picked.model, kind: "custom", tag: "API" };
  const rec = status.recommendations.find((row) => row.id === picked.model);
  return { on: true, name: rec?.name ?? picked.model, kind: "paid", tag: "OpenRouter" };
}

/** 설정에서 켜고 끌 때 `ontelic:model-changed` 가 오므로 그때 다시 읽는다. 읽기에 실패하면 꺼진 것으로 둔다(칩은 옛 모습 그대로). */
export function useByokActive(api: SetupApi | null): ByokActive {
  const [active, setActive] = useState<ByokActive>(BYOK_OFF);
  useEffect(() => {
    if (!api?.byokStatus) return;
    let live = true;
    const read = () => {
      void api.byokStatus?.().then((status) => { if (live) setActive(byokActiveFrom(status)); }).catch(() => undefined);
    };
    read();
    window.addEventListener("ontelic:model-changed", read);
    return () => { live = false; window.removeEventListener("ontelic:model-changed", read); };
  }, [api]);
  return active;
}
