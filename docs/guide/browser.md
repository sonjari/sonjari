# Your own browser

**English** · [한국어](browser.ko.md)

Sonjari works in a Chrome profile on your PC — with the logins you made there. You can watch every page it opens and step
in at any time.

```mermaid
flowchart LR
    Y["Your request"] --> S["Sonjari"]
    S -->|"opens, clicks, types, reads"| C["Sonjari's Chrome<br/>(your logins)"]
    C -->|"what is on the page"| S
    S -->|"live: page and progress"| W["'Sonjari's computer'<br/>in the app"]
    W -->|"add a note mid-task"| S
    C -->|"login · CAPTCHA · payment"| H["Stops and hands the screen to you"]
    S --> R["Answer + file<br/>with the pages it read"]
```

## What you see

- **"Sonjari's computer"** shows the page it is on and how much of the request is done. Add a note mid-task to change
  direction.
- Every run leaves its steps, the pages it read and where each value came from.

## Where it stops

- **Login, CAPTCHA, payment details:** it stops and hands the screen to you. A page whose text
  is fully readable is not treated as blocked just because a CAPTCHA box sits underneath it.
- **Irreversible actions** — sending, publishing, paying, deleting — wait for an approval card in the app.
- It can take a booking up to the pay button. You press it.

## Checks along the way

These are rule checks in the code, not a promise that every run is right.

- **"Don't press …" is enforced.** If your request says not to press something (for example "don't add it to the cart"),
  a click or Enter on that target is refused, not just discouraged.
- **Form conditions are compared before a search is sent.** Round trip or one way, dates, class, sort order: if what the
  form has selected differs from what you asked, the first press is held and Sonjari is told what differs. Pressing again
  with the same state goes ahead.
- **The answer is checked against the steps.** A claim about conditions that the submitted form contradicts is caught,
  and if a column you asked for is still empty at the end, it reads only for that column before writing the file.
- **The receipt says what it could not back up** — numbers no tool returned, and what was left unfinished.

## Where it struggles

Autocomplete boxes, date pickers and cookie overlays are where it breaks most often. Reading pages and writing a file is
the part that works. Numbers: [What we measured](measurements.md).

If Chrome is not installed, it uses Edge.
