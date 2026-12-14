import asyncio
import hashlib
import json
import sqlite3
from collections import deque
from datetime import datetime
from pathlib import Path

import httpx
from rich.text import Text
from textual import events
from textual.app import App
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Static

from . import research
from .core import ET, PRESETS
from .demo import demo_scan
from .market import Market
from .opening import OpeningFeed
from .palette import Palette, noctalia_path, read_noctalia
from .profiles import CLASSIC, DEFAULTS, FIRST, LATE, PROFILES, shortlist
from .research import SYMBOL, VAULT, Store, atomic
from .views import (
    PAGES,
    Filters,
    Finder,
    Menu,
    Prompt,
    block,
    inspector,
    money,
    reader,
    setup_line,
    table_line,
    trend,
    value,
    when,
)


class Desk(App):
    TITLE = "ACMScreener"
    CSS = """
    Screen {background:$background;color:$foreground;}
    Static {height:auto;}
    #brand,#tabs,#status,#keys,#strip {height:1;padding:0 1;}
    #brand,#tabs,#keys {background:$surface;}
    #tabs {margin-bottom:1;}
    #strip {color:$desk-muted;}
    #content {height:1fr;}
    #grid {width:61%;height:100%;padding:0 1 0 0;}
    #scroll {width:1fr;height:100%;border-left:solid $desk-border;padding:0 2;scrollbar-size:1 1;}
    #scroll.focused {border-left:solid $primary;}
    #details {height:auto;}
    #status {color:$desk-muted;}
    ModalScreen {align:center middle;background:$background 65%;}
    .dialog {width:62;max-width:95%;height:auto;max-height:90%;background:$surface;
             border:round $primary;padding:1 2;}
    .dialog Label {color:$accent;height:auto;}
    .dialog .hint {color:$desk-muted;}
    OptionList {max-height:16;height:auto;background:$background;}
    #finder OptionList {max-height:50vh;}
    #finder Input {margin:1 0;}
    #filters {height:90%;}
    #filters VerticalScroll {height:1fr;}
    Input,Select {background:$background;color:$foreground;}
    Input:focus {border:tall $primary;}
    #error {color:$error;}
    """
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = (("ctrl+c", "quit", "Quit"),)

    def __init__(self, home=None, vault=VAULT, public=False, offline=False, demo=False):
        super().__init__()
        self.palette_path = noctalia_path()
        self.palette = Palette()
        self.register_theme(self.palette.theme("acmscreener"))
        self.theme = "acmscreener"
        self.refresh_palette()
        self.home = home or Path.home() / ".local/share/acmscreener"
        self.cache = (home / "cache") if home else Path.home() / ".cache/acmscreener"
        self.store = Store(self.home, vault)
        self.market = Market(self.cache / "daily", public or offline or demo)
        self.opening = OpeningFeed(self.market)
        self.demo = demo
        self.step = 0
        self.offline = offline or demo
        self.profiles = PROFILES.copy()
        for name, rules in self.store.get("profiles", {}).items():
            self.profiles.setdefault(name, rules)
        self.profile = FIRST if demo else self.store.get("profile", CLASSIC)
        if self.profile not in self.profiles:
            self.profile = CLASSIC
        self.watch = self.store.get("watch", {})
        self.presets = {**PRESETS, **self.store.get("presets", {})}
        self.preset = self.store.get("preset", "All liquid")
        self.filters = self.store.get("filters", {})
        if self.break_mode:
            self.filters = self.rules.get("filters", {})
            self.preset = ""
        self.last_attempt = None
        self.reports = self.store.latest()
        self.data = {}
        self.quotes = {}
        self.page = 0
        self.cursor = [""] * 4
        self.marked = {}
        self.mark_index = 0
        self.panel = False
        self.full = False
        self.tab = 0
        self.version = None
        self.search = [""] * 4
        self.inbox = "All"
        self.offset = 0
        self.jobs = deque()
        self.running = None
        self.failed = {}
        self.runner = None
        self.activity = ""
        self.last_error = ""
        self.refresh_task = None
        self.stale = True
        self.frozen = None
        self.row_map = {}
        self.anchor = None
        self.research_task = None
        self.watch_task = None
        self.live = {}

    def compose(self):
        yield Static(id="brand")
        yield Static(id="tabs")
        yield Static(id="strip")
        with Horizontal(id="content"):
            yield Static(id="grid")
            with VerticalScroll(id="scroll", can_focus=False):
                yield Static(id="details")
        yield Static(id="status")
        yield Static(id="keys")

    def on_mount(self):
        self.elements = {w.id: w for w in self.query(Static)}
        self.scroll = self.query_one("#scroll", VerticalScroll)
        self.read_cache()
        self.draw()
        self.call_after_refresh(self.draw)
        if not self.offline:
            self.refresh_scan()
            self.set_interval(90, self.poll)
            self.set_interval(2, self.minute_poll)
            self.set_interval(30, self.watch_poll)
        self.set_interval(5, self.tick)
        self.set_interval(2, self.refresh_palette)

    @property
    def rules(self):
        return self.profiles[self.profile]

    @property
    def break_mode(self):
        return self.rules["engine"] != "classic"

    @property
    def rolling(self):
        return self.rules["engine"] == "range"

    @property
    def screen_file(self):
        if not self.break_mode:
            return self.cache / "screen.json"
        identity = json.dumps([self.profile, self.rules, self.filters], sort_keys=True)
        key = hashlib.sha256(identity.encode()).hexdigest()[:16]
        return self.cache / "opening" / (key + ".json")

    def read_cache(self):
        self.data, self.quotes = {}, {}
        self.stale = True
        if self.demo:
            self.step = 0
            self.demo_refresh()
            return
        try:
            saved = json.loads(self.screen_file.read_text())
            self.load_data(saved)
        except (OSError, KeyError, TypeError, ValueError):
            self.data, self.quotes = {}, {}

    def demo_refresh(self):
        prev = self.data if self.step else {}
        self.load_data(demo_scan(prev, self.rules, self.filters, self.step))
        self.stale = False
        self.step = (self.step + 1) % 13

    def choose_profile(self, name):
        if name is None:
            return
        if self.refresh_task and not self.refresh_task.done():
            self.refresh_task.cancel()
        self.profile = name
        self.store.put("profile", name)
        self.filters = (
            self.rules.get("filters", {}) if self.break_mode else self.store.get("filters", {})
        )
        self.preset = "" if self.break_mode else self.store.get("preset", "All liquid")
        self.last_error = self.activity = self.search[0] = self.cursor[0] = ""
        self.last_attempt = self.opening.pool = None
        self.read_cache()
        self.set_page(0)
        if not self.demo:
            self.refresh_scan()

    def profile_menu(self):
        names = list(self.profiles)
        labels = [
            ("● " if name == self.profile else "  ") + name + " · " + self.profiles[name]["description"]
            for name in names
        ]
        self.push_screen(
            Finder("SCREENING PROFILES     ● Active", labels),
            lambda i: self.choose_profile(names[i]) if i is not None else None,
        )

    def remove_profile(self, choice):
        if choice == 1 and self.profile not in PROFILES:
            target = LATE if self.rolling else FIRST
            del self.profiles[self.profile]
            self.store.put("profiles", {n: r for n, r in self.profiles.items() if n not in PROFILES})
            self.choose_profile(target)

    def signal_history(self):
        entries = self.data.get("history", [])
        items = [
            f"{e['stamp'][11:16]} {e['symbol']:<7} {e['state']:<12} {e['reason']}"
            for e in reversed(entries)
        ]
        self.push_screen(
            Menu(
                self.profile.upper() + "   /   " + self.data.get("day", "") + "  ET",
                items or ["No transitions recorded"],
            )
        )

    def refresh_palette(self):
        try:
            palette = read_noctalia(self.palette_path)
        except FileNotFoundError:
            palette = Palette()
        except (OSError, ValueError, KeyError):
            return
        if palette == self.palette:
            return
        self.palette = palette
        previous = self.theme
        if palette == Palette():
            name = "acmscreener"
        else:
            # Textual re-applies CSS when the active theme name changes.
            name = "noctalia-alt" if previous == "noctalia" else "noctalia"
            self.register_theme(palette.theme(name))
        self.theme = name
        if previous != "acmscreener":
            self.unregister_theme(previous)
        self.draw()

    def tick(self):
        if (
            self.data
            and not self.demo
            and (datetime.now(ET) - datetime.fromisoformat(self.data["time"])).total_seconds()
            > (75 if self.break_mode else 240)
        ):
            self.stale = True
        self.draw()

    def on_resize(self, event):
        if hasattr(self, "elements"):
            self.call_after_refresh(self.draw)

    def minute_poll(self):
        if not self.break_mode or self.offline or (self.refresh_task and not self.refresh_task.done()):
            return
        now = datetime.now(ET)
        if now.second < 5 or self.last_attempt == now.isoformat()[:16]:
            return
        self.refresh_scan()

    def poll(self):
        if self.break_mode:
            return
        if not self.refresh_task or self.refresh_task.done():
            self.refresh_scan()

    def watch_poll(self):
        if self.page != 1 or self.offline or (self.watch_task and not self.watch_task.done()):
            return
        self.watch_task = asyncio.create_task(self.watch_refresh())

    async def watch_refresh(self):
        tickers = list(dict.fromkeys([self.symbol, *self.watch]))
        tickers = [s for s in tickers if s in self.watch][:15]
        self.live.update(await self.market.watch_quotes(tickers))
        self.draw()

    def watch_display(self, s):
        live = self.live.get(s)
        if not live:
            return ("—", "—", "Waiting" if not self.offline else "Offline")
        dt = datetime.fromisoformat(live["stamp"])
        age = (datetime.now(ET) - dt).total_seconds()
        state = "Recent" if live["realtime"] and 0 <= age < 180 else "Delayed" if age < 1200 else "Stale"
        return money(live["price"]), value(live["change"], "%", True), state + " " + dt.strftime("%H:%M")

    def refresh_scan(self):
        if self.demo:
            self.demo_refresh()
            self.draw()
            return
        if self.offline:
            return
        if self.refresh_task and not self.refresh_task.done():
            self.refresh_task.cancel()
        now = datetime.now(ET)
        self.last_attempt = now.isoformat()[:16] if now.second >= 5 else None
        self.refresh_task = asyncio.create_task(self.fetch())

    def progress(self, msg):
        self.activity = msg
        self.draw()

    async def fetch(self):
        try:
            path = self.screen_file
            if self.break_mode:
                data = await self.opening.scan(self.data, self.rules, self.filters, self.progress)
            else:
                data = await self.market.scan(
                    list(self.watch), dict(self.filters), self.progress, list(self.marked)
                )
            if path != self.screen_file:
                return
            old_count = len(self.data.get("history", [])) if data["day"] == self.data.get("day") else 0
            if self.break_mode and data["history"]:
                journal = self.home / "signals" / data["day"] / path.name
                atomic(
                    journal,
                    json.dumps(
                        {"profile": self.profile, "rules": self.rules, "events": data["history"]}
                    ),
                )
            atomic(path, json.dumps(data))
            self.load_data(data)
            if self.break_mode:
                new = [e["symbol"] for e in data["history"][old_count:] if e["state"] == "Triggered"]
                if new:
                    self.notify(self.profile + " · " + ", ".join(new), timeout=8)
            self.stale = False
            self.last_error = ""
        except asyncio.CancelledError:
            return
        except (
            httpx.HTTPError,
            OSError,
            sqlite3.Error,
            ValueError,
            LookupError,
            TypeError,
            ArithmeticError,
        ) as e:
            self.stale = True
            self.last_error = (
                str(e) if isinstance(e, ValueError) else f"{type(e).__name__} · {str(e)[:110]}"
            )
        self.progress("")

    def load_data(self, data):
        self.data = data
        self.quotes = {q["symbol"]: q for q in data["rows"]}
        self.quotes.update(data["indices"])
        for q in self.quotes.values():
            q["feed"] = data["feed"]
            q["scanned"] = data["time"]

    def status(self, s):
        if self.running and self.running["symbol"] == s:
            return "Running"
        if any(job["symbol"] == s for job in self.jobs):
            return "Queued"
        if s in self.failed:
            return "Failed"
        if s in self.reports:
            r = self.reports[s]
            if r["stamp"][:10] != str(datetime.now(ET).date()):
                return "Archive"
            return "Ready" if r["unread"] else r["status"].title()
        return "—"

    def symbols(self):
        if self.page == 0:
            symbols = (
                self.frozen
                if self.frozen is not None
                else [
                    q["symbol"]
                    for q in shortlist(self.data.get("rows", []), self.filters, self.rules["engine"])
                ]
            )
        elif self.page == 1:
            symbols = list(self.watch)
        elif self.page == 2:
            symbols = list(self.reports)
            if self.inbox == "Unread":
                symbols = [
                    s for s in symbols if self.reports[s]["unread"] or self.full and s == self.cursor[2]
                ]
            elif self.inbox != "All":
                symbols = [s for s in symbols if self.reports[s]["status"] == self.inbox.lower()]
        else:
            symbols = list(self.data.get("indices", {}))
        return [s for s in symbols if self.search[self.page] in s]

    @property
    def symbol(self):
        return self.cursor[self.page]

    def split_selection(self):
        skipped = [s for s in self.marked if self.status(s) in ("Queued", "Running")]
        reuse = [s for s in self.marked if s not in skipped and self.store.reusable(self.quotes.get(s))]
        new = [s for s in self.marked if s not in skipped + reuse]
        return new, reuse, skipped

    def selection(self):
        palette = self.palette
        new, reuse, pending = self.split_selection()
        t = Text(f"{len(self.marked)} SELECTED\n", style="bold " + palette.primary)
        t.append("  ".join(self.marked) + "\n", palette.bold)
        block(
            palette,
            t,
            "Sol Medium · intraday",
            f"{len(new)} new  ·  {len(reuse)} reusable  ·  {len(pending)} active",
        )
        if new:
            t.append("New   " + ", ".join(new) + "\n", palette.muted)
        if reuse:
            t.append("Saved " + ", ".join(reuse) + "\n", palette.muted)
        t.append("\n")
        for i, label in enumerate(self.choices(new)):
            t.append(
                (" › " if self.mark_index == i else "   ") + label + " \n",
                f"bold {palette.primary} on {palette.active}" if self.mark_index == i else palette.muted,
            )
        t.append("\nTab  Choose action\nEsc  Clear selection", palette.muted)
        return t

    def choices(self, new):
        return [
            f"Run {len(new)} Sol review" + ("s" if len(new) != 1 else "")
            if new
            else "Open saved reviews",
            "Add to watchlist",
            "Compare metrics",
            "Clear selection",
        ]

    def market_view(self):
        palette = self.palette
        t = Text("MARKET BRIEF\n", "bold " + palette.heading)
        d = self.data
        if d:
            t.append(f"{d['day']} · {d['session']} · ET\n", palette.muted)
            block(
                palette,
                t,
                "Coverage",
                f"{d['universe']:,} instruments · {d['matched']:,} matched\n"
                + (
                    d["status"]
                    if d.get("status")
                    else f"{len(d['rows'])} shortlisted incl. watchlist\n{d['missing']} missing ADV20"
                ),
            )
            extra = (
                "" if self.break_mode or self.demo else "\n" + (d.get("alpaca") or "Public data only")
            )
            block(palette, t, "Feed", d["feed"] + extra)
            block(
                palette,
                t,
                "Scheduled earnings · Nasdaq",
                "\n".join(f"{s:<7} {timing}  {eps}" for s, timing, eps in d["events"][:35])
                or "No calendar data",
            )
        return t

    def signal_log(self, t, width, remaining):
        history = self.data.get("history", [])
        if not history or remaining < 4 or self.page != 0 or not self.break_mode:
            return t
        p = self.palette
        t.append("\n\n  RECENT ACTIVITY   ", "bold " + p.heading)
        t.append("ET  ·  L full history", p.muted)
        for event in reversed(history[-min(5, remaining - 3) :]):
            line = Text(f"  {event['stamp'][11:16]}  ", p.muted)
            line.append(f"{event['symbol']:<8}", p.bold)
            state = event["state"]
            color = {"Watch": p.heading, "Triggered": p.primary, "Invalidated": p.down}.get(
                state, p.muted
            )
            line.append(f"{state:<13}", color)
            line.append(f"{event['side']}  {money(event['level'])}  ·  {event['reason']}", p.muted)
            line.truncate(width, overflow="ellipsis")
            t.append("\n")
            t.append_text(line)
        return t

    def grid_text(self, symbols, width, height):
        palette = self.palette
        t = Text(no_wrap=True, overflow="crop")
        self.row_map = {}
        if not symbols:
            msg = (
                "Loading market data…"
                if self.activity and not self.data
                else "No matches · F filters / Esc clears search"
            )
            if self.page == 0 and self.break_mode and not self.search[0]:
                msg = self.last_error or self.activity or self.data.get("status") or "No cached setups"
                if not self.last_error and (self.demo or self.data.get("matched")):
                    msg = "No fresh setups · L history · S profiles"
            if self.page == 1:
                msg = "Empty watchlist · + adds a ticker"
            elif self.page == 2:
                msg = "No reports · / search · F filter"
            return self.signal_log(
                Text("\n  " + msg, palette.muted, no_wrap=True, overflow="ellipsis"), width, height - 2
            )
        cursor = symbols.index(self.symbol)
        shown = max(1, height - 1)
        self.offset = min(
            max(0, len(symbols) - shown), max(0, min(self.offset, cursor), cursor - shown + 1)
        )
        if self.page == 1:
            heading = "  TICKER       LAST      MOVE   NASDAQ · ET      REVIEW"
            t.append(heading + ("     NOTE" if width >= 64 else ""), palette.muted)
        elif self.page == 2:
            t.append("  TICKER    PRIORITY   REVIEWED   SUMMARY", palette.muted)
        elif self.page == 0 and self.break_mode:
            t.append_text(setup_line(palette, width))
        else:
            t.append_text(table_line(palette, width))
        for pos, s in enumerate(symbols[self.offset : self.offset + shown], 1):
            self.row_map[pos] = s
            active = s == self.symbol
            t.append("\n")
            if self.page == 1:
                price, change, stamp = self.watch_display(s)
                line = Text("› " if active else "  ", palette.primary)
                line.append(f"{s:<7} {price:>9} ", palette.bold)
                line.append(f"{change:>9}   ", trend(palette, (self.live.get(s) or {}).get("change")))
                line.append(f"{stamp:<16} {self.status(s):<10} {self.watch.get(s, '')}", palette.muted)
                line.pad_right(max(0, width - line.cell_len))
                line.truncate(width, overflow="ellipsis")
                if active:
                    line.stylize("on " + palette.active)
            elif self.page == 2:
                r = self.reports[s]
                line = Text("› " if active else "  ", palette.primary)
                line.append(f"{s:<8} ", palette.bold).append(
                    f"{r['status'].upper():<9} ", palette.priority(r["status"])
                )
                line.append(f"{when(r):<9} ", palette.muted).append(
                    ("• " if r["unread"] else "") + " ".join(r["summary"].split())
                )
                line.pad_right(max(0, width - line.cell_len))
                line.truncate(width, overflow="ellipsis")
                if active:
                    line.stylize("on " + palette.active)
            elif self.page == 0 and self.break_mode:
                line = setup_line(
                    palette, width, s, self.quotes.get(s), s in self.marked, active, self.stale
                )
            else:
                line = table_line(
                    palette,
                    width,
                    s,
                    self.quotes.get(s),
                    self.status(s),
                    s in self.marked,
                    pos + self.offset,
                    active,
                )
            t.append_text(line)
        return self.signal_log(t, width, height - len(self.row_map) - 1)

    def draw(self):
        if not hasattr(self, "elements") or not self.is_running:
            return
        palette = self.palette
        width = self.size.width
        symbols = self.symbols()
        if self.symbol not in symbols and not (self.full and self.symbol):
            self.cursor[self.page] = symbols[0] if symbols else ""
        s = self.symbol
        q = self.quotes.get(s)
        report = self.version or self.reports.get(s)
        d = self.data

        def line(id, t):
            t.no_wrap = True
            t.overflow = "ellipsis"
            self.elements[id].update(t)

        top = Text("ACM", "bold " + palette.heading).append("SCREENER   ", palette.bold)
        if d:
            top.append(
                d["session"].upper() + " · " + d.get("asof", d["time"])[11:16] + " ET   ",
                palette.primary,
            )
            top.append(
                "STALE / CACHED" if self.stale else d["feed"],
                palette.down if self.stale else palette.muted,
            )
            if width > 99 and "SPY" in d["indices"]:
                spy = d["indices"]["SPY"]["change"]
                top.append("   SPY " + value(spy, "%", True), trend(palette, spy))
        if self.running:
            top.append(f"   Sol · {self.running['symbol']} +{len(self.jobs)}", palette.heading)
        line("brand", top)
        unread = sum(r["unread"] for r in self.reports.values())
        self.targets = {}
        pages = [
            (str(i + 1), name + (f" ({unread})" if i == 2 and unread else ""))
            for i, name in enumerate(PAGES)
        ]
        pages += [("ctrl+k", "Actions"), ("?", "Help"), ("q", "Quit")]
        line("tabs", self.action_bar("tabs", pages, width))
        strip = Text()
        if self.marked:
            new, reuse, busy = self.split_selection()
            strip.append(f"{len(self.marked)} selected  ", palette.primary)
            strip.append("Enter · " + self.choices(new)[self.mark_index] + "   ", palette.heading)
            strip.append(
                f"{len(reuse)} saved · {len(busy)} active  " + ", ".join(self.marked), palette.muted
            )
        elif self.page == 0:
            strip.append(f"▾ {self.profile}  ", "bold " + palette.heading)
            self.targets["strip"] = [(0, strip.cell_len, "s")]
            if self.break_mode and width >= 108:
                strip.append(
                    f"{self.rules['open_rvol']:g}× {'pace' if self.rolling else 'open'}  ·  {self.rules['near_atr']:g} ATR to level  ·  ",
                    palette.primary,
                )
            if self.preset:
                strip.append(f"{self.preset}  ", palette.primary)
            strip.append(
                f"{len(symbols)} results  ·  ≥ ${max(5, self.filters.get('price', 5)):g}  ·  ADV20 ≥ ${max(20, self.filters.get('adv', 20)):g}M",
                palette.muted,
            )
            for k, v in self.filters.items():
                if k not in ("adv", "price"):
                    strip.append(f"  {k} {v}", palette.primary)
        else:
            strip.append(
                ["", "Watchlist", self.inbox + " reviews", "Benchmarks & sectors"][self.page],
                palette.heading,
            )
            strip.append(f"   {len(symbols)} symbols", palette.muted)
        if self.search[self.page]:
            strip.append("   / " + self.search[self.page], palette.primary)
        line("strip", strip)
        compact = width < 104
        show_grid = not self.full and not (compact and self.panel)
        show_panel = self.full or self.panel or not compact
        grid = self.elements["grid"]
        grid.display = show_grid
        self.scroll.display = show_panel
        self.scroll.set_class(self.panel or self.full, "focused")
        grid_width = int(width * 0.61) if show_panel else width
        if show_grid:
            grid.styles.width = grid_width
            grid.update(self.grid_text(symbols, grid_width - 1, max(3, self.size.height - 6)))
        if show_panel:
            if self.marked:
                content = self.selection()
            elif self.page == 3:
                content = self.market_view()
            elif report and (self.page == 2 or self.full):
                content = reader(
                    palette, report, self.tab, self.store.history(s), self.store.thread(report["path"])
                )
            elif q or report:
                content = inspector(palette, q, report, self.watch.get(s), self.stale)
            elif self.page == 0 and self.break_mode:
                content = Text(self.profile.upper() + "\n", "bold " + palette.heading)
                block(
                    palette,
                    content,
                    "Watch window",
                    "10:30 ET to 10 min before close · rolling 20m"
                    if self.rolling
                    else "09:35–10:30 ET · first five-minute range",
                )
                block(
                    palette,
                    content,
                    "Rules",
                    f"Watch ≥ {self.rules['open_rvol']:g}× volume\n"
                    f"Range ≤ {self.rules['width_atr']:g} ATR · {'move' if self.rolling else 'gap'} ≤ {self.rules['gap_atr']:g} ATR\n"
                    f"Within {self.rules['near_atr']:g} ATR · break ≥ {self.rules['break_rvol']:g}×",
                )
                block(palette, content, "Controls", "S  Profiles    F  Edit and save\nL  Signal history")
                if not self.demo:
                    block(palette, content, "Data", "Alpaca SIP · fresh minute bars and quotes required")
            else:
                content = Text(
                    s + "\nWaiting for data" if s else "Select a ticker to inspect it.", palette.muted
                )
            if self.page == 1 and self.live.get(s) and not self.marked and not self.full:
                price, change, stamp = self.watch_display(s)
                w = self.live[s]
                lead = Text(f"NASDAQ   {price}  {change}   {stamp} ET\n", palette.primary)
                lead.append(
                    f"Bid {w['bid'] or '—'}   Ask {w['ask'] or '—'}\n\nSCAN SNAPSHOT\n", palette.muted
                )
                content = lead + content
            self.elements["details"].update(content)
            anchor = (
                self.page,
                s,
                self.tab,
                self.full,
                self.mark_index,
                bool(self.marked),
                report["path"] if report else "",
            )
            if self.anchor != anchor:
                self.scroll.scroll_home(animate=False)
                self.anchor = anchor
        status = self.activity or self.last_error or self.failed.get(s) or ""
        if not status and d.get("status"):
            status = d["status"]
        if not status and d:
            status = (
                f"{d['matched']:,} matched · {len(d['rows'])} checked · {d['missing']} missing ADV20"
            )
            if d.get("alpaca"):
                status += "  ·  " + d["alpaca"]
        if self.running:
            status = (
                f"Sol Medium · {self.running['symbol']} running · {len(self.jobs)} queued    X manage  "
                + status
            )
        elif self.page == 1 and not self.last_error and not self.activity:
            status = "Nasdaq quotes · 30s polling · focus + first 14  |  Space selects · + adds a ticker"
        line(
            "status",
            Text(status, palette.down if self.last_error or s in self.failed else palette.muted),
        )
        line("keys", self.action_bar("keys", self.shortcuts(), width))

    def action_bar(self, widget, actions, width):
        p = self.palette
        text = Text()
        self.targets[widget] = []
        for key, label in actions:
            legend = {
                "ctrl+k": "Ctrl+K",
                "escape": "Esc",
                "pagedown": "PgDn",
                "pageup": "PgUp",
                "left": "←",
                "right": "→",
                "home": "Home",
                "end": "End",
            }.get(key, key.capitalize())
            active = widget == "tabs" and key == str(self.page + 1)
            if width < 70 and widget == "tabs" and key == "ctrl+k":
                legend = "^K"
            if text.cell_len + len(legend) + len(label) + 3 > width - 2:
                break
            start = text.cell_len
            if active:
                text.append(f" {legend} {label} ", f"bold {p.on_primary} on {p.primary}")
            else:
                text.append(f" {legend} ", "bold " + p.primary)
                text.append(label + " ", p.foreground if widget == "keys" else p.muted)
            self.targets[widget].append((start, text.cell_len, key))
        return text

    def shortcuts(self):
        if self.marked:
            return [("tab", "Action"), ("enter", "Confirm"), ("space", "Toggle"), ("escape", "Clear")]
        back = [("escape", "Back")]
        scroll = [("pageup", "Up"), ("pagedown", "Down")]
        if self.full or self.panel:
            if self.symbol in self.reports and (self.full or self.page == 2):
                return (
                    back
                    + [
                        ("left", "Prev"),
                        ("right", "Next"),
                        ("/", "Discuss" if self.full else "Find"),
                        ("h", "History"),
                    ]
                    + scroll
                )
            return back + scroll + ([("space", "Select")] if self.page < 2 else [])
        if self.page == 3:
            return [("tab", "Brief"), ("r", "Refresh")] + back
        if self.page == 2:
            return [
                ("enter", "Read"),
                ("/", "Find"),
                ("f", "Filter"),
                ("h", "History"),
                ("left", "Prev"),
                ("right", "Next"),
            ] + back
        actions = (
            [("s", "Profiles"), ("f", "Edit"), ("l", "History") if self.break_mode else ("p", "Presets")]
            if self.page == 0
            else [("+", "Add"), ("n", "Note")]
        )
        actions += [
            ("/", "Find"),
            ("enter", "Open"),
            ("space", "Select"),
            ("w", "Unwatch" if self.symbol in self.watch else "Watch"),
            ("tab", "Details"),
        ]
        if not self.offline or self.demo:
            actions.append(("r", "Step" if self.demo else "Refresh"))
        if not self.symbol:
            actions = [(key, label) for key, label in actions if key not in ("enter", "space", "w", "n")]
        if self.search[self.page] or self.page:
            actions.insert(0, ("escape", "Clear" if self.search[self.page] else "Back"))
        return actions

    def action_menu(self):
        actions = list(self.shortcuts())
        if not self.marked:
            actions.extend((str(i + 1), "Go to " + name) for i, name in enumerate(PAGES))
            if self.page == 0 and self.profile not in PROFILES:
                actions.append(("d", "Remove saved profile"))
            if self.symbol and self.page < 3 and not self.offline:
                actions.append(("u", "Request a fresh review…"))
            if self.running or self.jobs:
                actions.append(("x", "Manage research queue"))
            actions.extend([("home", "First symbol"), ("end", "Last symbol")])
        actions += [("?", "Keyboard guide"), ("q", "Quit")]
        self.push_screen(
            Finder(
                "ACTIONS   /   " + PAGES[self.page],
                [f"{key.upper():<10}{label}" for key, label in actions],
            ),
            lambda index: self.run_key(actions[index][0]) if index is not None else None,
        )

    def open_report(self, r):
        self.full = True
        self.tab = 0
        self.version = r
        self.store.mark_read(r["path"])
        self.reports = self.store.latest()
        self.draw()

    def history_menu(self):
        versions = self.store.history(self.symbol)
        if versions:
            self.push_screen(
                Menu(
                    "REVIEW HISTORY · " + self.symbol,
                    [
                        f"{r['stamp'][:16].replace('T', ' ')}   {r['agent']}   {r['status']}"
                        for r in versions
                    ],
                ),
                lambda i: self.open_report(versions[i]) if i is not None else None,
            )

    def set_page(self, p):
        self.frozen = None
        self.page = p
        self.marked.clear()
        self.mark_index = 0
        self.panel = self.full = False
        self.tab = self.offset = 0
        self.version = None
        self.draw()
        self.watch_poll()

    def move(self, n):
        symbols = self.symbols()
        if not symbols:
            return
        index = symbols.index(self.symbol) if self.symbol in symbols else 0
        self.cursor[self.page] = symbols[max(0, min(len(symbols) - 1, index + n))]
        self.version = None
        if self.full and self.symbol in self.reports:
            self.open_report(self.reports[self.symbol])
        elif self.full:
            self.full = False
        self.draw()

    def toggle(self):
        s = self.symbol
        if not s or self.page > 1:
            return
        if not self.marked and self.page == 0:
            self.frozen = self.symbols()
        self.full = self.panel = False
        self.version = None
        if s in self.marked:
            del self.marked[s]
        else:
            self.marked[s] = True
        if not self.marked:
            self.frozen = None
        self.mark_index = 0
        self.draw()

    def select_action(self):
        if not self.marked:
            return
        new, reused, busy = self.split_selection()
        if self.mark_index == 1:
            for s in self.marked:
                self.watch.setdefault(s, "")
            self.save_watch()
        elif self.mark_index == 2:
            lines = []
            for s in self.marked:
                q = self.quotes.get(s)
                if q:
                    lines.append(
                        f"{s:<7} {value(q['change'], '%', True):>8} {value(q['rvol'], '×'):>8} {value(q['rs'], '', True):>8}  {q['sector']}"
                    )
            self.push_screen(Menu("Compare · Move     RVOL    vs SPY    Sector", lines or ["No data"]))
            return
        elif self.mark_index == 0:
            if new:
                if not self.enqueue(new):
                    return
            elif reused:
                self.cursor[self.page] = reused[0]
                self.open_report(self.reports[reused[0]])
            elif busy:
                self.manage_jobs()
        self.marked.clear()
        self.frozen = None
        self.mark_index = 0
        self.panel = False
        self.draw()

    def enqueue(self, syms, question="", report=None):
        if self.offline:
            self.notify("Offline mode · reviews and follow-ups are disabled")
            return False
        if not question and (
            self.stale or any(s not in self.quotes or self.quotes[s]["stale"] for s in syms)
        ):
            self.notify(
                "Refresh first. At least one selection has stale or missing market data.",
                severity="warning",
            )
            return False
        context = {
            s: round(q["change"], 2)
            for s, q in self.data.get("indices", {}).items()
            if not self.stale and not q["stale"]
        }
        for s in syms:
            if self.status(s) in ("Running", "Queued"):
                self.notify(s + " is already queued")
                continue
            old = report or self.reports.get(s)
            q = self.quotes.get(s) if not self.stale else None
            if q and q["stale"]:
                q = None
            if q and self.live.get(s):
                q = {**q, "separate_nasdaq_watch_quote": self.live[s]}
            self.jobs.append(
                {
                    "symbol": s,
                    "snapshot": q or {"symbol": s, "data": "No fresh scan"},
                    "context": context if not self.stale else {},
                    "question": question,
                    "previous": old["body"] if old else "",
                    "path": old["path"] if old else "",
                }
            )
            self.failed.pop(s, None)
        if not self.runner or self.runner.done():
            self.runner = asyncio.create_task(self.process_jobs())
        self.draw()
        return True

    async def process_jobs(self):
        while self.jobs:
            job = self.running = self.jobs.popleft()
            s = job["symbol"]
            self.draw()
            try:
                thread = [(m["question"], m["answer"]) for m in self.store.thread(job["path"])]
                self.research_task = asyncio.create_task(
                    research.review(
                        job["snapshot"], job["context"], job["previous"], job["question"], thread
                    )
                )
                result = await self.research_task
                if job["question"]:
                    self.store.reply(job["path"], job["question"], result["answer"])
                    if self.version and self.version["path"] == job["path"] and self.tab == 4:
                        self.call_after_refresh(self.scroll.scroll_end, animate=False)
                else:
                    self.store.save(job["snapshot"], result)
                    self.reports = self.store.latest()
                self.notify(f"{s} · " + ("Reply saved" if job["question"] else "Review ready"))
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                self.notify(s + " cancelled")
            except (OSError, sqlite3.Error, RuntimeError, ValueError, LookupError, TypeError) as exc:
                self.failed[s] = str(exc) or "Review timed out"
                self.notify(f"{s} · {self.failed[s]}", severity="error", timeout=8)
            finally:
                self.running = self.research_task = None
                self.draw()

    def manage_jobs(self):
        jobs = ([self.running] if self.running else []) + list(self.jobs)
        if not jobs:
            self.notify("Research queue is empty")
            return

        def cancel(i):
            if i is None:
                return
            job = jobs[i]
            if job is self.running and self.research_task:
                self.research_task.cancel()
            elif job in self.jobs:
                self.jobs.remove(job)
            self.draw()

        self.push_screen(
            Menu(
                "SOL MEDIUM · Choose a job to cancel",
                [("Running " if job is self.running else "Queued  ") + job["symbol"] for job in jobs],
            ),
            cancel,
        )

    def save_watch(self):
        self.store.put("watch", self.watch)
        self.draw()
        self.watch_poll()

    def add_symbol(self, text):
        if not text:
            return
        s = text.upper()
        if not SYMBOL.fullmatch(s):
            self.notify("Enter one US ticker", severity="warning")
            return
        self.watch.setdefault(s, "")
        self.cursor[1] = s
        self.search[1] = ""
        self.save_watch()
        self.refresh_scan()

    def note(self, s, text):
        if text is not None:
            self.watch[s] = text
            self.save_watch()

    def filter_changed(self, filters):
        if filters is None:
            return
        name = filters.pop("name", "")
        if self.break_mode:
            if name in PROFILES:
                self.notify("Choose a new profile name", severity="warning")
                return
            rules = {k: filters.pop(k) for k in DEFAULTS}
            name = name or (
                self.profile
                if self.profile not in PROFILES
                else "Custom Range Break"
                if self.rolling
                else "Custom First Break"
            )
            self.profiles[name] = dict(
                rules,
                engine=self.rules["engine"],
                description="Saved · " + filters.get("side", "both sides"),
                filters=filters,
            )
            self.store.put("profiles", {n: r for n, r in self.profiles.items() if n not in PROFILES})
            self.choose_profile(name)
            return
        if name in PRESETS and filters != PRESETS[name]:
            self.notify("Choose a different name for a custom preset")
            return
        if name and name not in PRESETS:
            saved = self.store.get("presets", {})
            saved[name] = filters
            self.store.put("presets", saved)
            self.presets.update(saved)
        self.filters = filters
        self.preset = name or ("Custom" if filters else "All liquid")
        self.store.put("filters", filters)
        self.store.put("preset", self.preset)
        self.search[0] = ""
        self.marked.clear()
        self.mark_index = 0
        self.frozen = None
        self.draw()
        self.refresh_scan()

    def filter_reports(self, i):
        if i is not None:
            self.inbox = ["All", "Unread", "Advance", "Watch", "Reject"][i]
            self.draw()

    def search_changed(self, v):
        if v is not None:
            self.search[self.page] = v.upper()
            self.draw()

    def enter(self):
        s = self.symbol
        if self.marked:
            self.select_action()
        elif self.page == 3:
            self.panel = not self.panel
        elif s:
            if self.full and self.tab == 3:
                self.history_menu()
            elif self.full and self.tab == 4:
                self.ask()
            elif s in self.reports:
                if not self.full:
                    self.open_report(self.reports[s])
            elif self.full or self.panel:
                self.toggle()
            else:
                self.full = True
        self.draw()

    def ask(self):
        r = self.version or self.reports.get(self.symbol)
        if r:
            self.tab = 4
            self.draw()
            self.push_screen(
                Prompt(
                    f"Ask Sol Medium · {r['symbol']} · Enter sends 1 request",
                    hint="Ask about this report…",
                ),
                lambda question: self.enqueue([r["symbol"]], question, r) if question else None,
            )

    def escape(self):
        if self.marked:
            self.marked.clear()
            self.frozen = None
            self.mark_index = 0
            self.panel = False
        elif self.full or self.panel:
            self.full = self.panel = False
            self.version = None
            self.tab = 0
        elif self.search[self.page]:
            self.search[self.page] = ""
        elif self.page != 0:
            self.set_page(0)
        self.draw()

    def on_click(self, event: events.Click):
        if self.screen is not self.screen_stack[0]:
            return
        x, y = event.screen_x, event.screen_y
        for widget, targets in self.targets.items():
            area = self.elements[widget].region
            if area.contains(x, y):
                for start, end, key in targets:
                    if start <= x - area.x - 1 < end:
                        self.run_key(key)
                        break
                return
        grid = self.elements["grid"]
        if grid.display and grid.region.contains(x, y):
            s = self.row_map.get(y - grid.region.y)
            if s:
                self.cursor[self.page] = s
                if x < 6 and self.page < 2:
                    self.toggle()
                elif event.chain >= 2 and not self.marked:
                    self.enter()
                self.draw()

    def on_key(self, event: events.Key):
        if len(self.screen_stack) > 1:
            return
        self.run_key(event.character if event.character in ("?", "/", "+") else event.key)
        event.stop()
        event.prevent_default()

    def run_key(self, k):
        s = self.symbol
        if k == "ctrl+k":
            self.action_menu()
        elif k in ("home", "end"):
            self.move((-1 if k == "home" else 1) * len(self.symbols()))
        elif k in ("1", "2", "3", "4"):
            self.set_page(int(k) - 1)
        elif k in ("q", "ctrl+c"):
            self.action_quit()
        elif k == "escape":
            self.escape()
        elif k == "enter":
            self.enter()
        elif k == "?":
            self.push_screen(
                Menu(
                    "ACMSCREENER · Keyboard guide",
                    [
                        "Ctrl+K  Search actions · click tabs and shortcuts",
                        "Home / End   First / last ticker",
                        "← →     Switch pages · review sections when open",
                        "1–4     Screener / Watchlist / Reviews / Market",
                        "↑ ↓     Move in list or scroll open details",
                        "J / K   Next / previous symbol",
                        "Space   Mark or unmark · Enter runs shown count",
                        "Tab     Cycle selection actions / show inspector",
                        "Enter   Open ticker or saved review",
                        "← →     Review sections · PgUp/PgDn scroll",
                        "/       Find ticker · inside a review ask Sol",
                        "H       Report history    X   Cancel a queued job",
                        "U       Request fresh review, even if cached",
                        "W       Toggle watch    + Add ticker    N Note",
                        "S       Screening profiles    L Signal history",
                        "D       Remove active custom profile",
                        "P       Classic presets    F Edit    R Refresh",
                        "Esc     Back or clear    Q Quit",
                        "Scores use reconstructed scales · see README",
                        "Shorts are research only · borrow unverified",
                    ],
                )
            )
        elif k == "space":
            self.toggle()
        elif k in ("tab", "shift+tab"):
            if self.marked:
                self.mark_index = (self.mark_index + (1 if k == "tab" else -1)) % 4
                self.panel = self.size.width < 104 and self.mark_index != 0
            elif not self.full:
                self.panel = not self.panel
        elif k in ("up", "down") and (self.full or self.panel) and not self.marked:
            self.scroll.scroll_relative(y=2 if k == "down" else -2, animate=False)
        elif k in ("up", "k", "down", "j"):
            self.move(1 if k in ("down", "j") else -1)
        elif k in ("left", "right") and (self.full or self.page == 2) and s in self.reports:
            self.tab = (self.tab + (1 if k == "right" else -1)) % 5
            if self.size.width < 104:
                self.full = True
        elif k in ("left", "right") and not (self.full or self.panel or self.marked):
            self.set_page((self.page + (1 if k == "right" else -1)) % len(PAGES))
        elif k in ("pagedown", "pageup"):
            if self.scroll.display and (self.panel or self.full or self.page >= 2):
                self.scroll.scroll_relative(
                    y=(self.scroll.size.height - 2) * (1 if k == "pagedown" else -1), animate=False
                )
            else:
                self.move((self.size.height - 7) * (1 if k == "pagedown" else -1))
        elif k == "x":
            self.manage_jobs()
        elif k == "r":
            self.refresh_scan()
        elif self.marked:
            return
        elif k == "u" and s and self.page != 3:
            self.push_screen(
                Menu(f"Fresh review · {s}", ["Cancel", "Run 1 Sol Medium request"]),
                lambda i: self.enqueue([s]) if i == 1 else None,
            )
        elif k == "h" and s:
            self.history_menu()
        elif k == "/":
            if self.full and s in self.reports:
                self.ask()
            else:
                self.push_screen(
                    Prompt("Filter by ticker", self.search[self.page], "Type part of a symbol"),
                    self.search_changed,
                )
        elif k == "+" or k == "insert":
            self.push_screen(Prompt("Add to watchlist", hint="Ticker"), self.add_symbol)
        elif k == "w" and s:
            if s in self.watch:
                del self.watch[s]
            else:
                self.watch[s] = ""
            self.save_watch()
        elif k == "n" and s:
            self.push_screen(
                Prompt("Watchlist note · " + s, self.watch.get(s, "")), lambda v: self.note(s, v)
            )
        elif k == "d" and self.page == 0 and self.profile not in PROFILES:
            self.push_screen(
                Menu("REMOVE SAVED PROFILE", ["Cancel", "Remove " + self.profile]), self.remove_profile
            )
        elif k == "s" and self.page == 0:
            self.profile_menu()
        elif k == "l" and self.page == 0 and self.break_mode:
            self.signal_history()
        elif k == "p" and self.page == 0 and self.break_mode:
            self.profile_menu()
        elif k == "p" and self.page == 0:
            names = list(self.presets)
            self.push_screen(
                Finder("SCREEN PRESETS", names),
                lambda i: (
                    self.filter_changed(dict(self.presets[names[i]], name=names[i]))
                    if i is not None
                    else None
                ),
            )
        elif k == "f" and self.page == 0:
            initial = dict(self.filters)
            if self.profile not in PROFILES:
                initial["name"] = self.profile
            self.push_screen(
                Filters(initial, self.rules if self.break_mode else None), self.filter_changed
            )
        elif k == "f" and self.page == 2:
            self.push_screen(
                Menu("REVIEW FILTER", ["All", "Unread", "Advance", "Watch", "Reject"]),
                self.filter_reports,
            )
        else:
            return
        self.draw()

    def action_quit(self):
        if self.running or self.jobs:
            self.push_screen(
                Menu("Research active", ["Continue working", "Cancel research and quit"]),
                lambda i: self.exit() if i == 1 else None,
            )
        else:
            self.exit()

    async def on_unmount(self):
        active = [t for t in (self.refresh_task, self.runner, self.watch_task) if t and not t.done()]
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)
        await self.market.client.aclose()
        self.store.db.close()
