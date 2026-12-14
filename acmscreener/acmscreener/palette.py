"""Adapt the terminal interface to Noctalia's generated Kitty palette."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from textual.color import Color
from textual.theme import Theme


@dataclass(frozen=True)
class Palette:
    background: str = "#0d131b"
    foreground: str = "#edf3fc"
    surface: str = "#1a2431"
    border: str = "#304154"
    active: str = "#173648"
    primary: str = "#65dbea"
    on_primary: str = "#101620"
    heading: str = "#ffc06c"
    muted: str = "#a0b2c6"
    up: str = "#76d9b3"
    down: str = "#fa929d"

    @property
    def bold(self):
        return "bold " + self.foreground

    def priority(self, status):
        return {"advance": self.primary, "watch": self.heading}.get(status, self.muted)

    def theme(self, name):
        return Theme(
            name=name,
            dark=Color.parse(self.background).brightness < 0.5,
            background=self.background,
            foreground=self.foreground,
            surface=self.surface,
            panel=self.surface,
            primary=self.primary,
            accent=self.heading,
            success=self.up,
            error=self.down,
            warning=self.heading,
            variables={
                "desk-border": self.border,
                "desk-muted": self.muted,
            },
        )


def noctalia_path():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "kitty/themes/noctalia.conf"


def read_noctalia(path):
    colors = dict(re.findall(r"(?m)^([\w]+)[ \t]+(#[\da-fA-F]{6})[ \t]*$", path.read_text()))
    background, foreground = colors["background"], colors["foreground"]
    primary = colors["active_tab_background"]
    bg = Color.parse(background)
    return Palette(
        background=background,
        foreground=foreground,
        surface=bg.blend(Color.parse(foreground), 0.07).hex6,
        border=colors["inactive_border_color"],
        active=bg.blend(Color.parse(primary), 0.16).hex6,
        primary=primary,
        on_primary=colors["active_tab_foreground"],
        heading=colors["color4"],
        muted=colors["color7"],
        up=colors["color2"],
        down=colors["color1"],
    )
