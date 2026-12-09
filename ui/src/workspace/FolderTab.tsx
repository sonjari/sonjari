/**
 * **폴더 칸** — 프로젝트 폴더 안을 사람이 둘러본다 (12-07 · 설계 `설계_파일칸_실행단추_2026-12-07.ko.md`).
 *
 * 읽기만 한다. 고치는 일은 손자리가 하고, 사람이 고치려면 「편집기로 열기」로 나간다.
 *
 * - 왼쪽 나무: 폴더는 눌러서 연다(그때 한 층만 읽는다). 잡음 폴더(`.git` · `node_modules` …)는 흐리게.
 *   이번 판에 손자리가 고친 파일은 「고침」, 새로 만든 파일은 「새로」.
 * - 오른쪽 미리보기: 글은 문서 모양 · 코드는 색칠 + 줄 번호 · 그림 · 문서는 본문 글.
 *   「고침」 파일은 판 시작 사본이 있을 때만 고치기 전/후를 나란히 — 사본이 없으면 지금 내용만 보이고 그렇다고 말한다.
 * - 비밀이 든 파일(`.env` · 키)은 이름만 보인다.
 */
import { t } from "../i18n";
import { ChevronDown, ChevronRight, ExternalLink, FileText, Folder, FolderOpen, Lock, Search } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { JarvisClient } from "../backend";
import { MarkdownView } from "../MarkdownView";
import { tokenize, tokenizeLine } from "./codeHighlight";
import {
  changedAgo, changedLineCount, changedOnly, diffLines, extLabel, isContentSearch, nameMatches, sizeLabel,
  type DiffRow, type DiffView, type FilePreview, type FolderItem, type FolderListing,
} from "./folder";

/** 거절 코드 → 사람 말. 모르는 것은 그대로 보이지 않고 일반 문장으로. */
function problemLine(error: unknown): string {
  const code = error instanceof Error ? error.message : String(error);
  if (code.includes("root_not_allowed")) return t("이 폴더는 손자리가 읽도록 허락된 곳이 아니라 보여 드릴 수 없습니다.");
  if (code.includes("root_not_found")) return t("프로젝트 폴더를 찾지 못했습니다. 이동하거나 지워졌을 수 있습니다.");
  if (code.includes("path_outside_root")) return t("프로젝트 폴더 밖은 열지 않습니다.");
  if (code.includes("path_not_found")) return t("이 항목이 사라졌습니다.");
  return t("폴더 내용을 읽지 못했습니다.");
}

const LOADING = "…";

