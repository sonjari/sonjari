import { useEffect, useRef, useState } from "react";
import type { JarvisClient } from "../backend";
import { windowInFront } from "../notify";
import type { WorkspaceMode } from "../types";

type Kind = "tool" | "answer";
type Send = { mode: WorkspaceMode; sequence: number; began: number; seen: Set<Kind> };
type Sample = {mode: WorkspaceMode; sequence: number; job: string; kind: Kind; elapsed: number};

export function useModePreparation(client: JarvisClient | null, mode: WorkspaceMode, session: string,
                                   folder: string, enabled: boolean) {
  const tab = useRef("");
  const epoch = useRef(0);
  const submitted = useRef(false);
  const sends = useRef(new Map<string, Send>());
  const pending = useRef(new Map<string, Sample>());
  const deliver = useRef<() => void>(() => {});
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState("");
  useEffect(() => {
    const seq = ++epoch.current;
    submitted.current = false;
    setState("");
    if (!enabled || !client || !session) return;
    if (!tab.current) tab.current = crypto.randomUUID();
    let timer = 0;
    let closed = false;
    let failures = 0;
    let until = 0;
    let inFlight = false;
    let finished = false;
    let recheck = false;
    const focused = () => document.visibilityState === "visible" && document.hasFocus();
    const eligible = () => !closed && !submitted.current && !finished && focused();
    const poll = () => {
      timer = window.setTimeout(() => { timer = 0; void ask(); }, 1500);
    };
    const ask = async () => {
      if (!eligible() || inFlight) return;
      inFlight = true;
      try {
        // The native workspace may still report a visible document while minimized or behind another window.
        if (!await windowInFront().catch(() => false) || !eligible()) return;
        if (!until) until = performance.now() + 120000;
        const res = await client.prepareMode(mode, tab.current, seq, session);
        if (!eligible()) return;
        failures = 0;
        if (res.state === "ready") {
          finished = true;
          setState("ready");
          timer = window.setTimeout(() => setState(""), 2500);
        } else if (["accepted", "queued", "preparing"].includes(res.state) && performance.now() < until) {
          setState("preparing");
          poll();
        } else {
          finished = true;
          setState("");
        }
      } catch {
        if (!eligible()) return;
        setState("");
        if (++failures <= 2 && performance.now() < until) poll();
        else finished = true;
      } finally {
        inFlight = false;
        if (recheck) {
          recheck = false;
          if (!timer && eligible()) void ask();
        }
      }
    };
    const pause = () => {
      window.clearTimeout(timer);
      timer = 0;
      setState("");
    };
    const activate = () => {
      if (!focused()) { pause(); return; }
      if (inFlight) recheck = true;
      else if (!timer) void ask();
    };
    window.addEventListener("focus", activate);
    window.addEventListener("blur", pause);
    document.addEventListener("visibilitychange", activate);
    activate();
    return () => {
      closed = true;
      window.clearTimeout(timer);
      window.removeEventListener("focus", activate);
      window.removeEventListener("blur", pause);
      document.removeEventListener("visibilitychange", activate);
    };
  }, [client, mode, session, folder, enabled]);

  useEffect(() => {
    if (!client) return;
    const attempts = new Map<string, number>();
    const inFlight = new Set<string>();
    const timers = new Set<number>();
    let closed = false;
    const flush = () => {
      for (const [key, sample] of pending.current) {
        const count = attempts.get(key) || 0;
        if (inFlight.has(key) || count >= 3) continue;
        attempts.set(key, count + 1);
        inFlight.add(key);
        void client.firstVisible(sample.mode, tab.current, sample.sequence, sample.job, sample.kind, sample.elapsed)
          .then(() => { pending.current.delete(key); attempts.delete(key); inFlight.delete(key); })
          .catch(() => {
            if (closed) return;
            const handle = window.setTimeout(() => { timers.delete(handle); inFlight.delete(key); flush(); },
                                             750 * (count + 1));
            timers.add(handle);
          });
      }
    };
    const online = () => { attempts.clear(); flush(); };
    deliver.current = flush;
    flush();
    window.addEventListener("online", online);
    return () => {
      closed = true;
      timers.forEach(handle => window.clearTimeout(handle));
      window.removeEventListener("online", online);
      deliver.current = () => {};
    };
  }, [client]);

  useEffect(() => {
    if (!client || !sends.current.size || typeof IntersectionObserver === "undefined") return;
    const marked = "[data-turn-render][data-turn-kind]";
    const observed = new Set<HTMLElement>();
    const visible = new Set<HTMLElement>();
    const frames = new Map<HTMLElement, number>();
    const schedule = (el: HTMLElement) => {
      if (!visible.has(el) || frames.has(el) || document.visibilityState !== "visible") return;
      const orig = sends.current.get(el.dataset.turnRender || "");
      if (!orig || orig.seen.has(el.dataset.turnKind as Kind)) return;
      const handle = requestAnimationFrame(() => {
        frames.delete(el);
        // React can recycle the same element for a later turn before this frame paints.
        const job = el.dataset.turnRender || "";
        const kind = el.dataset.turnKind;
        const send = sends.current.get(job);
        if (!send || (kind !== "tool" && kind !== "answer") || send.seen.has(kind) || !visible.has(el)
            || !el.isConnected || document.visibilityState !== "visible" || !el.textContent?.trim()) return;
        send.seen.add(kind);
        if (pending.current.size >= 64) pending.current.delete(pending.current.keys().next().value!);
        pending.current.set(job + ":" + kind, {job, kind, mode: send.mode, sequence: send.sequence,
                                              elapsed: Math.round(performance.now() - send.began)});
        deliver.current();
        if (send.seen.size === 2) sends.current.delete(job);
      });
      frames.set(el, handle);
    };
    const observer = new IntersectionObserver(entries => {
      for (const {target, isIntersecting} of entries) {
        const el = target as HTMLElement;
        if (isIntersecting) { visible.add(el); schedule(el); }
        else visible.delete(el);
      }
    });
    const watch = (el: HTMLElement) => {
      if (sends.current.has(el.dataset.turnRender || "") && !observed.has(el)) {
        observed.add(el); observer.observe(el);
      }
      schedule(el);
    };
    const scan = (root: HTMLElement) => {
      if (root.matches(marked)) watch(root);
      root.querySelectorAll<HTMLElement>(marked).forEach(watch);
    };
    scan(document.body);
    const mutations = new MutationObserver(changes => {
      for (const el of observed) if (!el.isConnected) {
        observer.unobserve(el); observed.delete(el); visible.delete(el);
      }
      for (const change of changes) {
        const target = change.target instanceof HTMLElement ? change.target : change.target.parentElement;
        const markedParent = target?.closest<HTMLElement>(marked);
        if (markedParent) watch(markedParent);
        else for (const child of change.addedNodes) if (child instanceof HTMLElement) scan(child);
      }
    });
    mutations.observe(document.body, { childList: true, subtree: true, attributes: true, characterData: true,
      attributeFilter: ["data-turn-render", "data-turn-kind"] });
    const onVisible = () => { observer.disconnect(); observed.clear(); visible.clear(); scan(document.body); };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      mutations.disconnect(); observer.disconnect(); frames.forEach(handle => cancelAnimationFrame(handle));
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [client, revision]);

  function sending(began: number) {
    submitted.current = true;
    setState("");
    const sequence = epoch.current;
    return (job: string) => {
      if (!enabled || !tab.current || !sequence) return;
      for (const [id, row] of sends.current) if (began - row.began > 3600000) sends.current.delete(id);
      if (sends.current.size >= 32) sends.current.delete(sends.current.keys().next().value!);
      sends.current.set(job, {mode, sequence, began, seen: new Set()});
      setRevision(n => n + 1);
    };
  }
  return {state, sending};
}
