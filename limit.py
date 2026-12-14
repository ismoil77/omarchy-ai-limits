#!/usr/bin/env python3
"""AI usage limits for the ismoil.ai-limits bar widget: Claude, Codex, Gemini.

Each provider reports the same server-side numbers its own CLI shows, so usage
from every device signed in to the account is counted, not just this machine's:

  claude  Anthropic's OAuth usage endpoint (5-hour + weekly + model weeks)
  codex   the Codex CLI's app-server RPC (`account/rateLimits/read`)
  gemini  Google Code Assist's `retrieveUserQuota` (per-model daily quota)

A provider is used only when its CLI is set up on this machine. One run prints
one JSON object:

  selected   string   the provider the bar shows (see --select)
  providers  list     detected providers, in a fixed order, each:
    id, name, tool, cmd   "claude", "Claude", "Claude Code", "claude"
    ok         bool     the numbers are current: fetched without error, or
                        within the last 10 minutes; never true while the
                        sign-in may be lost ("recover", "writefail")
    error      string   "", "auth", "expired", "forbidden", "writefail", "recover",
                        "ratelimit", "network", "unavailable", "cache",
                        "internal", "http <n>"
    fetchedAt  float    unix seconds of the last good answer
    plan       string   "Ultra", "Max", "Pro", "Plus", "Standard", ...
    extra      object   Claude's pay-as-you-go usage past the plan, or null:
                        used, limit (null = no cap), currency, reached
    windows    list     key, group ("session" up to 6 h, "weekly" for any
                        longer window — a day, a week, a month), model (""
                        or "Fable" / "Pro"), util (0..100), resetsAt (unix s,
                        null when no window is open), window (seconds),
                        severity, rate (%/h, least-squares over the last
                        30 min, null until 3 samples over 10 min)
    ratio      float    long-window points one point of the session window
                        costs: a prior, refined by paired fetches or, for
                        Claude, by the desktop app's 30-day usage log
    ratioSpan  float    session points that ratio is learned from
    ratioSource string  "history" (the app's log), "learned" (this widget's
                        fetches) or "prior" (nothing learned yet)

Flags: --force (shorter cache), --renew (let Claude's expired login be renewed
and written back to ~/.claude/.credentials.json), --providers a,b (only these),
--select <id> (remember the provider the bar shows).

Every good answer is kept as a sample, so the burn rate is measured on the
server's own numbers over the last half hour, whichever device did the work.
"""

import contextlib
import fcntl
import json
import os
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

PROVIDERS = {
  "claude": {"name": "Claude", "tool": "Claude Code", "cmd": "claude"},
  "codex": {"name": "Codex", "tool": "Codex", "cmd": "codex"},
  "gemini": {"name": "Gemini", "tool": "Gemini CLI", "cmd": "gemini"},
}

# Several bar instances (one per monitor) and the click-to-refresh share one
# answer; the endpoints rate-limit eager pollers. Codex starts a process per
# fetch and Gemini's quota moves slowly, so they are asked less often.
MIN_INTERVAL = {"claude": 120, "codex": 300, "gemini": 300}
# An AI that is not on the bar is asked this many times less often: Codex then
# starts its process every 25 minutes instead of every 5.
UNSELECTED_FACTOR = 5
FORCED_MIN_INTERVAL = 10
RATE_SPAN = 30 * 60
RATE_MIN_SPAN = 10 * 60
# Numbers this old still count as current even if the last request failed.
STALE_AFTER = 10 * 60  # twice the longest fetch interval: one failed fetch does not dim the numbers
# A window this short is paced in clock time; a longer one in active hours.
SESSION_MAX = 6 * 3600
# Ratio learning: start from a prior worth RATIO_PRIOR_SPAN points of 5-hour
# spend, so the ceiling works from the first fetch; halve learned totals past
# the cap so it follows plan changes. The prior: Max 5x, week of 2026-10-19 —
# 5-hour 4% with weekly 0%, then 6-7% with weekly 1% (whole percents) puts
# one full window at 8-14% of the week.
RATIO_PRIOR = 0.10
RATIO_PRIOR_SPAN = 15
RATIO_CAP = 300

# ---- Claude
ENDPOINT = "https://api.anthropic.com/api/oauth/usage"
# Who is asking, honestly: urllib's default agent is the first thing a CDN throttles.
USER_AGENT = "ismoil-ai-limits/3.0 (+https://github.com/ismoil77/omarchy-ai-limits)"
# Claude Code's own OAuth client: the same refresh request it sends.
TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
# Renew a little before the token dies, but not again for a while after a failure.
REFRESH_MARGIN = 60
REFRESH_RETRY = 10 * 60
GROUP_WINDOW = {"session": 5 * 3600, "weekly": 7 * 24 * 3600}

# ---- Codex
RPC_TIMEOUT = 8
# Claude Code's own values for its locks (2.1.x): after that long without a touch a lock is dead.
REFRESH_LOCK_STALE = 60
STORAGE_LOCK_STALE = 15
STORAGE_LOCK_WAIT = 5
# The sign-in itself may be broken (see renew_locked). Never hidden behind numbers that are still fresh:
# "ok" is false at once, so the bar, the popup and the tooltip all show the state.
SIGN_IN_AT_RISK = ("recover", "writefail")
RENEW_DEADLINE = 10  # the token request; under STORAGE_LOCK_STALE, so the write lock cannot go stale meanwhile
MAX_BODY = 1 << 20  # a usage answer is a few kB
# Codex reports each window's length; these are only for a missing one.
CODEX_DEFAULT_MINUTES = {"primary": 300, "secondary": 10080}

