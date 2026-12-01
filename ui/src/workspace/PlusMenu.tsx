/**
 * 입력칸 + 단추(2026-11-24 대표: 「요소를 더 만들면 너무 커지니 + 하나에 부가 기능을」 · 음성 · 자동 · 권한은 그대로).
 *
 * 클립 단추 자리를 대신한다. 누르면 작은 차림표:
 *   파일 첨부 — 예전 클립 단추와 같은 일(최대 6개)
 *   그림 만들기 — 그림 무대를 「대기」로 연다(11-26 · 설명 · 크기 · 참고 사진 · 그리기). 무대가 없는 화면이면 입력칸에 「그림 그려 줘: 」.
 *     그림 모델이 이 PC 에 없으면 받기 카드를 띄운다 — 누른 것이 동의 · 다 받으면 그때 채운다(11-25 대표 「없으면 받기 시작」).
 *   3D 로 만들기 · 치수 부품 — 3D 팩이 켜져 있을 때만
 *   짧은 영상 — 영상 팩이 켜져 있을 때만
 * 항목은 말을 채우기만 한다 — 보내기는 사람이 누른다(무엇을 그릴지 이어서 적게).
 * 켜진 팩은 차림표를 열 때 서버에 한 번 묻는다. 못 물으면 팩 항목을 안 띄운다(모르는 것을 아는 척 그리지 않는다).
 */
import { t } from "../i18n";
import { Box, Clapperboard, ImagePlus, Paperclip, Plus, Ruler } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { JarvisClient } from "../backend";
import type { PacksView } from "../types";
import { GenImageModelsCard } from "./GenImageModelsCard";

export interface PlusMenuProps {
  onAttach: () => void;
  attachDisabled: boolean;
  onPrefill: (text: string) => void;
  listPacks?: () => Promise<PacksView>;
  /** 있으면 「그림 만들기」가 그림 모델이 받아져 있는지 먼저 묻는다(없으면 받기 카드). */
  client?: JarvisClient | null;
  /** 있으면 「그림 만들기」는 입력칸을 채우는 대신 그림 무대를 「대기」로 연다(11-26 · 설명 · 크기 · 참고 사진 · 그리기). */
  onImageStage?: () => void;
  disabled?: boolean;
}

interface Item {
  key: string;
  label: string;
  hint: string;
  icon: JSX.Element;
  run: () => void;
  disabled?: boolean;
}

export const PREFILL = {
  image: () => t("그림 그려 줘: "),
  gen3d: () => t("3D 로 만들어 줘: "),
  part: () => t("치수 부품 만들어 줘(예: 고양이 모래 털이판 30×25cm): "),
  video: () => t("짧은 영상 만들어 줘: "),
};

export function PlusMenu({ onAttach, attachDisabled, onPrefill, listPacks, client, disabled, onImageStage }: PlusMenuProps) {
  const [open, setOpen] = useState(false);
  const [imageCard, setImageCard] = useState(false);
  const [enabled, setEnabled] = useState<Set<string> | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    if (listPacks) {
      listPacks()
        .then((view) => { if (alive) setEnabled(new Set(view.packs.filter((p) => p.enabled).map((p) => p.id))); })
        .catch(() => { if (alive) setEnabled(new Set()); });
    } else {
      setEnabled(new Set());
    }
    const away = (event: MouseEvent) => { if (box.current && !box.current.contains(event.target as Node)) setOpen(false); };
    const esc = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { alive = false; document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open, listPacks]);

  const pick = (fn: () => void) => () => { setOpen(false); fn(); };
  // 그림 모델이 없으면 받기 카드 · 있으면 바로 연다(그림 무대 「대기」 · 무대가 없는 화면이면 입력칸 채우기).
  //   묻지 못하면(옛 본체 · 끊김) 막지 않고 연다.
  const openImage = () => { if (onImageStage) onImageStage(); else onPrefill(PREFILL.image()); };
  const startImage = () => {
    if (!client) { openImage(); return; }
    client.genImageModels()
      .then((status) => { if (status.all_ready) openImage(); else setImageCard(true); })
      .catch(() => openImage());
  };
  const items: Item[] = [
    { key: "attach", label: t("파일 첨부"), hint: attachDisabled ? t("첨부는 6개까지입니다") : t("PDF · Office · 문서 · 이미지, 6개까지 각 32MB"),
      icon: <Paperclip size={16} />, run: pick(onAttach), disabled: attachDisabled },
    { key: "image", label: t("그림 만들기"), hint: t("이 PC 그래픽카드로 한 장 15~30초"), icon: <ImagePlus size={16} />, run: pick(startImage) },
  ];
  if (enabled?.has("gen3d")) {
    items.push({ key: "gen3d", label: t("3D 로 만들기"), hint: t("그림 · 사진 · 상상 → 3D · 프린트 파일"), icon: <Box size={16} />, run: pick(() => onPrefill(PREFILL.gen3d())) });
    items.push({ key: "part", label: t("치수 부품"), hint: t("숫자를 넣으면 바로 — 털이판 · 상자 · 받침"), icon: <Ruler size={16} />, run: pick(() => onPrefill(PREFILL.part())) });
  }
  if (enabled?.has("genvideo")) {
    items.push({ key: "video", label: t("짧은 영상"), hint: t("콘티 → 컷 시안 → 고른 것만 본판"), icon: <Clapperboard size={16} />, run: pick(() => onPrefill(PREFILL.video())) });
  }

  return (
    <div className="permission-picker plus-menu" ref={box}>
      <button
        type="button"
        className="attach-button"
        onClick={() => setOpen((v) => !v)}
        disabled={disabled}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("더하기 — 파일 · 그림 · 3D")}
        title={t("파일 첨부 · 그림 만들기 · 켜진 팩")}
      ><Plus size={17} /></button>
      {open && (
        <div className="permission-popover plus-popover" role="menu">
          {items.map((item) => (
            <button key={item.key} type="button" role="menuitem" className="plus-item" onClick={item.run} disabled={item.disabled}>
              <span className="plus-icon">{item.icon}</span>
              <span className="plus-text"><b>{item.label}</b><small>{item.hint}</small></span>
            </button>
          ))}
        </div>
      )}
      {imageCard && client && (
        <div className="permission-popover plus-popover plus-image-card" role="dialog" aria-label={t("그림 모델 받기")}>
          <GenImageModelsCard client={client} onReady={() => { setImageCard(false); openImage(); }} onClose={() => setImageCard(false)} />
        </div>
      )}
    </div>
  );
}
