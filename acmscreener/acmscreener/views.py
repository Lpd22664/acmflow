"""Keyboard forms and responsive terminal rendering."""

from datetime import datetime
from math import isfinite
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList, Select

from .core import ET, WEIGHTS
from .profiles import DEFAULTS
from .research import parse

PAGES = ("Screener", "Watchlist", "Reviews", "Market")


class Prompt(ModalScreen):
    def __init__(self, title, initial="", hint=""):
        super().__init__()
        self.label, self.initial, self.hint = title, initial, hint

    def compose(self):
        with Vertical(classes="dialog"):
            yield Label(self.label, markup=False)
            yield Input(value=self.initial, placeholder=self.hint, max_length=600)
            yield Label("Enter  Accept     Esc  Cancel", classes="hint")

    def on_input_submitted(self, event):
        self.dismiss(event.value.strip())

    def key_escape(self):
        self.dismiss(None)


class Menu(ModalScreen):
    def __init__(self, title, items):
        super().__init__()
        self.title_text, self.items = title, items

    def compose(self):
        with Vertical(classes="dialog"):
            yield Label(self.title_text, markup=False)
            yield OptionList(*(Text(s) for s in self.items))
            yield Label("↑ ↓  Move     Enter  Choose     Esc  Back", classes="hint")

    def on_option_list_option_selected(self, event):
        self.dismiss(event.option_index)

    def key_escape(self):
        self.dismiss(None)


class Filters(ModalScreen):
    fields: ClassVar[dict[str, str]] = {
        "price": "Min price $ · floor 5",
        "max_price": "Max price $",
        "adv": "Min ADV20 $m · floor 20",
        "gap": "Min absolute gap %",
        "rvol": "Min relative volume ×",
        "cap_min": "Min cap $m",
        "cap_max": "Max cap $m · exclusive",
        "sector": "Sector contains",
        "name": "Save as preset · optional",
    }

    def __init__(self, initial, rules=None):
        super().__init__()
        self.initial = initial
        self.rules = rules
        if rules:
            self.fields = {
                "open_rvol": "Opening relative volume × · minimum",
                "break_rvol": "Break relative volume × · minimum",
                "gap_atr": "Absolute gap · maximum ATR",
                "width_atr": "Opening range · maximum ATR",
                "near_atr": "Distance and extension · maximum ATR",
                "spread_pct": "Spread · maximum %",
                **self.fields,
                "name": "Profile name · reuse to update or change to save a copy",
            }
            if rules.get("engine") == "range":
                self.fields.update(
                    open_rvol="Watch volume pace × · minimum",
                    gap_atr="Move from previous close · maximum ATR",
                    width_atr="20m range · maximum ATR",
                )
                self.fields.pop("gap")
            self.initial = {**rules, **initial}

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="filters"):
            yield Label("SCREEN FILTERS     Tab to move · Enter to apply")
            with VerticalScroll():
                for field, options in [
                    ("side", ["Long", "Short"]),
                    ("session", ["Pre", "Opening", "Intraday", "Post", "Closed"]),
                ]:
                    if self.rules and field == "session":
                        continue
                    yield Select(
                        [(f"{field.title()} · {value or 'Any'}", value) for value in [""] + options],
                        id=field,
                        value=self.initial.get(field, ""),
                        compact=True,
                        allow_blank=False,
                    )
                for field, label in self.fields.items():
                    yield Label(label, classes="hint")
                    yield Input(
                        value=str(self.initial.get(field, "")), id=field, compact=True, max_length=40
                    )
                yield Button("Apply", variant="primary")
            yield Label("Esc  Cancel", id="error")

    def key_escape(self):
        self.dismiss(None)

    @on(Input.Submitted)
    @on(Button.Pressed)
    def apply_changes(self):
        filters = {}
        try:
            for key in ("side",) if self.rules else ("side", "session"):
                v = self.query_one("#" + key, Select).value
                if v:
                    filters[key] = v
            for k in self.fields:
                val = self.query_one("#" + k, Input).value.strip()
                if val:
                    if k in ("sector", "name"):
                        filters[k] = val
                    else:
                        n = float(val)
                        if not isfinite(n) or n < 0:
                            raise ValueError()
                        filters[k] = n
            if self.rules and any(filters.get(k, 0) <= 0 for k in DEFAULTS):
                raise ValueError()
            if filters.get("price", 5) > filters.get("max_price", float("inf")) or filters.get(
                "cap_min", 0
            ) >= filters.get("cap_max", float("inf")):
                raise ValueError()
        except ValueError:
            self.query_one("#error", Label).update("Check numeric values and min / max.")
            return
        self.dismiss(filters)