# ---- Gemini
CLOUDCODE = "https://cloudcode-pa.googleapis.com/v1internal"
GEMINI_QUOTA_WINDOW = 24 * 3600

# The Claude desktop app logs the account's server-side percents every ~15 min
# for 30 days: {"samples": [{"t": ms, "org": id, "u": {"fh": 5-hour, "sd": 7-day}}]}.
# Only the pairs of neighbouring samples that are close in time are used.
CLAUDE_USAGE_HISTORY = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude" / "plan-usage-history.json"
HISTORY_MAX_GAP = 30 * 60

CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
# The account profile Claude Code refreshes on its own; with CLAUDE_CONFIG_DIR it lives there.
CLAUDE_PROFILE = (CLAUDE_DIR if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home()) / ".claude.json"
CODEX_DIR = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
GEMINI_DIR = Path.home() / ".gemini"
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "ismoil-ai-limits"
LEGACY_CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "ismoil-claude-limit"


class NoRedirect(urllib.request.HTTPRedirectHandler):
  """urllib resends the Authorization header to wherever a 30x points. The
  tokens go to the hosts named in this file and nowhere else: a redirect is an error."""

  def redirect_request(self, *args, **kwargs):
    return None


urllib.request.install_opener(urllib.request.build_opener(NoRedirect))


class Failure(Exception):
  """A provider could not give numbers: `kind` is the error the widget shows."""

  def __init__(self, kind, retry_after=None):
    super().__init__(kind)
    self.kind = kind
    self.retry_after = retry_after


# ------------------------------------------------------------------ state
def state_path(pid):
  return CACHE_DIR / f"state-{pid}.json"


def is_number(value):
  return isinstance(value, (int, float)) and not isinstance(value, bool)


def clean_samples(raw):
  """[time, util, resetsAt] triples per window key; anything else is dropped."""
  out = {}
  if not isinstance(raw, dict):
    return out
  for key, series in raw.items():
    if not isinstance(series, list):
      continue
    good = [s for s in series if isinstance(s, list) and len(s) == 3
            and is_number(s[0]) and is_number(s[1]) and (s[2] is None or is_number(s[2]))]
    if good:
      out[key] = good
  return out


def load_state(pid):
  """The saved state, or {} when the file is missing, damaged or not an object.
  Fields the run does arithmetic on are checked, so one bad value cannot
  crash the whole run."""
  try:
    state = json.loads(read_private(state_path(pid)))
  except Exception:
    return {}
  if not isinstance(state, dict):
    return {}
  for key in ("fetchedAt", "triedAt", "backoffUntil", "renewRetryAt"):
    if key in state and not is_number(state[key]):
      del state[key]
  found = state.get("windows")
  if not isinstance(found, list) or not all(
      isinstance(w, dict) and is_number(w.get("util")) and is_number(w.get("window"))
      and (w.get("resetsAt") is None or is_number(w.get("resetsAt"))) and isinstance(w.get("key"), str)
      for w in found):
    state.pop("windows", None)
  state["samples"] = clean_samples(state.get("samples"))
  return state


@contextlib.contextmanager
def private_dir(path, create=True):
  """An open handle on a cache folder, for every file operation inside it.

  The folder is opened itself, never through a link (O_NOFOLLOW), must belong
  to this user, and is made owner-only through the handle. Files are then
  reached by name relative to the handle (see open_in): whatever a path
  could be swapped for, nothing outside this one folder is read, written or
  has its permissions changed. OSError when the folder is a link or not ours."""
  if create:
    Path(path).mkdir(mode=0o700, parents=True, exist_ok=True)
  fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
  try:
    if os.fstat(fd).st_uid != os.getuid():
      raise PermissionError("%s belongs to someone else" % path)
    os.fchmod(fd, 0o700)
    yield fd
  finally:
    os.close(fd)


def open_in(folder, name, flags):
  """Open a regular file inside `folder` (a private_dir handle), owner-only.
  A link, a pipe or a folder under that name is refused, not followed. So is
  a file of someone else's or one with a second hard link: its permissions
  are shared with a name outside the cache, so they are never changed."""
  fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=folder)
  try:
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
      raise OSError("%s is not a regular file" % name)
    if st.st_uid != os.getuid() or st.st_nlink != 1:
      raise OSError("%s is not a private file of this cache" % name)
    os.fchmod(fd, 0o600)
  except OSError:
    os.close(fd)
    raise
  return fd


def make_cache_dir():
  """The cache holds usage and account data: owner-only, whatever the umask
  and whatever an older version left behind."""
  with private_dir(CACHE_DIR):
    pass


def read_private(path):
  with private_dir(path.parent, create=False) as folder, os.fdopen(open_in(folder, path.name, os.O_RDONLY)) as f:
    return f.read(MAX_BODY)


def write_private(path, text):
  """Write atomically into a file only the owner can read."""
  tmp = path.name + ".tmp"
  with private_dir(path.parent) as folder:
    try:
      os.unlink(tmp, dir_fd=folder)  # a leftover, or a link put there: removed itself, never written through
    except FileNotFoundError:
      pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    with os.fdopen(fd, "w") as f:
      os.fchmod(f.fileno(), 0o600)
      f.write(text)
    # rename replaces a link standing at the name, it does not write through it.
    os.replace(tmp, path.name, src_dir_fd=folder, dst_dir_fd=folder)


