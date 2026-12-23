# Changelog

## 3.3.2

- Kit 2.9.1: hovering a button no longer makes it look pressed for a moment.

## 3.3.1

- Kit 2.9.0: the square and the icon in the header are the same size in all my widgets, and the name stands level with the status.

## 3.3.0

- Desktop notices, once per window and reset: the limit will run out before the reset (from 70% used), the limit is used up, the limit works again. Turn them off with `notify: false`.
- A shorter popup: the state stands on the caption's line, the legend opens with the details, no empty line under the reset time.
- Every text is drawn as plain text, whatever a server answers.

## 3.2.12

- Kit 2.8.2: the big figure no longer touches the switch beside the name.

## 3.2.11

- Kit 2.8.1: the switch beside the name keeps its top edge.

## 3.2.10

- Kit 2.8.0.

## 3.2.9

- The plan sits beside the AI's name in the header: "CLAUDE · ULTRA". The bottom line keeps "no 5-hour limit" and "updated 14:53".

## 3.2.8

- The header is two lines: the figure and "resets in …". Plan, "no 5-hour limit" and "updated 14:53" moved to a quiet line at the bottom, above the signature. The header sentence is now only for errors and loading.

## 3.2.7

- Kit 2.7.3: no binding loop in the header.

## 3.2.6

- Kit 2.7.1: two lines beside the big figure no longer run under the chip.

## 3.2.5

- Kit 2.7.0: no third line in the header. "resets in" and the sentence both stand beside the big figure.

## 3.2.4

- The open popup keeps its place when a label on the bar (this widget's or a neighbour's) changes
  width; kit 2.5.0.

## 3.2.3

- The header icon is as tall as the name and the big figure together, one block with them; kit 2.4.0 (checked with check-style.sh).

## 3.2.2

- The bar is as wide as its text again: the room kept for "100%" and the longest time left a gap.

## 3.2.1

- The bar button's side padding is the tighter one tuned on the laptop (7 instead of 12).

## 3.2.0 — nothing jumps

- The header shows how long until the window resets right beside the big percentage.
- The AI picker is one row of equal buttons: a percentage that ticks moves no neighbour.
- A card's sentence and rows keep their height while the popup is open, so a time that ticks
  ("2 h 9 min" → "2 h 10 min") no longer adds and drops a line and shakes the cards below.
- The bar keeps the width of "100%" and of its longest time, so the popup anchored under it
  does not move when a figure gains a digit.
- The popup is the family's width (420) and its scrolled edges fade softly; kit 2.3.0.

## 3.1.10

- Qt 6.12 compatibility: the widget's palette colours are read as `Commons.Color.*` (with
  `import qs.Commons as Commons`), so Qt's own `Color` type can no longer shadow them.

## 3.1.9

- Permissions are changed only on the cache's own files: a regular file owned by the user with a
  single hard link. A file that is hard-linked elsewhere (its mode is shared with that other name)
  or belongs to someone else is refused, not read and not chmodded; saving replaces such a name
  with a new private file. Migration of the old Claude-only cache touches only `state.json` and
  `state.json.tmp`, nothing else in that folder.

## 3.1.8

- The cache is link-safe. Its folder is opened itself (never through a link), must belong to the
  user, and every file in it is reached by name relative to that open folder with `O_NOFOLLOW`:
  state files, the selection, the lock, temp files, and the old Claude-only cache during
  migration. A link is replaced or refused, never followed, so nothing outside the cache can be
  read, overwritten or have its permissions changed.

## 3.1.7

- A sign-in that may be lost (`recover`, `writefail`) is shown at once on the bar, in the popup and
  in the tooltip, also while the last numbers are still fresh. Before, numbers younger than ten
  minutes hid the state.

## 3.1.6

- A request is ended from inside at its deadline (an alarm in the same thread) and its connection
  closed; no thread is left behind that could still receive an answer. For the opt-in renewal this
  means the exchange is over before Claude Code's locks are released.
