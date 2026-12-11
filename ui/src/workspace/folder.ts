/**
 * 「폴더」 칸의 판정 — 화면 없이 검사할 수 있게 여기 모은다 (12-07 · `src/alture_jarvis/file_browser.py` 의 짝).
 *
 * 화면이 하는 일은 그리는 것뿐이다: 어느 항목을 어떤 이름표로 보일지 · 전후 비교를 어떻게 줄 맞출지 ·
 * 크기를 어떻게 적을지는 여기서 정한다.
 */
import { t } from "../i18n";

export interface FolderItem {
  name: string;
  /** 프로젝트 폴더 기준 상대 경로(`/` 구분). */
  path: string;
  type: "dir" | "file";
  size: number | null;
  modified: number | null;
  noisy: boolean;
  secret: boolean;
  change: "modified" | "new" | null;
  /** 폴더 안에 이번 판에 바뀐 것이 있다. */
  has_change?: boolean;
  /** `link_outside` = 링크가 프로젝트 폴더 밖을 가리켜 열지 않는다. */
  blocked: string | null;
}

export interface FolderListing {
  root: string;
  path: string;
  items: FolderItem[];
  count: number;
  total: number;
  truncated: boolean;
  limit: number;
}

export type PreviewKind = "markdown" | "code" | "text" | "image" | "document" | "secret" | "none";

export interface FilePreview {
  root: string;
  path: string;
  name: string;
  size: number;
  modified: number;
  kind: PreviewKind;
  reason: string;
  language: string;
  content: string;
  truncated: boolean;
  secrets_hidden: number;
  change: "modified" | "new" | null;
  before: string | null;
  has_before: boolean;
  mime?: string;
  data_base64?: string;
}