def save_state(pid, state):
  write_private(state_path(pid), json.dumps(state))


def migrate_legacy():
  """The widget used to be Claude-only, with one state file in its own folder:
  keep its samples and the learned weekly ratio."""
  new = state_path("claude")
  if LEGACY_CACHE_DIR == CACHE_DIR:
    return
  try:
    # Older versions wrote it under the default umask: close it.
    with private_dir(LEGACY_CACHE_DIR, create=False) as folder:
      old = None
      for name in os.listdir(folder):
        if name not in ("state.json", "state.json.tmp"):
          continue  # only what older versions wrote there is touched
        try:
          with os.fdopen(open_in(folder, name, os.O_RDONLY)) as f:
            if name == "state.json":
              old = f.read(MAX_BODY)
        except OSError:
          pass  # a link, a hard-linked file or a folder: left alone
    if old is not None and not new.exists():
      write_private(new, old)
  except OSError:
    pass


def selected_path():
  return CACHE_DIR / "selected"


def read_selected():
  try:
    return read_private(selected_path()).strip()
  except OSError:
    return ""


def write_selected(pid):
  if pid not in PROVIDERS:
    return
  write_private(selected_path(), pid)


def parse_time(value):
  if not value:
    return None
  try:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
  except Exception:
    return None


def make_window(key, model, util, resets_at, window, severity=""):
  return {
    "key": key,
    "group": "session" if window <= SESSION_MAX else "weekly",
    "model": model,
    "util": max(0.0, min(100.0, float(util))),
    "resetsAt": resets_at,
    "window": window,
    "severity": severity,
  }


def http_failure(e):
  if e.code == 429:
    retry = e.headers.get("retry-after") if e.headers else None
    return Failure("ratelimit", int(retry) if retry and retry.isdigit() else None)
  if e.code == 401:
    return Failure("expired")
  if e.code == 403:
    return Failure("forbidden")
  return Failure(f"http {e.code}")


# ------------------------------------------------------------------ Claude
def credentials_path():
  return CLAUDE_DIR / ".credentials.json"


def token():
  try:
    login = json.loads(credentials_path().read_text())["claudeAiOauth"]
  except Exception:
    return "", 0
  return str(login.get("accessToken") or ""), float(login.get("expiresAt") or 0) / 1000


@contextlib.contextmanager
def claude_lock(path, stale, wait=0):
  """Hold one of Claude Code's own locks while the block runs; yields a
  function that tells whether the lock is still ours.

  Claude Code guards its login with lock directories (the proper-lockfile
  scheme): whoever makes the directory holds the lock, mkdir being atomic, and
  removes it when done; the holder keeps its mtime fresh, and a directory
  older than `stale` seconds was left by a process that died and may be
  removed. Taking the same lock is the only way to keep Claude Code out: it
  waits, or backs off and reads the file again afterwards.

  Ownership: the directory made here is remembered by inode and mtime. If
  someone took the lock over (they would only after `stale` seconds), it is
  another directory or was touched, the function says False, and the lock is
  not removed on the way out: it is theirs.

  Raises OSError when the lock is still held after `wait` seconds."""
  deadline = time.monotonic() + wait
  while True:
    try:
      os.mkdir(path, 0o700)
      break
    except FileExistsError:
      try:
        if time.time() - os.stat(path).st_mtime > stale:
          os.rmdir(path)
          continue
      except FileNotFoundError:
        continue  # released just now
      if time.monotonic() >= deadline:
        raise
      time.sleep(0.05)
  made = os.stat(path)

  def owned():
    try:
      now = os.stat(path)
    except OSError:
      return False
    return (now.st_ino, now.st_mtime_ns) == (made.st_ino, made.st_mtime_ns)

  try:
    yield owned
  finally:
    if owned():
      try:
        os.rmdir(path)
      except OSError:
        pass


def save_login(login, used_refresh):
  """Put the new login into the credentials file, keeping its symlink and
  every other key it holds. Returns False, writing nothing, when the file
  holds another refresh token than the one that was traded in.

  The caller holds Claude Code's storage write lock (see renew), so between
  the read below and the rename nothing of Claude Code's can be written.

  The staged file is 0600 from its creation, before any secret is in it, as
  Claude Code leaves the file itself. The mode is not copied from the old
  file: under an ACL its group bits are the ACL mask, and copying them would
  open the login to the group; 0600 also blanks the mask, which switches off
  any ACL entries the folder hands down to new files."""
  path = credentials_path().resolve()
  tmp = path.with_name(path.name + ".tmp")
  try:
    whole = json.loads(path.read_bytes())
    current = whole["claudeAiOauth"]
  except (ValueError, KeyError, TypeError) as e:
    raise OSError("credentials file unreadable") from e
  if str(current.get("refreshToken") or "") != used_refresh:
    return False
  whole["claudeAiOauth"] = login
  try:
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
      os.fchmod(f.fileno(), 0o600)
      json.dump(whole, f)
    tmp.replace(path)
  finally:
    tmp.unlink(missing_ok=True)  # it holds a login: never left behind
  return True


