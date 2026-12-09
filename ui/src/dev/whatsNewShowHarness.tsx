// 개발용 연습 화면 — 업데이트 「바뀐 것」 슬라이드의 쇼(WhatsNewShow)를 본체 없이 띄워 본다. 앱 빌드에는 안 들어간다.
// 글꼴은 이 PC 에서 도는 본체(127.0.0.1:8091)의 `/v1/slides/fonts/` 에서 받는다 — 본체가 꺼져 있으면 윈도우 글꼴로 그린다.
import ReactDOM from "react-dom/client";
import "../styles.css";
import "../workspace.css";
import type { WhatsNewSlide } from "../types";
import { WhatsNewDeck } from "../workspace/WhatsNewDeck";
import { setSlideFontBase } from "../workspace/slideFonts";
import { freezeBeats } from "../workspace/showKit";
import { setLang } from "../i18n";

// 12-07: `?version=0.4.63.0` 로 판을 고른다(없으면 0.4.36.0) · `?freeze=N` 은 장면을 N박자에 세운다 · `?at=N` 은 N번째 장부터.
const all = import.meta.glob("../../../src/alture_jarvis/whats_new/*.json", { eager: true, import: "default" }) as Record<string, Record<"ko" | "en", { slides: unknown[]; changes: string; tour: string }>>;
const query = new URLSearchParams(location.search);
const version = query.get("version") ?? "0.4.36.0";
const notes = Object.entries(all).find(([path]) => path.endsWith(`/${version}.json`))![1];
setSlideFontBase("http://127.0.0.1:8091");
const lang = query.get("lang") === "en" ? "en" : "ko";
const pack = notes[lang];
setLang(lang, false);   // 장면 안의 글(t)도 같은 언어로 — 다시 띄우지는 않는다
const start = Number(query.get("at") ?? 0);
if (query.get("freeze") !== null) freezeBeats(Number(query.get("freeze")));

function Harness() {
  return (
    <WhatsNewDeck key={start} version={version} slides={pack.slides as WhatsNewSlide[]} changes={pack.changes} tour={pack.tour}
      initialIndex={start}
      onLater={() => undefined} onDone={() => undefined} />
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(<Harness />);
