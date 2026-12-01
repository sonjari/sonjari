# Sonjari for Hermes

Hermes hands work that needs your real, logged-in Chrome or the files on this PC to Sonjari, a free, open-source
(Apache-2.0) local AI agent that runs on your own graphics card. Sonjari opens and reads the pages itself, and only the
answer, its sources and a short receipt come back to Hermes.

This folder is a thin Portable Agent Plugin: `plugin.json`, `mcp.json` and one skill (`sonjari-guide`) that tells
Hermes when to hand work over and how to treat the results.

## Install

1. Install the Sonjari app for Windows from the [Microsoft Store](https://apps.microsoft.com/detail/9N458V8HPTR2) and
   open it once. The plugin does not install it for you.
2. In Hermes (0.22.0 or newer):

   ```
   hermes plugins install sonjari/sonjari#hermes
   hermes plugins enable sonjari
   ```

Windows only for now. The Mac app does not yet put `sonjari-mcp` on PATH.

## What it does

- Works in your own logged-in Chrome, so sites behind a login work. It stops at login, CAPTCHA and payment screens and
  hands them to you.
- Page text stays on your PC. Hermes gets the answer and the source URLs, not the pages.
- Numbers that no tool returned are flagged, and when Sonjari could not check something it says so.
- Reads Word, Excel and Hangul (.hwp) files on this PC and makes new documents.
- Narrow coding jobs: given a repository and a check command, it works on a new branch and is done only when the
  command passes.

## Before you install

- The plugin holds no logic or credentials and downloads nothing. It starts the MCP server of the separately installed
  Sonjari app.
- The app keeps a background process running, drives your own logged-in Chrome, and reads and writes files on this PC.
- The app downloads local models through Ollama and updates itself through the Microsoft Store, outside Hermes.
- External web search calls a third party (Tavily, Exa or Brave) only after you add your own key. By default it searches
  in Chrome.
- Actions that can't be undone (sending, posting, paying, deleting) can't be called from Hermes by default
  (`JARVIS_MCP_MAX_RISK=L1`). They stay in the Sonjari window behind an approval card. The server is marked
  `trust: untrusted`, so Hermes asks before every write-capable tool call.
- No usage telemetry.

More: [Sonjari on GitHub](https://github.com/sonjari/sonjari) ·
[What leaves your PC](https://github.com/sonjari/sonjari/blob/main/docs/guide/privacy.md)