- New state `recover`: the renewal request was sent and its outcome is unknown (deadline, broken
  connection, server error). The provider may have rotated the token, so the widget says that the
  sign-in may be lost and to run claude, instead of a generic network error.

## 3.1.5

- Opt-in renewal takes all of Claude Code's locks, its storage write lock included, before the
  credentials file is read and before the refresh token is traded, and keeps them until the new
  pair is written. A busy lock now means nothing is traded at all.
- Each lock is ownership-checked (inode and mtime of the directory made): a lock that was taken
  over is neither relied on for the write nor removed.
- A traded token that could not be saved is a failure ("sign-in could not be saved, run claude"),
  no longer a success with a temporary token. The token request has 10 s, under the write lock's
  stale time.

## 3.1.4

- Opt-in renewal takes Claude Code's own locks: its refresh locks for the whole renewal (if Claude
  Code is renewing, the widget does nothing and reads the result later) and its storage write lock
  around the read, the check and the rename of the credentials file. The atomic-exchange write of
  3.1.3 is gone.
- The staged credentials file is 0600 from its creation. The old mode is no longer copied: under an
  ACL its group bits are the mask, and copying them could open the login to a group.

## 3.1.3

- Superseded by 3.1.4.

## 3.1.2

- Every answer from Claude and Gemini (usage and sign-in renewal) is read within one total deadline
  (10 s, renewal 15 s) and 1 MB. Before, the timeout was per socket read: a provider that trickled
  bytes could hold the shared lock and stop refreshes of every AI on every bar.

## 3.1.1

- A landscape banner as the marketplace preview (the card crops a strip from the centre, a tall popup
  screenshot showed only its blurred top); a shorter description that says what the widget is first;
  the README shows the popup in both languages.

## 3.1.0 — family look and audit

- The family look (kit 2). The popup is built the first time it opens; closed, the clock ticks once a
  minute instead of every 15 s.
- **A week on an even pace is no longer red or yellow.** On Ultra the week is the main window, and 1%
  on Monday morning read as "runs out on Wednesday". A long window is now judged after 15% of its
  working hours (at most one working day) and only when clearly ahead of the even pace.
- Redirects are refused: urllib would resend the Authorization header to wherever a 30x points.
- The 30-day history works again on accounts whose newer samples carry no 5-hour figure.
- `--select` is written under the lock; `providers` matches any case and an unknown name shows nothing
  instead of everything; a Gemini project refused by the server is forgotten.
- One failed fetch of Codex or Gemini no longer dims the numbers (they count as current for 10 minutes).
- With no window the bar no longer shows "5h". Manifest default of `interval` is 90 like the code.
- README: `~/.claude.json` is read for the plan; what the cache holds.

## 3.0.0 — Ultra, extra usage, lighter

- Claude's new plan names: Max 20x is **Ultra**, Max 5x is **Max**. The plan is read from the profile
  Claude Code refreshes (`~/.claude.json`), not the login file that keeps the plan from sign-in, so an
  upgrade shows at once.
