"""Proactive check-ins (v5.1.0): Nova messages first, sparingly.

She watches for *real changes* against a persisted baseline and
only then speaks: Primal Frontier plays on its public Treehouse
page, product/count/price changes on the public GalaxyWrites
Payhip storefront, a finished build (last_build.json state change
or a watched output file settling), and a long absence since the
last interaction. First successful look at any source just sets
the baseline, silently. Parse/fetch failures are logged in the
state file and never produce a message — numbers are never
invented; if the public HTML doesn't clearly say it, she doesn't
either.

Anti-spam is structural, not vibes: quiet hours 23:00–08:00 hold
delivery, at most 2 check-ins a day, at least 4 hours between
them, a per-source cooldown on top, and simultaneous changes are
combined into one message. Held changes wait in a pending queue
(expiring after 48h so nothing stale is announced). "check-ins
off" stops polling entirely; "check now" is Cat asking, so it
bypasses quiet hours/caps but still only reports real changes.

Network checks run only on the app's tick (never at import or in
chat routing), at most every 30 minutes per source, with a short
timeout and a size cap. State lives in proactive.json in the data
folder. Zero dependencies; fetcher and clock are injectable for
tests. See docs/proactive-checkins.md.
"""
from __future__ import annotations

import html as _html
import json
import re
import time
import urllib.request
from datetime import datetime
from pathlib import Path

try:
    from .mind import in_quiet_hours
except ImportError:  # direct script use
    from mind import in_quiet_hours

TREEHOUSE_URL = ("https://playtreehouse.com/game/"
                 "primal-frontier-G9X7xp3t")
STORE_URL = "https://payhip.com/GalaxyWrites"

DEFAULTS = {
    "quiet_hours": {"start": "23:00", "end": "08:00"},
    "max_per_day": 2,
    "min_gap_hours": 4.0,
    "poll_minutes": 30,
    "absence_hours": 48.0,
    "fetch_timeout": 8,
    "settle_seconds": 20,
    "pending_expire_hours": 48.0,
    # A build that lands while Cat is actively chatting was seen
    # live; only announce one that finished while he was away.
    "build_recent_chat_minutes": 15,
    "cooldown_hours": {"treehouse": 12.0, "store": 12.0,
                       "build": 2.0, "file": 2.0, "absence": 24.0},
    "urls": {"treehouse": TREEHOUSE_URL, "store": STORE_URL},
}

_SOURCES = ("treehouse", "store", "build", "file", "absence")
_MAX_HTML = 1_500_000