def renew(now, used=""):
  """renew_locked with every lock Claude Code has for its login held from
  before the file is read until after it is written: its refresh locks (the
  current one and the one of older versions) and its storage write lock.

  All are taken first. If one is busy, Claude Code is renewing or writing
  right now: no request is sent, no token is spent, and the result is read
  from the file on a later run. The refresh token is traded only once the
  write is already secured, and the write happens only while the locks are
  still ours."""
  try:
    with claude_lock(CLAUDE_DIR / ".oauth_refresh.lock", REFRESH_LOCK_STALE) as refresh, \
         claude_lock(str(CLAUDE_DIR.resolve()) + ".lock", REFRESH_LOCK_STALE) as legacy, \
         claude_lock(CLAUDE_DIR / ".storage-write.lock", STORAGE_LOCK_STALE, STORAGE_LOCK_WAIT) as storage:
      return renew_locked(now, used, lambda: refresh() and legacy() and storage())
  except OSError:
    return "", 0, "network"


def renew_locked(now, used="", owned=lambda: True):
  """Trade the refresh token for a fresh access token.

  Returns (access, expires_at, error). Claude Code may have renewed in the
  meantime — the refresh token rotates, so the file is read again first and
  a newer pair found there is used as is, without a second renewal.

  "recover": the request was sent and its outcome is unknown (no answer by
  the deadline, a broken connection, a server error). The provider may have
  rotated the refresh token, and then the one on disk is dead. The exchange is
  over by the time this is returned (see fetch_json), still under the locks;
  the state is shown to the user as a sign-in that may need to be redone.

  "writefail": the token was traded but the new pair is not in the file (the
  locks were lost, or the write failed). The old refresh token on disk is dead
  by then, so this is a failure, never a success with a temporary token: the
  user has to sign in with claude again and must be told.
  `used` is the access token the caller just found dead.
  """
  try:
    whole = json.loads(credentials_path().read_text())
    login = whole["claudeAiOauth"]
  except Exception:
    return "", 0, "auth"
  access = str(login.get("accessToken") or "")
  expires = float(login.get("expiresAt") or 0) / 1000
  if access and access != used and expires > now + REFRESH_MARGIN:
    return access, expires, ""
  refresh = str(login.get("refreshToken") or "")
  if not refresh:
    return "", 0, "expired"
  body = json.dumps({
    "grant_type": "refresh_token",
    "refresh_token": refresh,
    "client_id": CLIENT_ID,
    "scope": " ".join(login.get("scopes") or []),
  }).encode()
  request = urllib.request.Request(TOKEN_URL, data=body, method="POST", headers={
    "Content-Type": "application/json", "Accept": "application/json",
  })
  try:
    answer = fetch_json(request, RENEW_DEADLINE)
    access = str(answer["access_token"])
    expires_in = float(answer["expires_in"])
  except urllib.error.HTTPError as e:
    # 400/401: the refresh token is dead (signed out, rotated elsewhere).
    if e.code in (400, 401, 403):
      return "", 0, "expired"
    # Another refusal (429 ...) traded nothing; a server error may have happened after the trade.
    return "", 0, "network" if e.code < 500 else "recover"
  except urllib.error.URLError as e:
    # No address or nobody listening: the request never left this machine.
    sent = not isinstance(e.reason, (socket.gaierror, ConnectionRefusedError))
    return "", 0, "recover" if sent else "network"
  except Exception:
    # Sent, but no usable answer (deadline, broken connection, garbled body).
    return "", 0, "recover"
  login["accessToken"] = access
  login["refreshToken"] = str(answer.get("refresh_token") or refresh)
  login["expiresAt"] = int((now + expires_in) * 1000)
  if answer.get("refresh_token_expires_in") not in (None, ""):
    try:
      login["refreshTokenExpiresAt"] = int((now + float(answer["refresh_token_expires_in"])) * 1000)
    except (TypeError, ValueError):
      pass
  if answer.get("scope"):
    login["scopes"] = str(answer["scope"]).split()
  try:
    if not owned():
      return "", 0, "writefail"
    if not save_login(login, refresh):
      # Another login is on disk (only possible if a lock was not honoured): it is not touched and is read on the next run.
      return "", 0, "network"
  except OSError:
    return "", 0, "writefail"
  return access, now + expires_in, ""


def renewed(state, now, used=""):
  """(access, error) after trying to renew; a failed try is not repeated for
  REFRESH_RETRY seconds, so a dead login does not hammer the server."""
  if now < state.get("renewRetryAt", 0):
    return "", state.get("renewError") or "expired"
  access, _, error = renew(now, used)
  if error:
    state["renewRetryAt"] = now + REFRESH_RETRY
    state["renewError"] = error
    return "", error
  state.pop("renewRetryAt", None)
  state.pop("renewError", None)
  return access, ""


def fetch_json(request, deadline):
  """The JSON answer to `request`, within `deadline` seconds in total and
  MAX_BODY bytes.

  urlopen's own timeout is per socket operation: a server that sends a byte
  every few seconds never trips it, and the poll would keep the cache lock
  (every AI on every bar) for as long as it likes. So an alarm ends the
  exchange from inside: the handler raises in this very thread, wherever the
  request is (connecting, waiting, reading), and the connection is closed on
  the way out. When this function returns or raises, the exchange is over:
  nothing is left running that could still get an answer."""
  def late(signum, frame):
    raise TimeoutError("no complete answer in %s s" % deadline)

  before = signal.signal(signal.SIGALRM, late)
  signal.setitimer(signal.ITIMER_REAL, deadline)
  try:
    with urllib.request.urlopen(request, timeout=deadline) as response:
      body = response.read(MAX_BODY + 1)
  finally:
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, before)
  if len(body) > MAX_BODY:
    raise ValueError("answer over %d bytes" % MAX_BODY)
  return json.loads(body.decode("utf-8", "replace"))