export function FolderTab(props: {
  client: JarvisClient | null;
  /** 프로젝트 폴더(절대 경로). */
  root: string;
  /** 이 판 — 있으면 고침 · 새로 표시가 붙는다. */
  jobId?: string;
  /** 바뀌면 열어 둔 폴더 · 미리보기를 다시 읽는다(걸음이 늘 때마다). */
  refreshKey?: number;
}) {
  const { client, root } = props;
  const jobId = props.jobId ?? "";
  const [listings, setListings] = useState<Record<string, FolderListing>>({});
  const [expanded, setExpanded] = useState<string[]>([]);
  const [listError, setListError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [preview, setPreview] = useState<FilePreview | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [filter, setFilter] = useState("");
  const [diffMode, setDiffMode] = useState<"changed" | "all">("changed");
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  // 프로젝트 폴더 · 판이 바뀌면 처음부터.
  useEffect(() => {
    setListings({}); setExpanded([]); setSelected(null); setPreview(null); setListError(""); setPreviewError("");
  }, [root, jobId]);

  const load = useCallback(async (path: string) => {
    if (!client) return;
    try {
      const next = await client.listFiles(root, path, jobId);
      if (!alive.current) return;
      setListings((current) => ({ ...current, [path]: next }));
      if (path === "") setListError("");
    } catch (error) {
      if (!alive.current) return;
      if (path === "") setListError(problemLine(error));
    }
  }, [client, root, jobId]);

  // 뿌리 + 열어 둔 폴더를 읽는다. 걸음이 늘 때마다 다시 읽어 「고침」이 바로 뜬다(읽던 자리는 그대로 둔다).
  useEffect(() => {
    if (!root) return;
    void load("");
    expanded.forEach((path) => void load(path));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [root, jobId, props.refreshKey, load]);

  // 다른 파일을 고르면 앞 파일의 내용을 먼저 치운다(새 이름 밑에 옛 내용이 잠깐 보이지 않게).
  useEffect(() => { setPreview(null); setPreviewError(""); }, [selected]);

  useEffect(() => {
    if (!client || !selected) { setPreview(null); setPreviewError(""); return; }
    let live = true;
    void client.previewFile(root, selected, jobId).then((next) => {
      if (live) { setPreview(next); setPreviewError(""); }
    }).catch((error) => {
      if (live) { setPreview(null); setPreviewError(problemLine(error)); }
    });
    return () => { live = false; };
  }, [client, root, jobId, selected, props.refreshKey]);

  const toggle = (item: FolderItem) => {
    if (expanded.includes(item.path)) {
      setExpanded((current) => current.filter((path) => path !== item.path));
      return;
    }
    setExpanded((current) => [...current, item.path]);
    if (!listings[item.path]) void load(item.path);
  };

  const content = isContentSearch(filter);
  const naming = !content && filter.trim().length > 0;
  const flat = useMemo(() => {
    if (!naming) return [] as FolderItem[];
    return Object.values(listings).flatMap((listing) => listing.items).filter((item) => nameMatches(item.name, filter));
  }, [listings, filter, naming]);

  const rootName = root.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? root;
  const top = listings[""];

  if (!root) {
    return (
      <div className="fold fold-empty">
        <strong>{t("프로젝트 폴더를 정하면 여기에 파일이 보입니다")}</strong>
        <p>{t("왼쪽 위에서 폴더를 고르면 그 안의 파일을 둘러볼 수 있습니다. 보기만 하고 고치지는 않습니다.")}</p>
      </div>
    );
  }

  return (
    <div className="fold">
      <div className="fold-grid">
      <div className="fold-tree">
        <label className="fold-search">
          <Search size={13} aria-hidden />
          <input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder={t("필터 또는 ?로 파일 내 검색")}
            aria-label={t("파일 이름 거르기")}
            spellCheck={false}
          />
        </label>
        {content && (
          <p className="fold-note" role="status">{t("파일 안 찾기는 다음 판에서 열립니다. 지금은 이름만 거릅니다.")}</p>
        )}
        <p className="fold-root" title={root}>{rootName}</p>
        {listError ? (
          <p className="fold-note fold-bad" role="alert">{listError}</p>
        ) : !top ? (
          <p className="fold-note">{LOADING}</p>
        ) : naming ? (
          flat.length === 0
            ? <p className="fold-note">{t("이름이 맞는 파일이 없습니다. 열어 둔 폴더 안에서만 거릅니다.")}</p>
            : <ul role="tree" className="fold-list">{flat.map((item) => (
              <li key={item.path} role="none">
                <Row item={item} depth={0} showPath open={expanded.includes(item.path)} selected={selected === item.path}
                  onFolder={() => toggle(item)} onFile={() => setSelected(item.path)} />
              </li>
            ))}</ul>
        ) : (
          <ul role="tree" className="fold-list">
            <Level path="" depth={0} listings={listings} expanded={expanded} selected={selected}
              onFolder={toggle} onFile={(item) => setSelected(item.path)} />
          </ul>
        )}
        {top?.truncated && (
          <p className="fold-note" role="status">
            {t("처음 {0}개만 보입니다. 위 칸으로 이름을 좁혀 보세요.", top.limit.toLocaleString())}
          </p>
        )}
      </div>
      <div className="fold-view">
        <Preview client={client} root={root} preview={preview} error={previewError} chosen={selected}
          diffMode={diffMode} onDiffMode={setDiffMode} />
      </div>
      </div>
    </div>
  );
}

function Level(props: {
  path: string; depth: number; listings: Record<string, FolderListing>; expanded: string[]; selected: string | null;
  onFolder: (item: FolderItem) => void; onFile: (item: FolderItem) => void;
}) {
  const listing = props.listings[props.path];
  if (!listing) return <li className="fold-note" role="none">{LOADING}</li>;
  return (
    <>
      {listing.items.map((item) => {
        const open = item.type === "dir" && props.expanded.includes(item.path);
        return (
          <li key={item.path || item.name} role="none">
            <Row item={item} depth={props.depth} open={open} selected={props.selected === item.path}
              onFolder={() => props.onFolder(item)} onFile={() => props.onFile(item)} />
            {open && (
              <ul role="group" className="fold-list">
                <Level {...props} path={item.path} depth={props.depth + 1} />
              </ul>
            )}
          </li>
        );
      })}
      {listing.truncated && props.path !== "" && (
        <li className="fold-note" role="none">{t("처음 {0}개만 보입니다.", listing.limit.toLocaleString())}</li>
      )}
    </>
  );
}

function Row(props: {
  item: FolderItem; depth: number; open: boolean; selected: boolean; showPath?: boolean;
  onFolder: () => void; onFile: () => void;
}) {
  const { item } = props;
  const dir = item.type === "dir";
  const blocked = item.blocked === "link_outside";
  const badge = blocked
    ? { cls: "fold-lock", text: t("링크 · 밖을 가리킴") }
    : item.secret
      ? { cls: "fold-lock", text: t("비밀 · 안 보임") }
      : item.change === "new"
        ? { cls: "fold-new", text: t("새로") }
        : item.change === "modified"
          ? { cls: "fold-mod", text: t("고침") }
          : dir && item.has_change && !props.open
            ? { cls: "fold-mod fold-dot", text: t("바뀐 것 있음") }
            : null;
  const ext = dir ? "" : extLabel(item.name);
  return (
    <button
      type="button"
      role="treeitem"
      aria-level={props.depth + 1}
      aria-expanded={dir ? props.open : undefined}
      aria-selected={props.selected}
      disabled={blocked}
      title={blocked ? t("이 링크는 프로젝트 폴더 밖을 가리켜 열지 않습니다.") : item.path}
      className={`fold-row${props.selected ? " sel" : ""}${item.noisy || item.secret || blocked ? " dim" : ""}`}
      style={{ paddingLeft: 6 + props.depth * 16 }}
      onClick={dir ? props.onFolder : props.onFile}
    >
      <span className="fold-chev" aria-hidden>
        {dir ? (props.open ? <ChevronDown size={11} /> : <ChevronRight size={11} />) : null}
      </span>
      <span className="fold-ic" aria-hidden>
        {item.secret ? <Lock size={12} /> : dir ? (props.open ? <FolderOpen size={13} /> : <Folder size={13} />)
          : ext ? <em>{ext}</em> : <FileText size={13} />}
      </span>
      <span className="fold-name">{item.name}</span>
      {props.showPath && item.path !== item.name && <small className="fold-where">{item.path}</small>}
      {badge && <span className={`fold-badge ${badge.cls}`}>{badge.text}</span>}
    </button>
  );
}

function Preview(props: {
  client: JarvisClient | null; root: string; preview: FilePreview | null; error: string; chosen: string | null;
  diffMode: "changed" | "all"; onDiffMode: (mode: "changed" | "all") => void;
}) {
  const { preview } = props;
  const [openError, setOpenError] = useState("");
  useEffect(() => setOpenError(""), [props.chosen]);

  const rows = useMemo<DiffRow[]>(
    () => (preview?.has_before && preview.before !== null ? diffLines(preview.before, preview.content) : []),
    [preview],
  );

  if (props.error) return <div className="fold-pane-empty"><p className="fold-bad" role="alert">{props.error}</p></div>;
  if (!props.chosen) {
    return (
      <div className="fold-pane-empty">
        <strong>{t("왼쪽에서 파일을 누르면 여기에 보입니다")}</strong>
        <p>{t("고침 · 새로 표시는 이번 판에 손자리가 만진 파일입니다.")}</p>
      </div>
    );
  }
  if (!preview) return <div className="fold-pane-empty"><p>{LOADING}</p></div>;

  const open = async (reveal: boolean) => {
    try {
      const done = await props.client?.openFileOnPc(props.root, preview.path, reveal);
      setOpenError(done && !done.ok ? t("이 PC에서 열지 못했습니다.") : "");
    } catch {
      setOpenError(t("이 PC에서 열지 못했습니다."));
    }
  };
  const showDiff = preview.change === "modified" && preview.has_before && rows.length > 0;
  const changed = changedLineCount(rows);
  const ago = changedAgo(preview.modified, Date.now());
  const meta = [sizeLabel(preview.size), preview.change && ago ? ago : ""].filter(Boolean).join(" · ");

  return (
    <>
      <div className="fold-head">
        <b title={preview.path}>{preview.path}</b>
        <span className="fold-meta">{showDiff ? t("줄 {0}개 바뀜", changed) : meta}</span>
        {showDiff && (
          <div className="fold-seg" role="group" aria-label={t("비교 범위")}>
            <button type="button" aria-pressed={props.diffMode === "changed"} className={props.diffMode === "changed" ? "on" : ""}
              onClick={() => props.onDiffMode("changed")}>{t("바뀐 곳만")}</button>
            <button type="button" aria-pressed={props.diffMode === "all"} className={props.diffMode === "all" ? "on" : ""}
              onClick={() => props.onDiffMode("all")}>{t("전체")}</button>
          </div>
        )}
        <span className="fold-spacer" />
        <button type="button" className="fold-btn" onClick={() => void open(false)} disabled={preview.kind === "secret"}>
          <ExternalLink size={12} aria-hidden /> {t("편집기로 열기")}
        </button>
        <button type="button" className="fold-btn" onClick={() => void open(true)} disabled={preview.kind === "secret"}>{t("폴더에서 보기")}</button>
      </div>
      {openError && <p className="fold-note fold-bad" role="alert">{openError}</p>}
      {preview.change === "modified" && !showDiff && preview.kind !== "secret" && preview.kind !== "none" && (
        <p className="fold-note" role="status">
          {t("손자리가 고친 파일입니다. 고치기 전 사본이 없어 지금 내용만 보여 드립니다.")}
        </p>
      )}
      {preview.truncated && preview.kind !== "none" && (
        <p className="fold-note" role="status">{t("앞부분만 보입니다. 전체는 편집기로 여세요.")}</p>
      )}
      {preview.secrets_hidden > 0 && (
        <p className="fold-note" role="status">{t("비밀 값 {0}곳을 가렸습니다.", preview.secrets_hidden)}</p>
      )}
      <div className="fold-body">
        <Body preview={preview} diff={showDiff ? (props.diffMode === "changed" ? changedOnly(rows) : rows) : null} />
      </div>
    </>
  );
}

function Body({ preview, diff }: { preview: FilePreview; diff: DiffView | null }) {
  if (preview.kind === "secret") {
    return (
      <div className="fold-pane-empty">
        <Lock size={18} aria-hidden />
        <strong>{t("비밀이 든 파일이라 미리보기를 하지 않습니다")}</strong>
        <p>{t("비밀번호나 키가 들어 있을 수 있어 내용을 읽지 않습니다. 필요하면 편집기에서 직접 여세요.")}</p>
      </div>
    );
  }
  if (preview.kind === "none") {
    const why: Record<string, string> = {
      too_large: t("1MB가 넘는 파일은 미리보기를 하지 않습니다."),
      binary: t("글이 아닌 파일이라 미리보기가 없습니다."),
      hwp_unsupported: t("옛 한글(.hwp) 파일은 미리보기를 하지 않습니다."),
    };
    return (
      <div className="fold-pane-empty">
        <strong>{t("미리보기 없음")}</strong>
        <p>{why[preview.reason] ?? t("이 파일은 미리보기를 하지 않습니다.")} {t("편집기로 열어 보세요.")}</p>
      </div>
    );
  }
  if (preview.kind === "image") {
    return <div className="fold-image"><img src={`data:${preview.mime};base64,${preview.data_base64}`} alt={preview.name} /></div>;
  }
  if (diff) return <DiffBody view={diff} language={preview.language} />;
  if (preview.kind === "markdown") return <MarkdownView className="fold-md">{preview.content}</MarkdownView>;
  if (preview.kind === "document") return <pre className="fold-doc">{preview.content || t("본문이 비어 있습니다")}</pre>;
  const lines = tokenize(preview.content, preview.language);
  return (
    <div className="obs-code-wrap fold-code">
      <pre className="obs-code">
        {lines.map((tokens, index) => (
          <div key={index}>
            <i>{index + 1}</i>
            <span>{tokens.map((token, at) => <em key={at} className={`t-${token.kind}`}>{token.text}</em>)}</span>
          </div>
        ))}
      </pre>
    </div>
  );
}

function DiffBody({ view, language }: { view: DiffView; language: string }) {
  const cell = (side: { n: number; text: string } | null, tone: string) => (
    <div className={`fold-cell ${tone}`}>
      <i>{side?.n ?? ""}</i>
      <span>{side ? tokenizeLine(side.text, language).map((token, at) => <em key={at} className={`t-${token.kind}`}>{token.text}</em>) : null}</span>
    </div>
  );
  return (
    <div className="fold-diff" role="table" aria-label={t("고치기 전과 고친 뒤")}>
      <div className="fold-diff-cap" role="row">
        <span role="columnheader">{t("고치기 전")}</span>
        <span role="columnheader">{t("고친 뒤")}</span>
      </div>
      {view.map((row, index) => "gap" in row ? (
        <div key={`gap-${index}`} className="fold-gap" role="row">{t("{0}줄 건너뜀", row.gap)}</div>
      ) : (
        <div key={index} className={`fold-diff-row ${row.kind}`} role="row">
          {cell(row.left, row.kind === "del" || row.kind === "mod" ? "del" : "")}
          {cell(row.right, row.kind === "add" || row.kind === "mod" ? "add" : "")}
        </div>
      ))}
    </div>
  );
}