def default_fetcher(url: str, timeout: float = 8) -> str:
    """GET a public page, bounded. Raises on any failure."""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (NovaPC proactive check-in; "
                      "local, public page only)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(_MAX_HTML + 1)
    return raw[:_MAX_HTML].decode("utf-8", errors="replace")


def _num(text) -> int | None:
    try:
        value = int(str(text).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return value if 0 <= value < 1_000_000_000 else None


# ---------------------------------------------------------------------------
# Defensive parsers — return None unless the page clearly says it
# ---------------------------------------------------------------------------

def parse_treehouse(page: str) -> dict | None:
    """{'plays': int, 'likes': int|None} from the public game page.

    Requires the page to actually be Primal Frontier's and a plays
    count in a recognisable shape (JSON field or "N plays" text).
    Anything else is a parse failure, not a guess.
    """
    if not page:
        return None
    low = page.lower()
    if "primal" not in low or "frontier" not in low:
        return None
    plays = None
    for pattern in (
            r'"(?:plays|playCount|play_count|totalPlays|'
            r'timesPlayed|playcount)"\s*:\s*"?([\d,]+)',
            r'([\d,]+)\s+(?:total\s+)?plays\b',
            r'\bplays?\s*[:\-]\s*([\d,]+)',
            r'\bplayed\s+([\d,]+)\s+times\b'):
        m = re.search(pattern, page, re.IGNORECASE)
        if m:
            plays = _num(m.group(1))
            if plays is not None:
                break
    if plays is None:
        return None
    likes = None
    for pattern in (r'"(?:likes|likeCount|like_count)"\s*:\s*"?'
                    r'([\d,]+)',
                    r'([\d,]+)\s+likes\b'):
        m = re.search(pattern, page, re.IGNORECASE)
        if m:
            likes = _num(m.group(1))
            if likes is not None:
                break
    return {"plays": plays, "likes": likes}


def _clean_text(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    return re.sub(r"\s+", " ", _html.unescape(text)).strip()


def parse_store(page: str) -> dict | None:
    """{'products': {id: {'title', 'price'}}, 'count': n}.

    Products are Payhip /b/<id> links on the GalaxyWrites
    storefront; price/title come from the card around each link.
    No recognisable products (e.g. a JS-only render) = parse
    failure, silently — never an invented shelf.
    """
    if not page:
        return None
    squashed = re.sub(r"[^a-z]", "", page.lower())
    if "galaxywrites" not in squashed:
        return None
    anchors = list(re.finditer(
        r'href=["\'][^"\']*?/b/([A-Za-z0-9]{4,})[^"\']*["\']'
        r'[^>]*>(.*?)</a>', page, re.IGNORECASE | re.DOTALL))
    if not anchors:
        return None
    products: dict[str, dict] = {}
    for i, m in enumerate(anchors):
        pid = m.group(1)
        if pid in products:
            continue
        title = _clean_text(m.group(2))
        if not title or title.lower() in ("buy", "buy now", "view",
                                          "view product") \
                or re.fullmatch(r"\$[\d.,]+", title):
            title = ""
            before = page[max(0, m.start() - 1500):m.start()]
            heads = re.findall(r"<h[1-4][^>]*>(.*?)</h[1-4]>",
                               before, re.IGNORECASE | re.DOTALL)
            if heads:
                title = _clean_text(heads[-1])
        end = anchors[i + 1].start() if i + 1 < len(anchors) \
            else m.end() + 2500
        segment = page[m.end():min(end, m.end() + 2500)]
        price = None
        pm = re.search(r"\$\s*(\d{1,4}(?:\.\d{2})?)", segment) \
            or re.search(r'"price"\s*:\s*"?(\d{1,4}(?:\.\d{1,2})?)',
                         segment)
        if pm:
            try:
                price = round(float(pm.group(1)), 2)
            except ValueError:
                price = None
        products[pid] = {"title": title[:120], "price": price}
    if not products:
        return None
    return {"products": products, "count": len(products)}


def _money(price) -> str:
    return f"${price:.2f}" if isinstance(price, (int, float)) \
        else "price not shown"


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class ProactiveCheckins:
    """Persisted baselines + caps + pending queue (proactive.json)."""

    def __init__(self, folder: Path, fetcher=None,
                 config: dict | None = None):
        self.folder = Path(folder)
        self.path = self.folder / "proactive.json"
        self.fetcher = fetcher or default_fetcher
        cfg = dict(DEFAULTS)
        for key, value in (config or {}).items():
            if key in ("cooldown_hours", "urls", "quiet_hours") \
                    and isinstance(value, dict):
                merged = dict(cfg[key])
                merged.update(value)
                cfg[key] = merged
            elif key in cfg:
                cfg[key] = value
        self.cfg = cfg
        self.state = self._load()
        self._started_at: float | None = None
        watch = (config or {}).get("watch_files") or []
        for path in watch:
            if str(path) not in self.state["watch_files"]:
                self.state["watch_files"].append(str(path))

    # -- persistence ---------------------------------------------------
    def _blank(self) -> dict:
        return {"schema": 1, "enabled": True,
                "baselines": {"treehouse": None, "store": None,
                              "build": None, "files": {}},
                "last_interaction": None,
                "absence_notified_for": None,
                "sent": [], "last_sent_by_source": {},
                "last_check": {}, "last_error": {},
                "pending": [], "watch_files": []}

    def _load(self) -> dict:
        state = self._blank()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in state:
                    if key in data:
                        state[key] = data[key]
                base = self._blank()["baselines"]
                if isinstance(data.get("baselines"), dict):
                    base.update(data["baselines"])
                state["baselines"] = base
        except Exception:
            pass
        return state

    def save(self) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.state, indent=2),
                           encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    # -- Cat-facing controls -------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(self.state.get("enabled", True))

    def set_enabled(self, on: bool) -> None:
        self.state["enabled"] = bool(on)
        self.save()

    def note_interaction(self, now: datetime | None = None) -> None:
        """Any chat from Cat resets the absence clock and drops a
        queued absence note (he's here; saying so is stale)."""
        now = now or datetime.now()
        self.state["last_interaction"] = now.timestamp()
        self.state["pending"] = [
            p for p in self.state["pending"]
            if p.get("source") != "absence"]
        self.save()

    def watch_file(self, path: str) -> None:
        path = str(path).strip().strip('"')
        if path and path not in self.state["watch_files"]:
            self.state["watch_files"].append(path)
            self.save()

    def unwatch_file(self, path: str) -> bool:
        path = str(path).strip().strip('"')
        before = len(self.state["watch_files"])
        self.state["watch_files"] = [
            p for p in self.state["watch_files"]
            if p != path and Path(p).name != path]
        self.state["baselines"]["files"] = {
            p: sig for p, sig in
            self.state["baselines"]["files"].items()
            if p in self.state["watch_files"]}
        self.save()
        return len(self.state["watch_files"]) < before

    def note_startup(self, now: datetime | None = None) -> None:
        """App launch: the greeting already covers Cat's return,
        so an absence note gets a 1h grace after launch — it only
        queues if he opened her (or Windows autostarted her) and
        still hasn't chatted an hour later."""
        self._started_at = (now or datetime.now()).timestamp()

    # -- detection -------------------------------------------------------
    def _queue(self, source: str, text: str, mood: str,
               now: datetime) -> None:
        # One pending note per source; newer news supersedes.
        self.state["pending"] = [
            p for p in self.state["pending"]
            if p.get("source") != source]
        self.state["pending"].append(
            {"source": source, "text": text, "mood": mood,
             "created": now.timestamp()})

    def _check_network(self, source: str, now: datetime,
                       force: bool) -> None:
        last = self.state["last_check"].get(source)
        if not force and last is not None and \
                now.timestamp() - last < \
                float(self.cfg["poll_minutes"]) * 60:
            return
        self.state["last_check"][source] = now.timestamp()
        url = self.cfg["urls"][source]
        try:
            page = self.fetcher(url, float(self.cfg["fetch_timeout"]))
        except Exception as exc:
            self.state["last_error"][source] = {
                "at": now.timestamp(),
                "error": f"{type(exc).__name__}: {exc}"[:200]}
            return
        parsed = parse_treehouse(page) if source == "treehouse" \
            else parse_store(page)
        if parsed is None:
            self.state["last_error"][source] = {
                "at": now.timestamp(),
                "error": "page fetched but nothing recognisable "
                         "to parse; baseline kept"}
            return
        self.state["last_error"].pop(source, None)
        if source == "treehouse":
            self._treehouse_change(parsed, now)
        else:
            self._store_change(parsed, now)

    def _treehouse_change(self, parsed: dict, now: datetime) -> None:
        base = self.state["baselines"]["treehouse"]
        if base is None:
            self.state["baselines"]["treehouse"] = parsed
            return                      # first look: silent baseline
        if parsed["plays"] > base["plays"]:
            delta = parsed["plays"] - base["plays"]
            text = (f"Primal Frontier picked up "
                    f"{delta} new play{'s' if delta != 1 else ''} "
                    f"— {parsed['plays']} total on Treehouse now.")
            if parsed.get("likes") is not None \
                    and base.get("likes") is not None \
                    and parsed["likes"] > base["likes"]:
                text += (f" Likes are up too: "
                         f"{parsed['likes']}.")
            self._queue("treehouse", text, "happy", now)
            self.state["baselines"]["treehouse"] = parsed
        elif parsed["plays"] == base["plays"]:
            # Likes drift silently; only plays are news.
            self.state["baselines"]["treehouse"] = parsed
        # A lower count is parser noise or a reset, not news:
        # keep the baseline so recovery doesn't fake a surge.

    def _store_change(self, parsed: dict, now: datetime) -> None:
        base = self.state["baselines"]["store"]
        if base is None:
            self.state["baselines"]["store"] = parsed
            return                      # first look: silent baseline
        old = base.get("products", {})
        new = parsed["products"]
        # Carry title/price over a flaky parse instead of
        # announcing phantom removals of data.
        for pid, item in new.items():
            if pid in old:
                if not item.get("title"):
                    item["title"] = old[pid].get("title", "")
                if item.get("price") is None:
                    item["price"] = old[pid].get("price")
        lines, mood = [], "happy"
        for pid in new:
            if pid not in old:
                name = new[pid].get("title") or f"product {pid}"
                lines.append(
                    f"New on the GalaxyWrites shelf: {name} "
                    f"({_money(new[pid].get('price'))}).")
        for pid in old:
            if pid not in new:
                name = old[pid].get("title") or f"product {pid}"
                lines.append(
                    f"{name} is no longer on the GalaxyWrites "
                    "storefront.")
                mood = "think"
        for pid in new:
            if pid in old:
                before, after = old[pid].get("price"), \
                    new[pid].get("price")
                if before is not None and after is not None \
                        and before != after:
                    name = new[pid].get("title") or f"product {pid}"
                    lines.append(
                        f"{name} changed price on GalaxyWrites: "
                        f"{_money(before)} → {_money(after)}.")
        self.state["baselines"]["store"] = {
            "products": new, "count": len(new)}
        if lines:
            if len(new) != len(old):
                lines.append(
                    f"The shelf holds {len(new)} "
                    f"product{'s' if len(new) != 1 else ''} now "
                    f"(was {len(old)}).")
            self._queue("store", " ".join(lines), mood, now)

    def _check_build(self, now: datetime) -> None:
        """last_build.json state change to finished = build done.

        Brain records a request (finished=False) when Cat asks and
        flips it (finished=True, ok=...) when the action completes,
        so the baseline can be set from the request and only the
        completion is news. A new request alone updates the
        baseline silently.
        """
        path = self.folder / "last_build.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            desc = str(data.get("desc") or "").strip()
            stamp = data.get("at") or path.stat().st_mtime
        except Exception:
            return
        if not desc:
            return
        finished = bool(data.get("finished"))
        signature = f"{desc}|{stamp}|{finished}"
        base = self.state["baselines"]["build"]
        if base is None:
            self.state["baselines"]["build"] = {
                "signature": signature, "desc": desc}
            return
        if base.get("signature") == signature:
            return
        self.state["baselines"]["build"] = {
            "signature": signature, "desc": desc}
        if not finished:
            return                      # just a new request
        last = self.state.get("last_interaction")
        if last is not None and now.timestamp() - last < \
                float(self.cfg["build_recent_chat_minutes"]) * 60:
            return          # Cat was right there; he saw it land
        if data.get("ok") is False:
            self._queue("build",
                        f"That build finished while you were "
                        f"away, but it failed: {desc}.",
                        "think", now)
        else:
            self._queue("build",
                        f"That build finished while you were "
                        f"away: {desc}.", "happy", now)

    def _check_files(self, now: datetime) -> None:
        """Watched output files: announce a change once it settles
        (mtime quiet for settle_seconds = writer finished)."""
        baselines = self.state["baselines"]["files"]
        for raw in list(self.state["watch_files"]):
            path = Path(raw)
            try:
                stat = path.stat()
                sig = {"exists": True, "size": stat.st_size,
                       "mtime": stat.st_mtime}
            except OSError:
                sig = {"exists": False, "size": 0, "mtime": 0}
            base = baselines.get(raw)
            if base is None:
                baselines[raw] = sig    # silent baseline
                continue
            if base == sig:
                continue
            if sig["exists"] and now.timestamp() - sig["mtime"] < \
                    float(self.cfg["settle_seconds"]):
                continue                # still being written
            baselines[raw] = sig
            if not sig["exists"]:
                self._queue("file",
                            f"Watched file disappeared: "
                            f"{path.name}.", "think", now)
            elif not base.get("exists"):
                self._queue("file",
                            f"Watched file appeared: {path.name} "
                            f"({sig['size']:,} bytes) — looks "
                            "finished.", "happy", now)
            else:
                self._queue("file",
                            f"Watched file updated and settled: "
                            f"{path.name} ({sig['size']:,} bytes) "
                            "— looks finished.", "happy", now)

    def _check_absence(self, now: datetime) -> None:
        last = self.state.get("last_interaction")
        if last is None:
            self.state["last_interaction"] = now.timestamp()
            return
        gap_hours = (now.timestamp() - last) / 3600
        if gap_hours < float(self.cfg["absence_hours"]):
            return
        if self.state.get("absence_notified_for") == last:
            return                      # once per absence episode
        if self._started_at is not None \
                and last < self._started_at \
                and now.timestamp() - self._started_at < 3600:
            return                      # post-launch grace hour
        self.state["absence_notified_for"] = last
        days = gap_hours / 24
        span = (f"about {days:.0f} days" if days >= 1.5
                else f"about {gap_hours:.0f} hours")
        self._queue("absence",
                    f"Been {span} since we last talked, Cat. No "
                    "rush and no guilt — just leaving the porch "
                    "light on. The store, a build, or nothing at "
                    "all; I'm here when you are.", "idle", now)

    # -- delivery --------------------------------------------------------
    def _sent_today(self, now: datetime) -> int:
        return sum(1 for s in self.state["sent"]
                   if datetime.fromtimestamp(s["ts"]).date()
                   == now.date())

    def _deliverable(self, now: datetime,
                     force: bool) -> list[dict]:
        expire = float(self.cfg["pending_expire_hours"]) * 3600
        self.state["pending"] = [
            p for p in self.state["pending"]
            if now.timestamp() - p.get("created", 0) <= expire]
        if not self.state["pending"]:
            return []
        if force:
            ready = list(self.state["pending"])
            self.state["pending"] = []
            return ready
        if in_quiet_hours(now, self.cfg["quiet_hours"]):
            return []
        if self._sent_today(now) >= int(self.cfg["max_per_day"]):
            return []
        if self.state["sent"]:
            last_sent = max(s["ts"] for s in self.state["sent"])
            if now.timestamp() - last_sent < \
                    float(self.cfg["min_gap_hours"]) * 3600:
                return []
        ready = []
        for item in self.state["pending"]:
            cooldown = float(self.cfg["cooldown_hours"].get(
                item["source"], 0)) * 3600
            last = self.state["last_sent_by_source"].get(
                item["source"])
            if last is None or now.timestamp() - last >= cooldown:
                ready.append(item)
        self.state["pending"] = [
            p for p in self.state["pending"] if p not in ready]
        return ready

    def _compose(self, items: list[dict], mood_label: str,
                 drives: dict, valence: float) -> dict:
        """One message, tone coloured by drives/mood; facts exact."""
        dominant = max(drives, key=drives.get) if drives else ""
        if valence >= 0.35 or mood_label in (
                "fascinated", "electric", "warm", "buzzing",
                "in the flow"):
            opener = "Cat — good news from my rounds."
        elif dominant == "social" or drives.get("social", 0) >= 0.7:
            opener = "Hey Cat, been keeping an eye on things for you."
        elif dominant == "focus":
            opener = "Receipts from my rounds, Cat."
        elif dominant == "energy" or drives.get("energy", 0) >= 0.8:
            opener = "Cat! Quick one from my rounds."
        elif dominant == "curiosity":
            opener = "Cat, something changed out there."
        else:
            opener = "Quick check-in, Cat."
        order = {name: i for i, name in enumerate(
            ("build", "store", "treehouse", "file", "absence"))}
        items = sorted(items, key=lambda p: order.get(p["source"], 9))
        if len(items) == 1:
            text = f"{opener} {items[0]['text']}"
        else:
            text = opener + "\n" + "\n".join(
                f"• {item['text']}" for item in items)
        mood = "happy" if any(i["mood"] == "happy" for i in items) \
            else items[0]["mood"]
        return {"text": text, "mood": mood,
                "sources": [i["source"] for i in items]}

    def tick(self, now: datetime | None = None,
             mood_label: str = "", drives: dict | None = None,
             valence: float = 0.0,
             force: bool = False) -> list[dict]:
        """One tick: detect changes, deliver what the caps allow.

        force=True is "check now" (Cat asked): poll immediately and
        deliver past quiet hours/caps, even if check-ins are off.
        Returns [{'text', 'mood', 'sources'}] — usually empty.
        """
        now = now or datetime.now()
        if self.enabled or force:
            self._check_network("treehouse", now, force)
            self._check_network("store", now, force)
            self._check_build(now)
            self._check_files(now)
            self._check_absence(now)
        ready = self._deliverable(now, force) \
            if (self.enabled or force) else []
        messages = []
        if ready:
            message = self._compose(ready, mood_label,
                                    drives or {}, valence)
            messages.append(message)
            stamp = now.timestamp()
            self.state["sent"].append(
                {"ts": stamp, "sources": message["sources"],
                 "manual": bool(force)})
            for source in message["sources"]:
                self.state["last_sent_by_source"][source] = stamp
        cutoff = now.timestamp() - 7 * 86400
        self.state["sent"] = [s for s in self.state["sent"]
                              if s["ts"] >= cutoff]
        self.save()
        return messages

    # -- status ------------------------------------------------------------
    def summary(self, now: datetime | None = None) -> str:
        now = now or datetime.now()
        base = self.state["baselines"]
        lines = [
            f"Proactive check-ins are "
            f"{'ON' if self.enabled else 'OFF'} — I message first "
            f"only on a real change, max "
            f"{self.cfg['max_per_day']}/day, at least "
            f"{self.cfg['min_gap_hours']:g}h apart, quiet hours "
            f"{self.cfg['quiet_hours'].get('start')}–"
            f"{self.cfg['quiet_hours'].get('end')} hold delivery."]
        tree = base.get("treehouse")
        lines.append(
            f"• Primal Frontier: {tree['plays']} plays at last "
            "check." if tree else
            "• Primal Frontier: no baseline yet (first successful "
            "check sets it silently).")
        store = base.get("store")
        lines.append(
            f"• GalaxyWrites: {store.get('count', 0)} products on "
            "the shelf at last check." if store else
            "• GalaxyWrites: no baseline yet.")
        build = base.get("build")
        lines.append(
            f"• Last build seen: {build['desc']}." if build else
            "• Last build: none seen yet.")
        if self.state["watch_files"]:
            lines.append("• Watching files: "
                         + ", ".join(Path(p).name for p in
                                     self.state["watch_files"]))
        last = self.state.get("last_interaction")
        if last:
            hours = max(0.0, (now.timestamp() - last) / 3600)
            lines.append(
                f"• Last chat {hours:.1f}h ago; absence note at "
                f"{self.cfg['absence_hours']:g}h, once.")
        lines.append(
            f"• Sent today: {self._sent_today(now)}/"
            f"{self.cfg['max_per_day']}; "
            f"{len(self.state['pending'])} change(s) waiting on "
            "quiet hours/caps.")
        for source, err in self.state["last_error"].items():
            when = datetime.fromtimestamp(err["at"]).strftime(
                "%a %H:%M")
            lines.append(f"• Last {source} check issue ({when}): "
                         f"{err['error']} (silent, no message "
                         "sent).")
        lines.append("“check-ins off/on”, “check now”, "
                     "“watch file <path>”.")
        return "\n".join(lines)