def claude_request(access):
  request = urllib.request.Request(ENDPOINT, headers={
    "Authorization": "Bearer " + access,
    "anthropic-beta": "oauth-2025-04-20",
    "Accept": "application/json",
    "User-Agent": USER_AGENT,
  })
  payload = fetch_json(request, 10)
  return windows(payload), extra_usage(payload)


def extra_usage(payload):
  """Pay-as-you-go usage past the plan, in major units, or None when it is off.
  Money comes in minor units with `decimal_places` (2 when it is missing, as
  the dollar-only payloads before it were)."""
  e = payload.get("extra_usage") if isinstance(payload, dict) else None
  if not isinstance(e, dict) or not e.get("is_enabled") or not is_number(e.get("used_credits")):
    return None
  places = e.get("decimal_places")
  places = int(places) if is_number(places) and 0 <= places <= 4 else 2
  scale = 10 ** places
  limit = e.get("monthly_limit")
  return {
    "used": float(e["used_credits"]) / scale,
    "limit": float(limit) / scale if is_number(limit) else None,
    "currency": str(e.get("currency") or "USD"),
    "reached": bool(e.get("spend_limit_reached")),
  }


def windows(payload):
  """Every limit the account is spending against, session first.

  The `limits` array is the only place model-scoped allowances (a weekly
  window only Fable draws from) show up; the flat buckets are the fallback
  for payloads without it. Percent: 7 is 7%, as /usage prints it.
  """
  out = []
  for entry in payload.get("limits") or []:
    if not isinstance(entry, dict):
      continue
    group = str(entry.get("group") or "")
    if group not in GROUP_WINDOW or entry.get("percent") is None:
      continue
    scope = entry.get("scope") or {}
    model = (scope.get("model") or {}) if isinstance(scope, dict) else {}
    name = str(model.get("display_name") or model.get("id") or "").strip()
    out.append({
      "key": str(entry.get("kind") or group) + (":" + name if name else ""),
      "group": group,
      "model": name,
      "util": max(0.0, min(100.0, float(entry["percent"]))),
      "resetsAt": parse_time(entry.get("resets_at")),
      "window": GROUP_WINDOW[group],
      "severity": str(entry.get("severity") or ""),
    })
  if not out:
    for key, group in (("five_hour", "session"), ("seven_day", "weekly")):
      bucket = payload.get(key)
      if isinstance(bucket, dict) and bucket.get("utilization") is not None:
        out.append({
          "key": key, "group": group, "model": "",
          "util": max(0.0, min(100.0, float(bucket["utilization"]))),
          "resetsAt": parse_time(bucket.get("resets_at")),
          "window": GROUP_WINDOW[group], "severity": "",
        })
  out.sort(key=lambda w: (w["group"] != "session", w["model"] != "", w["model"]))
  return out


def plan_name(kind, tier):
  """Since 2026-10-30 Max 20x is called Ultra and Max 5x is called Max; the
  tier ids did not change."""
  if "20x" in tier:
    return "Ultra"
  if "5x" in tier:
    return "Max"
  return kind.replace("claude_", "").replace("_", " ").title()


def claude_plan():
  """The plan as it is now. The profile Claude Code refreshes wins: the login
  file keeps the plan the account had when it signed in, so an upgrade does
  not show there."""
  kind = tier = ""
  try:
    account = json.loads(CLAUDE_PROFILE.read_text()).get("oauthAccount") or {}
    kind = str(account.get("organizationType") or "")
    tier = str(account.get("organizationRateLimitTier") or "")
  except Exception:
    pass
  if not tier:
    try:
      login = json.loads(credentials_path().read_text())["claudeAiOauth"]
      kind = kind or str(login.get("subscriptionType") or "")
      tier = str(login.get("rateLimitTier") or "")
    except Exception:
      pass
  return plan_name(kind, tier)


def claude_detected():
  return credentials_path().exists()


def fetch_claude(state, now, renew_login):
  access, expires = token()
  if not access:
    raise Failure("auth")
  if expires and expires <= now + REFRESH_MARGIN:
    access, error = renewed(state, now) if renew_login else ("", "expired")
    if error:
      raise Failure(error)
  try:
    found, extra = claude_request(access)
  except urllib.error.HTTPError as e:
    if e.code != 401:
      raise http_failure(e)
    # Dead before its time (signed out elsewhere?): one renewal, one retry.
    access, error = renewed(state, now, used=access) if renew_login else ("", "expired")
    if error:
      raise Failure(error)
    try:
      found, extra = claude_request(access)
    except urllib.error.HTTPError as again:
      raise http_failure(again)
  return {"windows": found, "plan": claude_plan(), "extra": extra}


# ------------------------------------------------------------------ Codex
def runtime_env():
  home = str(Path.home())
  parts = [os.environ.get("PATH", ""), f"{home}/.local/bin", f"{home}/.npm-global/bin", f"{home}/.local/share/mise/shims"]
  env = os.environ.copy()
  env["PATH"] = os.pathsep.join(p for p in parts if p)
  return env