def value(n, suffix="", sign=False):
    return "—" if n is None else (f"{n:+.2f}" if sign else f"{n:.2f}") + suffix


def money(n):
    if n is None:
        return "—"
    for divisor, unit in [(1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")]:
        if abs(n) >= divisor:
            return f"${n / divisor:.1f}{unit}"
    return f"${n:.2f}"


def trend(palette, n):
    return palette.muted if n is None or n == 0 else palette.up if n > 0 else palette.down


def when(report):
    dt = datetime.fromisoformat(report["stamp"]).astimezone(ET)
    return dt.strftime("%H:%M" if dt.date() == datetime.now(ET).date() else "%d %b %y")


def block(palette, t, title, content):
    t.append("\n" + title.upper() + "\n", "bold " + palette.heading)
    t.append(str(content).strip() + "\n", palette.foreground)


def inspector(palette, q, report, note, old=False):
    t = Text()
    symbol = q["symbol"] if q else report["symbol"] if report else ""
    t.append(symbol + "  ", "bold " + palette.primary)
    if q:
        t.append(q["name"] + "\n", palette.bold)
        t.append(q["sector"] + " · " + money(q["cap"]) + "\n", palette.muted)
        t.append("\n" + money(q["price"]) + "   ", palette.bold)
        t.append(value(q["change"], "%", True) + "   " + q["side"] + "\n", trend(palette, q["change"]))
        if old or q["stale"]:
            t.append("CACHED / STALE\n", palette.down)
        t.append(f"{q['session']} · {q['feed']}\n", palette.muted)
        if q.get("stamp_kind") and q.get("stamp"):
            t.append(f"{q['stamp_kind']} · {q['stamp'][11:16]} ET\n", palette.muted)
        if q.get("iex"):
            t.append(f"IEX last  {money(q['iex'][0])} · {q['iex'][1][11:19]} ET\n", palette.primary)
        if q["side"] == "Short":
            t.append("Borrow unverified · research only\n", palette.heading)
    if q and q.get("state"):
        setup_details(palette, t, q, old)
    if note:
        block(palette, t, "Watch note", note)
    if report:
        block(
            palette,
            t,
            f"{report['agent']} · {when(report)} · {report['status']}",
            report["summary"][:340],
        )
    if q:
        t.append("\nMARKET DATA\n", "bold " + palette.heading)
        for key, v in [
            ("Gap", value(q["gap"], "%", True)),
            ("RVOL", value(q["rvol"], "×")),
            ("vs SPY", value(q["rs"], " pp", True)),
            ("ADV20", money(q["adv"])),
            ("20m turnover" if q.get("rolling") else "Turnover", money(q["dollars"])),
            ("20m VWAP" if q.get("rolling") else "VWAP", money(q["vwap"])),
            ("ATR", money(q["atr"])),
            ("Range / ATR", value(q["expansion"], "×")),
        ]:
            t.append(f"{key:<15}", palette.muted).append(v + "\n", palette.foreground)
        t.append(f"RVOL · {q['rv_kind']}\n", palette.muted)
        if q["score"] is not None:
            t.append(f"\nSCORE   {q['score']:.1f} / 100\n", "bold " + palette.heading)
            for k, v in q["parts"].items():
                t.append(f"{k:<21}", palette.muted).append(
                    ("—" if v is None else f"{v:g}") + f" / {WEIGHTS[k]}\n"
                )
            if q["coverage"] < 100:
                t.append(f"Partial inputs · {q['coverage']} pts covered\n", palette.heading)
    return t


def reader(palette, report, tab, history, thread):
    t = Text()
    t.append(report["symbol"] + "   ", "bold " + palette.primary).append(
        report["status"].upper() + "   ", palette.priority(report["status"])
    )
    t.append(f"{report['agent'].title()} · {report['stamp'][:16].replace('T', ' ')} ET\n", palette.muted)
    sections = parse(report["body"])
    for i, name in enumerate(["Summary", "Full", "Sources", "History", "Discuss"]):
        t.append(
            " " + name + " ",
            f"bold {palette.on_primary} on {palette.primary}" if i == tab else palette.muted,
        )
    t.append("\n")
    if tab == 0:
        for key in (
            "Summary",
            "Catalyst",
            "Why Today",
            "Confidence",
            "First rejection",
            "First Rejection",
            "Outlook",
            "What to watch",
            "Changes",
        ):
            if sections.get(key):
                block(palette, t, key, sections[key])
        if "insufficient_evidence" in sections.get("Forecast", ""):
            block(palette, t, "Forecast", "Insufficient evidence")
    if tab == 1:
        for key, content in sections.items():
            if key != "Status":
                block(palette, t, key, content.replace("**", ""))
    if tab == 2:
        block(palette, t, "Sources", sections.get("Sources", "No sources recorded"))
    if tab == 3:
        t.append("\nH  Open a previous version\n", palette.primary)
        for r in history:
            marker = "› " if r["path"] == report["path"] else "  "
            t.append(
                "\n" + marker + r["stamp"][:16].replace("T", " ") + f"  {r['agent']}  {r['status']}\n",
                palette.heading,
            )
            t.append(r["summary"][:150] + "\n")
    if tab == 4:
        t.append("\n/  Ask Sol Medium about this report\n", palette.primary)
        for m in thread:
            block(palette, t, "You", m["question"])
            block(palette, t, "Sol", m["answer"])
    return t


def table_line(palette, width, symbol="", q=None, review="", checked=False, index=0, active=False):
    header = not symbol
    text = Text(no_wrap=True, overflow="crop")
    text.append("  " if header else "› " if active else "  ", palette.primary)
    text.append(
        "    " if header else "[×] " if checked else "[ ] ",
        palette.primary if checked else palette.muted,
    )
    if width >= 66:
        text.append(" #  " if header else f"{index:2}  ", palette.muted)
    text.append("Ticker  " if header else f"{symbol:<8}", palette.muted if header else palette.bold)
    q = q or {}
    cells = [
        ("Last", money(q.get("price")), 10, palette.foreground, 53),
        ("Move", value(q.get("change"), "%", True), 9, trend(palette, q.get("change")), 0),
        ("Gap", value(q.get("gap"), "%", True), 9, trend(palette, q.get("gap")), 73),
        ("RVOL", value(q.get("rvol"), "×"), 8, palette.foreground, 40),
        ("vs SPY", value(q.get("rs"), "", True), 8, trend(palette, q.get("rs")), 87),
        ("Score", f"{q['score']:.1f}" if q.get("score") is not None else "—", 7, palette.heading, 0),
        (
            "Review",
            review,
            10,
            palette.primary
            if review in ("Ready", "Running", "Queued")
            else palette.down
            if review == "Failed"
            else palette.muted,
            49,
        ),
    ]
    for label, v, n, c, minimum in cells:
        if width >= minimum:
            text.append((label if header else v).rjust(n), palette.muted if header else c)
    text.pad_right(max(0, width - text.cell_len))
    text.truncate(width)
    if active:
        text.stylize("on " + palette.active)
    return text


def setup_line(palette, width, symbol="", q=None, checked=False, active=False, cached=False):
    header = not symbol
    q = q or {}
    t = Text(no_wrap=True, overflow="crop")
    t.append("  " if header else "› " if active else "  ", palette.primary)
    t.append("    " if header else "[×] " if checked else "[ ] ", palette.muted)
    t.append(f"{symbol or 'Ticker':<8}", palette.muted if header else palette.bold)
    state = "Cached" if cached else q.get("state", "Ended")
    color = (
        palette.heading
        if state == "Watch"
        else palette.primary
        if state == "Triggered"
        else palette.muted
    )
    fields = [
        ("State", state, 10, 0, color),
        ("Side", q.get("side", "—"), 6, 40, palette.up if q.get("side") == "Long" else palette.down),
        ("Last", money(q.get("price")), 10, 58, palette.foreground),
        ("Level", money(q.get("level")), 10, 34, palette.bold),
        ("Dist", money(abs(q["distance"])) if "distance" in q else "—", 9, 67, palette.foreground),
        ("RVOL", value(q.get("rvol"), "×"), 8, 48, palette.foreground),
        ("Age", f"{q['age']}m" if "age" in q else "—", 5, 72, palette.muted),
    ]
    for label, v, n, minimum, style in fields:
        if width >= minimum:
            t.append((label if header else v).rjust(n), palette.muted if header else style)
    t.pad_right(max(0, width - t.cell_len))
    t.truncate(width)
    if active:
        t.stylize("on " + palette.active)
    return t


def setup_details(palette, t, q, old):
    title = "LAST OBSERVATION" if old else q["state"].upper()
    block(palette, t, title, f"{q['reason']} · {q['age']}m since watch")
    for label, v in [
        ("Level", money(q["level"])),
        ("Distance", money(abs(q["distance"])) + (" past" if q["distance"] < 0 else " away")),
        ("First seen", q["first_seen"][11:16] + " ET"),
        ("Expires", q["expires"][11:16] + " ET"),
        (
            "20m range" if q.get("rolling") else "Opening range",
            money(q["low5"]) + " – " + money(q["high5"]),
        ),
        ("Watch pace" if q.get("rolling") else "Opening RVOL", value(q["opening_rvol"], "×")),
        ("Rolling 5m", value(q["rvol"], "×")),
        ("vs " + q["etf"], value(q["sector_rs"], " pp", True)),
        ("20m VWAP" if q.get("rolling") else "VWAP", money(q["vwap"])),
        ("ATR14", money(q["atr"])),
        ("Bid / ask", money(q["bid"]) + " / " + money(q["ask"])),
        ("Quote", q["quote_time"][11:19] + " ET"),
    ]:
        t.append(f"{label:<15}", palette.muted).append(v + "\n", palette.foreground)
    block(
        palette,
        t,
        "Invalidation",
        "Close back inside the range"
        if q["state"] == "Triggered"
        else "Lost VWAP or sector alignment, failed break, or moved away",
    )


class Finder(ModalScreen):
    """Filter by label, keep the selection mapped to the original action."""

    BINDINGS: ClassVar = [
        ("escape", "cancel", "Back"),
        ("up", "step(-1)", "Previous"),
        ("down", "step(1)", "Next"),
    ]

    def __init__(self, title, items):
        super().__init__()
        self.heading = title
        self.items = items
        self.matches = list(range(len(items)))

    def compose(self):
        with Vertical(classes="dialog", id="finder"):
            yield Label(self.heading, markup=False)
            yield Input(placeholder="Type to filter…", compact=True)
            yield OptionList(*(Text(label) for label in self.items))
            yield Label("↑ ↓  Move    Enter  Choose    Esc  Cancel", classes="hint", id="guide")

    def on_mount(self):
        self.query_one(Input).focus()

    def on_input_changed(self, event):
        words = event.value.casefold().split()
        self.matches = [
            i for i, label in enumerate(self.items) if all(word in label.casefold() for word in words)
        ]
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options([Text(self.items[i]) for i in self.matches])
        options.highlighted = 0 if self.matches else None
        self.query_one("#guide", Label).update(
            "↑ ↓  Move    Enter  Choose    Esc  Cancel"
            if self.matches
            else "No matches · change search or press Esc"
        )

    def action_step(self, delta):
        options = self.query_one(OptionList)
        if self.matches:
            options.highlighted = ((options.highlighted or 0) + delta) % len(self.matches)

    def action_cancel(self):
        self.dismiss(None)

    def on_input_submitted(self):
        index = self.query_one(OptionList).highlighted
        if index is not None and self.matches:
            self.dismiss(self.matches[index])

    def on_option_list_option_selected(self, event):
        self.dismiss(self.matches[event.option_index])