/** 파일 크기를 사람 말로. */
export function sizeLabel(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "";
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)}KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)}MB`;
}

/** 얼마 전에 바뀌었나. 분 단위까지만 말한다. */
export function changedAgo(modifiedSec: number | null | undefined, nowMs: number): string {
  if (!modifiedSec) return "";
  const minutes = Math.max(0, Math.floor((nowMs - modifiedSec * 1000) / 60_000));
  if (minutes < 1) return t("방금 바뀜");
  if (minutes < 60) return t("{0}분 전 바뀜", minutes);
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? t("{0}시간 전 바뀜", hours) : "";
}

/** 이름 거르기 — 대소문자를 가리지 않는다. 비었으면 모두 통과. */
export function nameMatches(name: string, filter: string): boolean {
  const needle = filter.trim().toLowerCase();
  return !needle || name.toLowerCase().includes(needle);
}

/** `?낱말` 로 시작하면 「파일 안 찾기」다 — 이번 판은 이름 거르기뿐이라 안내만 한다. */
export function isContentSearch(filter: string): boolean {
  return filter.trim().startsWith("?");
}

/** 행 앞에 붙일 짧은 글자(코드 파일은 확장자, 나머지는 빈 글자). */
export function extLabel(name: string): string {
  const dot = name.lastIndexOf(".");
  if (dot <= 0) return "";
  const ext = name.slice(dot + 1).toLowerCase();
  // 세 글자 안에 들어가는 코드 확장자만 — 「tom」 처럼 잘린 글자는 오히려 헷갈린다. 나머지는 문서 아이콘.
  return /^(py|ts|tsx|js|jsx|rs|go|c|h|cpp|cs|rb|php|sql|sh|ps1|css|yml|ini|xml)$/.test(ext) ? ext : "";
}

// ── 전후 비교 ────────────────────────────────────────────────────────────────

export type DiffKind = "same" | "del" | "add" | "mod";

export interface DiffRow {
  kind: DiffKind;
  left: { n: number; text: string } | null;
  right: { n: number; text: string } | null;
}

/** LCS 표 크기 상한. 넘으면 가운데를 통째로 「바뀜」으로 본다(브라우저가 멈추지 않게). */
const LCS_CELLS = 2_500_000;

function splitLines(text: string): string[] {
  if (!text) return [];
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  if (lines.length && lines[lines.length - 1] === "") lines.pop();
  return lines;
}

/**
 * 줄 단위 전후 비교. 같은 줄은 양쪽에 나란히, 지운 줄은 왼쪽만, 더한 줄은 오른쪽만 두고
 * 붙어 있는 「지움 + 더함」은 한 행으로 짝지어(`mod`) 줄이 맞게 한다.
 */
export function diffLines(beforeText: string, afterText: string): DiffRow[] {
  const a = splitLines(beforeText);
  const b = splitLines(afterText);
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head += 1;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail += 1;
  const midA = a.slice(head, a.length - tail);
  const midB = b.slice(head, b.length - tail);

  const ops: Array<{ op: "same" | "del" | "add"; text: string }> = [];
  if (midA.length * midB.length > LCS_CELLS) {
    midA.forEach((text) => ops.push({ op: "del", text }));
    midB.forEach((text) => ops.push({ op: "add", text }));
  } else {
    const cols = midB.length + 1;
    const table = new Uint32Array((midA.length + 1) * cols);
    for (let i = midA.length - 1; i >= 0; i -= 1) {
      for (let j = midB.length - 1; j >= 0; j -= 1) {
        table[i * cols + j] = midA[i] === midB[j]
          ? table[(i + 1) * cols + j + 1] + 1
          : Math.max(table[(i + 1) * cols + j], table[i * cols + j + 1]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < midA.length || j < midB.length) {
      if (i < midA.length && j < midB.length && midA[i] === midB[j]) {
        ops.push({ op: "same", text: midA[i] }); i += 1; j += 1;
      } else if (j < midB.length && (i === midA.length || table[i * cols + j + 1] >= table[(i + 1) * cols + j])) {
        ops.push({ op: "add", text: midB[j] }); j += 1;
      } else {
        ops.push({ op: "del", text: midA[i] }); i += 1;
      }
    }
  }

  const rows: DiffRow[] = [];
  let leftN = 1;
  let rightN = 1;
  for (let k = 0; k < head; k += 1) {
    rows.push({ kind: "same", left: { n: leftN++, text: a[k] }, right: { n: rightN++, text: a[k] } });
  }
  for (let k = 0; k < ops.length;) {
    if (ops[k].op === "same") {
      rows.push({ kind: "same", left: { n: leftN++, text: ops[k].text }, right: { n: rightN++, text: ops[k].text } });
      k += 1;
      continue;
    }
    const dels: string[] = [];
    const adds: string[] = [];
    while (k < ops.length && ops[k].op !== "same") {
      (ops[k].op === "del" ? dels : adds).push(ops[k].text);
      k += 1;
    }
    for (let m = 0; m < Math.max(dels.length, adds.length); m += 1) {
      const left = m < dels.length ? { n: leftN++, text: dels[m] } : null;
      const right = m < adds.length ? { n: rightN++, text: adds[m] } : null;
      rows.push({ kind: left && right ? "mod" : left ? "del" : "add", left, right });
    }
  }
  for (let k = a.length - tail; k < a.length; k += 1) {
    rows.push({ kind: "same", left: { n: leftN++, text: a[k] }, right: { n: rightN++, text: a[k] } });
  }
  return rows;
}

/** 바뀐 줄 수(짝지은 행은 한 줄로 센다). */
export function changedLineCount(rows: DiffRow[]): number {
  return rows.filter((row) => row.kind !== "same").length;
}

export type DiffView = Array<DiffRow | { gap: number }>;

/** 「바뀐 곳만」 — 바뀐 행 앞뒤 `context` 줄만 남기고 나머지는 「N줄 건너뜀」으로 접는다. */
export function changedOnly(rows: DiffRow[], context = 2): DiffView {
  const keep = new Array<boolean>(rows.length).fill(false);
  rows.forEach((row, index) => {
    if (row.kind === "same") return;
    for (let k = Math.max(0, index - context); k <= Math.min(rows.length - 1, index + context); k += 1) keep[k] = true;
  });
  const view: DiffView = [];
  let skipped = 0;
  rows.forEach((row, index) => {
    if (keep[index]) {
      if (skipped) { view.push({ gap: skipped }); skipped = 0; }
      view.push(row);
    } else {
      skipped += 1;
    }
  });
  if (skipped) view.push({ gap: skipped });
  return view;
}