def find_codex():
  return shutil.which("codex", path=runtime_env().get("PATH"))


def codex_detected():
  return find_codex() is not None and (CODEX_DIR / "auth.json").exists()


def rpc_request(proc, request_id, method, params=None, timeout=RPC_TIMEOUT):
  """Send one request and wait for the reply with the same id.

  Reads the descriptor itself into `proc.rpc_buffer`: select() cannot see what
  a buffered reader already pulled in, so a reply that arrived together with a
  notification would look like silence."""
  proc.stdin.write(json.dumps({"id": request_id, "method": method, "params": params or {}}) + "\n")
  proc.stdin.flush()
  fd = proc.stdout.fileno()
  buffer = getattr(proc, "rpc_buffer", b"")
  deadline = time.time() + timeout
  try:
    while True:
      while b"\n" in buffer:
        line, buffer = buffer.split(b"\n", 1)
        try:
          message = json.loads(line)
        except ValueError:
          continue
        if isinstance(message, dict) and message.get("id") == request_id:
          return message
      left = deadline - time.time()
      if left <= 0:
        raise TimeoutError(method)
      ready, _, _ = select.select([fd], [], [], min(left, 0.25))
      if not ready:
        continue
      chunk = os.read(fd, 65536)
      if not chunk:
        raise EOFError(method)
      buffer += chunk
  finally:
    proc.rpc_buffer = buffer


def codex_windows(rate_limits):
  """Windows from the app-server's `rateLimits`: {primary, secondary, planType}.

  Each window has usedPercent, windowDurationMins and resetsAt (unix seconds).
  A free or Go plan may carry only one window, and a long one (30 days)."""
  out = []
  for slot in ("primary", "secondary"):
    w = rate_limits.get(slot)
    if not isinstance(w, dict) or w.get("usedPercent") is None:
      continue
    try:
      minutes = float(w.get("windowDurationMins") or CODEX_DEFAULT_MINUTES[slot])
      reset = float(w["resetsAt"]) if w.get("resetsAt") else None
      out.append(make_window(f"codex:{slot}", "", float(w["usedPercent"]), reset, int(minutes * 60)))
    except (TypeError, ValueError):
      continue
  out.sort(key=lambda w: w["window"])
  return out


def fetch_codex(state, now, renew_login):
  codex = find_codex()
  if not codex:
    raise Failure("unavailable")
  try:
    proc = subprocess.Popen(
      [codex, "-s", "read-only", "-a", "on-request", "app-server"],
      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
      text=True, env=runtime_env(),
    )
  except OSError:
    raise Failure("unavailable")
  try:
    rpc_request(proc, 1, "initialize", {"clientInfo": {"name": "ismoil-ai-limits", "version": "3"}})
    proc.stdin.write(json.dumps({"method": "initialized", "params": {}}) + "\n")
    proc.stdin.flush()
    account = rpc_request(proc, 2, "account/read", timeout=4)
    limits = rpc_request(proc, 3, "account/rateLimits/read", timeout=4)
  except (TimeoutError, EOFError, OSError, ValueError):
    raise Failure("unavailable")
  finally:
    try:
      proc.terminate()
      proc.wait(timeout=1)
    except Exception:
      try:
        proc.kill()
      except Exception:
        pass
  who = (account.get("result") or {}).get("account") or {}
  if limits.get("error") or not (limits.get("result") or {}).get("rateLimits"):
    raise Failure("auth" if not who else "unavailable")
  rate_limits = limits["result"]["rateLimits"]
  found = codex_windows(rate_limits)
  if not found:
    raise Failure("unavailable")
  plan = str(rate_limits.get("planType") or who.get("planType") or who.get("type") or "")
  return {"windows": found, "plan": plan.capitalize() if plan.islower() else plan}


# ------------------------------------------------------------------ Gemini
def gemini_login():
  try:
    login = json.loads((GEMINI_DIR / "oauth_creds.json").read_text())
  except Exception:
    return "", 0
  return str(login.get("access_token") or ""), float(login.get("expiry_date") or 0) / 1000


def gemini_detected():
  return (GEMINI_DIR / "oauth_creds.json").exists()


def gemini_post(method, access, body):
  request = urllib.request.Request(
    f"{CLOUDCODE}:{method}", data=json.dumps(body).encode(), method="POST",
    headers={"Authorization": "Bearer " + access, "Content-Type": "application/json", "Accept": "application/json"},
  )
  return fetch_json(request, 10)


def gemini_family(model_id):
  """Quotas are per model; people think in Pro / Flash / Flash Lite."""
  m = str(model_id).lower()
  if "flash-lite" in m or "flash_lite" in m:
    return "Flash Lite"
  if "flash" in m:
    return "Flash"
  if "pro" in m:
    return "Pro"
  return str(model_id)


def gemini_windows(payload):
  """One window per model family: the most used bucket of the family wins.
  A full quota omits `remainingAmount`, so only `remainingFraction` is used."""
  best = {}
  for bucket in (payload or {}).get("buckets") or []:
    if not isinstance(bucket, dict) or not bucket.get("modelId"):
      continue
    fraction = bucket.get("remainingFraction")
    if not isinstance(fraction, (int, float)):
      continue
    used = (1 - max(0.0, min(1.0, float(fraction)))) * 100
    family = gemini_family(bucket["modelId"])
    if family not in best or used > best[family][0]:
      best[family] = (used, parse_time(bucket.get("resetTime")))
  order = {"Pro": 0, "Flash": 1, "Flash Lite": 2}
  return [make_window(f"gemini:{family}", family, used, reset, GEMINI_QUOTA_WINDOW)
          for family, (used, reset) in sorted(best.items(), key=lambda kv: (order.get(kv[0], 3), kv[0]))]


