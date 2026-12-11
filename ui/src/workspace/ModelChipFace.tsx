/**
 * 모델 칩의 「얼굴」 — 앞의 표시 + 이름. **일하는 곳이 바뀔 때만**(내 PC ↔ 클라우드 ↔ Claude Agent) 살짝 바뀐다 (2026-12-07 대표 「연출」).
 *
 * 바뀌는 순간: 옛 얼굴이 위로 0.26초 사라지고 새 얼굴이 아래에서 0.3초 올라온다. 칩 너비도 같이 부드럽게 맞춘다.
 * 통통 튀지 않는다(이징은 토큰 `--ease`). 움직임 줄이기를 켠 사람에게는 그냥 바뀐다.
 * `faceKey` 는 「어디서 도나」만 담는다 — 같은 내 PC 모델 이름이 늦게 읽히는 것은 연출 대상이 아니다.
 */
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

// 새 얼굴이 60ms 늦게 시작해 300ms 걸린다(modelChipFace.css) — 끝나면 옛 얼굴을 치운다. 합계 360ms + 여유.
const SWAP_MS = 380;

function calm(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function ModelChipFace({ faceKey, mark, text, tag }: { faceKey: string; mark: ReactNode; text: string; tag?: string }) {
  const box = useRef<HTMLSpanElement>(null);
  const last = useRef({ faceKey, mark, text, tag, width: 0 });
  const timer = useRef<number | null>(null);
  const [outgoing, setOutgoing] = useState<{ mark: ReactNode; text: string; tag?: string } | null>(null);
  const [width, setWidth] = useState<number | null>(null);
  const [entering, setEntering] = useState(false);

  useLayoutEffect(() => {
    const prev = last.current;
    const el = box.current;
    const natural = el ? el.scrollWidth : 0;
    if (prev.faceKey !== faceKey && !calm()) {
      setOutgoing({ mark: prev.mark, text: prev.text, tag: prev.tag });
      setEntering(true);
      if (prev.width > 0 && natural > 0 && prev.width !== natural) {
        // 옛 너비에서 시작해 새 너비로 — 한 프레임 뒤에 목표를 준다.
        setWidth(prev.width);
        window.requestAnimationFrame(() => window.requestAnimationFrame(() => setWidth(natural)));
      }
      // 타이머는 효과 정리에 묶지 않는다 — `mark` 는 매 그림마다 새 요소라 효과가 다시 돌고, 그때 정리가 타이머를 지우면 옛 얼굴이 남는다.
      if (timer.current) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => { setOutgoing(null); setEntering(false); setWidth(null); }, SWAP_MS);
    }
    last.current = { faceKey, mark, text, tag, width: natural };
  }, [faceKey, mark, text, tag]);

  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current); }, []);

  return (
    <span className="chip-face" ref={box} style={width != null ? { width } : undefined} data-swapping={outgoing ? "" : undefined}>
      <span className={`chip-face-now${entering ? " enter" : ""}`} key={faceKey}>
        {mark}
        <span className="chip-face-text">{text}</span>
        {tag && <em className="chip-face-tag">{tag}</em>}
      </span>
      {outgoing && (
        <span className="chip-face-old" aria-hidden>
          {outgoing.mark}
          <span className="chip-face-text">{outgoing.text}</span>
          {outgoing.tag && <em className="chip-face-tag">{outgoing.tag}</em>}
        </span>
      )}
    </span>
  );
}