- Ultra without a 5-hour window says "no 5-hour limit"; the weekly window (and Fable's) lead.
- **Extra usage**: what was spent past the plan this month, against the monthly cap.
- New look from kit 1.2: windows in cards, the AI's mark in a tinted square, theme colours followed live.
- Lighter: Claude is asked at most every 2 minutes (was 45 s), an AI that is not on the bar 5 times less
  often — Codex no longer starts its app-server every 2 minutes in the background; the widget reads
  the shared cache every 90 s (was 60); colours are no longer re-read on every poll.
- Requests say who they are (`User-Agent: ismoil-ai-limits/3.0`) instead of urllib's default.

## 2.2.1 — private cache, sturdier reads

- **The cache is owner-only.** `~/.cache/ismoil-ai-limits/` is 0700 and every file in it 0600,
  whatever the umask and whatever an older version left behind (a stale `.tmp` or `lock` is
  fixed too); the legacy `ismoil-claude-limit` folder is closed the same way.
- Renewing the Claude login re-reads the credentials file right before writing, changes only
  `claudeAiOauth`, writes nothing if Claude Code has rotated the refresh token meanwhile, keeps
  a symlinked file linked, and reports `writefail` when the new pair could not be stored.
- Codex: the reply is read from the pipe itself, so a reply that arrives together with a
  notification is no longer mistaken for silence; end of output is its own failure.
- HTTP 403 is "refused the request", not "sign-in expired" (and no longer triggers a renewal).
- A damaged or foreign state file, or one failing provider, no longer blanks the others; the
  popup says so (`cache`, `internal`). A failed try now counts for the refresh throttle, so a
  persistent error does not start Codex on every poll.
- Widget: switching AI on one monitor no longer sticks on another; when `limit.py` crashes or
  stops answering the numbers are dimmed and say so; the bar shows "–" instead of "0%" when
  there is no window.
- 173 automated tests.

## 2.2.0 — long-term history for the pace

- **The 5-hour window's cap on the week now comes from a month of data.** The share of the
  week one 5-hour window costs (`ratio`) is learned from the Claude desktop app's 30-day
  usage log (`plan-usage-history.json`, read-only) whenever that holds more than the widget
  has learned from its own fetches. On the author's account: 1465 session points instead of 261,
  ratio 0.135. Codex and Gemini have no such log and keep the old calculation.
- `limit.py` reports `ratioSource`: `history`, `learned` or `prior`.
- 156 automated tests.

## 2.1.0 — AI limits

- **Claude, Codex and Gemini.** The widget (renamed from "Claude limit", id `ismoil.ai-limits`)
  shows every AI tool that is signed in on the machine, with a switch in the popup (click,
  `h`/`l`, `1`–`3`) and on the bar (middle click). Codex reads its limits through
  `codex app-server`; Gemini through Google Code Assist's quota (per-model daily windows).
  Windows of any length are paced: up to 6 hours in clock time, longer ones over active hours.
- `providers` setting (`all` or a list). The hover tooltip lists every AI.
- Per-provider cache and state (`~/.cache/ismoil-ai-limits/`); the old Claude-only state is carried over.
- Gemini is built on the documented API and response-shape tests; not yet confirmed on a live account.
- 148 automated tests.

## 2.0.0

- **Readable by people with low vision.** Text never goes below 13 px and scales
  with the new `textSize` setting (Normal / Large / Extra large). Every colour used
  for text is nudged to WCAG AA contrast (4.5:1) on the popup background — the
  theme's yellow no longer vanishes on a light popup. Status is a word plus a shape
  (✓ ▲ ✕), never colour alone. The popup scrolls instead of clipping.
- **Plain language.** Each window opens with one sentence saying where you stand
  and what to do. Secondary numbers sit behind a *Details* button (`D`).
- **English and Russian.** `language`: `auto` follows the system locale.
  Russian text addresses you as «вы» and uses decimal commas.
- **Optional token renewal (`renewLogin`, off by default).** When on and the access
  token expires (or the server rejects it), `limit.py` trades the refresh token for a
  new pair, the way Claude Code does, and writes it back to
  `~/.claude/.credentials.json`, instead of sitting on "sign-in expired" until you start
  `claude`. Off, the login file is never written.
- **Your hours, your time zone.** Active hours are settings (`workFrom`, `workTo`)
  in local time, DST-safe, instead of a hard-coded UTC+5 08–23. 12-hour clock option.
- The bar's open-popup line now spans the whole widget; the bar meter is drawn on
  whole pixels.
- `animations` setting to stop the meters from sliding.
- 100 automated tests (Python, Node, Qt's own engine).

## 1.0.0

First version: 5-hour window in the bar, popup with the week and model limits,
pace tick, weekly-share ceiling, forecast.