def fetch_gemini(state, now, renew_login):
  access, expires = gemini_login()
  if not access:
    raise Failure("auth")
  # The CLI renews its own token; this widget does not hold Google's client secret.
  if expires and expires <= now:
    raise Failure("expired")
  try:
    if not state.get("project") or not state.get("plan"):
      info = gemini_post("loadCodeAssist", access, {"metadata": {
        "ideType": "IDE_UNSPECIFIED", "platform": "PLATFORM_UNSPECIFIED", "pluginType": "GEMINI"}})
      project = info.get("cloudaicompanionProject")
      state["project"] = str(project.get("id") if isinstance(project, dict) else project or "")
      tier = info.get("paidTier") or info.get("currentTier") or {}
      state["plan"] = str(tier.get("name") or tier.get("id") or "") if isinstance(tier, dict) else ""
    payload = gemini_post("retrieveUserQuota", access, {"project": state.get("project") or ""})
  except urllib.error.HTTPError as e:
    if e.code in (400, 403, 404):
      # Another account since the project was remembered: ask again next time.
      state.pop("project", None)
      state.pop("plan", None)
    raise http_failure(e)
  found = gemini_windows(payload)
  if not found:
    raise Failure("unavailable")
  return {"windows": found, "plan": state.get("plan", "")}


FETCHERS = {"claude": fetch_claude, "codex": fetch_codex, "gemini": fetch_gemini}
DETECTORS = {"claude": claude_detected, "codex": codex_detected, "gemini": gemini_detected}


# ------------------------------------------------------------------ pace inputs
def same_window(a, b):
  return a is not None and b is not None and abs(a - b) < 120


def burn_rate(samples, key, now, resets_at):
  """Percent per hour over the last RATE_SPAN of this window, or None.

  The server reports whole percents, so two end points alone jump between
  0 and 7.5 %/h; a least-squares slope over every sample in the span evens
  the steps out.
  """
  series = [s for s in samples.get(key, []) if same_window(s[2], resets_at) and now - s[0] <= RATE_SPAN]
  if len(series) < 3 or series[-1][0] - series[0][0] < RATE_MIN_SPAN:
    return None
  n = len(series)
  mean_t = sum(s[0] for s in series) / n
  mean_u = sum(s[1] for s in series) / n
  var = sum((s[0] - mean_t) ** 2 for s in series)
  if var <= 0:
    return None
  slope = sum((s[0] - mean_t) * (s[1] - mean_u) for s in series) / var
  return max(0.0, slope * 3600)


def learn_ratio(state, before, after):
  """Add how much the session and the overall long window moved since the
  previous fetch, while neither window reset in between."""
  def pick(ws, group):
    return next((w for w in ws if w["group"] == group and not w["model"]), None)
  s0, s1, w0, w1 = pick(before, "session"), pick(after, "session"), pick(before, "weekly"), pick(after, "weekly")
  if not (s0 and s1 and w0 and w1):
    return
  if not (same_window(s0["resetsAt"], s1["resetsAt"]) and same_window(w0["resetsAt"], w1["resetsAt"])):
    return
  ds, dw = s1["util"] - s0["util"], w1["util"] - w0["util"]
  if ds < 0 or dw < 0:
    return
  r = state.get("ratio") or {"ds": 0.0, "dw": 0.0}
  r["ds"] += ds
  r["dw"] += dw
  if r["ds"] > RATIO_CAP:
    r["ds"] /= 2
    r["dw"] /= 2
  state["ratio"] = r


def claude_history_totals():
  """(session points, weekly points) the account spent over the app's 30-day
  log, or None when there is no usable log.

  Each pair of neighbouring samples that are at most HISTORY_MAX_GAP apart
  adds how far both counters rose; a pair where either fell crosses a reset
  and is skipped. Summed over a month the whole-percent steps even out, which
  a few fetches of this widget cannot do."""
  try:
    samples = json.loads(CLAUDE_USAGE_HISTORY.read_text())["samples"]
    org = samples[-1]["org"]
    # Ultra has no 5-hour window: its samples carry no "fh" and cannot pair the two.
    series = sorted((s["t"] / 1000, float(s["u"]["fh"]), float(s["u"]["sd"])) for s in samples
                    if s.get("org") == org and isinstance(s.get("u"), dict) and "fh" in s["u"] and "sd" in s["u"])
  except Exception:
    return None
  ds = dw = 0.0
  for a, b in zip(series, series[1:]):
    if b[0] - a[0] > HISTORY_MAX_GAP or b[1] < a[1] or b[2] < a[2]:
      continue
    ds += b[1] - a[1]
    dw += b[2] - a[2]
  return (ds, dw) if ds > 0 else None


# Longer logs than what the widget learned itself, per provider. Codex and
# Gemini keep none that holds both windows, so they stay on their own samples.
HISTORIES = {"claude": claude_history_totals}


def ratio_inputs(pid, state):
  """(session points, long-window points, source): the history when it holds
  more than the widget has learned itself, else what it learned, else nothing."""
  learned = state.get("ratio") or {}
  ds, dw = learned.get("ds", 0), learned.get("dw", 0)
  source = "learned" if ds else "prior"
  history = HISTORIES.get(pid, lambda: None)()
  if history and history[0] > ds:
    ds, dw, source = history[0], history[1], "history"
  return ds, dw, source


# ------------------------------------------------------------------ run
def poll(pid, now, force, renew_login, shown=True):
  """One provider: fetch when due, remember samples, return its record.
  `shown`: it is the AI on the bar; the others are asked less often."""
  state = load_state(pid)
  samples = state.get("samples")
  if not isinstance(samples, dict):
    samples = {}
  error = ""
  # A failed try counts too, so a persistent error does not start Codex on every poll.
  last = max(state.get("fetchedAt", 0), state.get("triedAt", 0))
  fresh = now - last < (FORCED_MIN_INTERVAL if force else MIN_INTERVAL[pid] * (1 if shown else UNSELECTED_FACTOR))

  if fresh:
    error = state.get("error", "")
  elif now < state.get("backoffUntil", 0):
    error = "ratelimit"
  else:
    state["triedAt"] = now
    try:
      got = FETCHERS[pid](state, now, renew_login)
      learn_ratio(state, state.get("windows") or [], got["windows"])
      state.update(windows=got["windows"], fetchedAt=now, plan=got.get("plan", ""), extra=got.get("extra"))
      for w in got["windows"]:
        samples.setdefault(w["key"], []).append([now, w["util"], w["resetsAt"]])
    except Failure as f:
      error = f.kind
      if f.kind == "ratelimit":
        state["backoffUntil"] = now + (f.retry_after or 120)
    except Exception:
      error = "network"
    state["error"] = error

  # Keep only what the rate window still needs.
  kept = {k: [s for s in v if now - s[0] <= RATE_SPAN + 600][-200:] for k, v in samples.items()}
  state["samples"] = {k: v for k, v in kept.items() if v}
  try:
    save_state(pid, state)
  except OSError:
    error = error or "cache"

  out = []
  for w in state.get("windows") or []:
    w = dict(w)
    # A window that has since reset no longer holds its old percentage.
    if w["resetsAt"] is not None and w["resetsAt"] <= now:
      w["util"], w["resetsAt"] = 0.0, None
    w["rate"] = burn_rate(state["samples"], w["key"], now, w["resetsAt"]) if w["resetsAt"] else None
    out.append(w)
  ratio_ds, ratio_dw, ratio_source = ratio_inputs(pid, state)
  return {
    "id": pid,
    **PROVIDERS[pid],
    "ok": bool(out) and error not in SIGN_IN_AT_RISK and (error == "" or now - state.get("fetchedAt", 0) < STALE_AFTER),
    "error": error,
    "fetchedAt": state.get("fetchedAt", 0),
    # Claude's plan is read fresh: an upgrade shows before the next fetch.
    "plan": (claude_plan() if pid == "claude" else "") or state.get("plan") or "",
    "extra": state.get("extra"),
    "windows": out,
    "ratio": (ratio_dw + RATIO_PRIOR * RATIO_PRIOR_SPAN) / (ratio_ds + RATIO_PRIOR_SPAN),
    "ratioSpan": ratio_ds,
    "ratioSource": ratio_source,
  }


def poll_safely(pid, now, force, renew_login, shown=True):
  """A bug or a broken cache file for one AI must not blank the others."""
  try:
    return poll(pid, now, force, renew_login, shown)
  except Exception:
    return blank(pid, "internal")


def blank(pid, error):
  return {
    "id": pid, **PROVIDERS[pid], "ok": False, "error": error, "fetchedAt": 0, "plan": "",
    "windows": [], "extra": None, "ratio": RATIO_PRIOR, "ratioSpan": 0, "ratioSource": "prior",
  }


def run(force=False, renew=False, only=None, select=None):
  now = time.time()
  ids = [p for p in PROVIDERS if (only is None or p in only) and DETECTORS[p]()]
  try:
    with private_dir(CACHE_DIR) as folder:
      lock = os.fdopen(open_in(folder, "lock", os.O_WRONLY | os.O_CREAT), "w")
  except OSError:
    # The cache folder or the lock is a link or not ours: nothing is touched, nothing is asked.
    return {"selected": "", "providers": [blank(p, "cache") for p in ids]}
  with lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    migrate_legacy()
    if select:
      write_selected(select)  # under the lock: two bars may pick at once
    chosen = read_selected()
    selected = chosen if chosen in ids else (ids[0] if ids else "")
    # A forced refresh (a click) asks every AI; the timer favours the one on the bar.
    records = [poll_safely(p, now, force, renew, force or p == selected) for p in ids]
  return {"selected": selected, "providers": records}


def main(argv):
  select = None
  if "--select" in argv:
    index = argv.index("--select")
    select = argv[index + 1] if index + 1 < len(argv) else None
  only = None
  if "--providers" in argv:
    index = argv.index("--providers")
    names = argv[index + 1] if index + 1 < len(argv) else ""
    # Any case; names it does not know are dropped, and nothing known means
    # nothing shown, not everything.
    only = [n.strip().lower() for n in names.split(",") if n.strip().lower() in PROVIDERS]
  print(json.dumps(run("--force" in argv, renew="--renew" in argv, only=only, select=select)))


if __name__ == "__main__":
  main(sys.argv[1:])
