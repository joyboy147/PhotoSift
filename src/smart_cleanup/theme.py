"""Selectable colour themes for the Tk/ttk GUI.

The app always starts with the platform's default ("System default") look.
"Light" and "Dark" are custom ttk themes the person can switch to from the
Theme box at the top right.
"""

from __future__ import annotations

import subprocess
import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

SYSTEM = "system"
LIGHT = "light"
DARK = "dark"
THEME_LABELS = {SYSTEM: "System default", LIGHT: "Light", DARK: "Dark"}
_LABEL_TO_THEME = {label: name for name, label in THEME_LABELS.items()}

_CUSTOM_THEME_IDS = {LIGHT: "smart_cleanup_light", DARK: "smart_cleanup_dark"}

PALETTES: dict[str, dict[str, str]] = {
    SYSTEM: {
        "bg": "#d9d9d9",
        "active_bg": "#ececec",
        "field": "#ffffff",
        "fg": "#000000",
        "accent": "#4a6984",
        "accent_fg": "#ffffff",
        "disabled_fg": "#a3a3a3",
        "warning_fg": "#8a3d00",
        "preview_bg": "#d9d9d9",
        "preview_fg": "#000000",
    },
    LIGHT: {
        "bg": "#f5f6f8",
        "surface": "#ffffff",
        "surface_alt": "#e9ebef",
        "field": "#ffffff",
        "border": "#c5c9d0",
        "fg": "#1f2328",
        "fg_muted": "#59636e",
        "accent": "#2f6fdd",
        "accent_fg": "#ffffff",
        "active_bg": "#dde1e7",
        "disabled_fg": "#9aa0a8",
        "warning_fg": "#9a4a00",
        "preview_bg": "#eceef1",
        "preview_fg": "#59636e",
    },
    DARK: {
        "bg": "#1e1f22",
        "active_bg": "#383a40",
        "surface": "#2b2d31",
        "surface_alt": "#313338",
        "field": "#383a40",
        "border": "#4a4d55",
        "fg": "#e3e5e8",
        "fg_muted": "#a0a4ab",
        "accent": "#5b9dff",
        "accent_fg": "#0b1220",
        "disabled_fg": "#6b6f76",
        "warning_fg": "#ffb454",
        "preview_bg": "#1e1f22",
        "preview_fg": "#a0a4ab",
    },
}

# Row tints for category (cleanup table) and safety-audit (deletion plan) rows.
_LIGHT_TINTS = {
    "good": {"background": "#e7f6e7", "foreground": "#000000"},
    "caution": {"background": "#fff8dd", "foreground": "#000000"},
    "bad": {"background": "#fde9e7", "foreground": "#000000"},
}
_ROW_TINTS = {
    SYSTEM: _LIGHT_TINTS,
    LIGHT: _LIGHT_TINTS,
    DARK: {
        "good": {"background": "#1f3a29", "foreground": "#c9f0d3"},
        "caution": {"background": "#40371a", "foreground": "#f5e6a8"},
        "bad": {"background": "#432225", "foreground": "#f7c6c9"},
    },
}
# Highlight for the row linked to the selected duplicate (or to its retained copy).
_DUPLICATE_TINTS = {
    SYSTEM: {"background": "#cfe3ff", "foreground": "#000000"},
    LIGHT: {"background": "#cfe3ff", "foreground": "#000000"},
    DARK: {"background": "#1f3a63", "foreground": "#d6e6ff"},
}
_CATEGORY_TO_TINT = {
    "important": "good",
    "review": "caution",
    "suggested_for_deletion": "bad",
}
_AUDIT_TO_TINT = {"pass": "good", "warning": "caution", "blocker": "bad"}

# Kept for tests/back-compat: the dark colours.
PALETTE = PALETTES[DARK]
CATEGORY_COLOURS = {k: _ROW_TINTS[DARK][v] for k, v in _CATEGORY_TO_TINT.items()}
AUDIT_COLOURS = {k: _ROW_TINTS[DARK][v] for k, v in _AUDIT_TO_TINT.items()}

_state: dict[str, str] = {"current": SYSTEM, "native_theme": ""}


def current_theme() -> str:
    return _state["current"]


def category_colours(theme: str | None = None) -> dict[str, dict[str, str]]:
    tints = _ROW_TINTS[theme or _state["current"]]
    return {tag: tints[tint] for tag, tint in _CATEGORY_TO_TINT.items()}


def duplicate_colours(theme: str | None = None) -> dict[str, str]:
    return dict(_DUPLICATE_TINTS[theme or _state["current"]])


def listbox_colours(theme: str | None = None) -> dict[str, str]:
    """Colours for existing classic Tk listboxes during live theme changes."""
    palette = PALETTES[theme or _state["current"]]
    return {
        "background": palette["field"],
        "foreground": palette["fg"],
        "selectbackground": palette["accent"],
        "selectforeground": palette["accent_fg"],
        "highlightbackground": palette["bg"],
    }


def audit_colours(theme: str | None = None) -> dict[str, dict[str, str]]:
    tints = _ROW_TINTS[theme or _state["current"]]
    return {tag: tints[tint] for tag, tint in _AUDIT_TO_TINT.items()}


def label_for(theme: str) -> str:
    return THEME_LABELS[theme]


def theme_for_label(label: str) -> str:
    return _LABEL_TO_THEME.get(label, SYSTEM)


# --------------------------------------------------------------------- apply


def _create_custom_theme(style: ttk.Style, theme: str) -> None:
    """Build the ttk theme for "light" or "dark" (once) and leave it active."""
    theme_id = _CUSTOM_THEME_IDS[theme]
    if theme_id in style.theme_names():
        style.theme_use(theme_id)
        return
    style.theme_create(theme_id, parent="clam")
    p = PALETTES[theme]
    style.theme_use(theme_id)

    style.configure(
        ".",
        background=p["bg"],
        foreground=p["fg"],
        fieldbackground=p["field"],
        bordercolor=p["border"],
        darkcolor=p["bg"],
        lightcolor=p["bg"],
        troughcolor=p["surface"],
        focuscolor=p["accent"],
        insertcolor=p["fg"],
        selectbackground=p["accent"],
        selectforeground=p["accent_fg"],
    )
    style.map(
        ".",
        foreground=[("disabled", p["disabled_fg"])],
        background=[("disabled", p["bg"])],
    )
    style.configure("TLabelframe", background=p["bg"], bordercolor=p["border"])
    style.configure("TLabelframe.Label", background=p["bg"], foreground=p["fg_muted"])
    style.configure(
        "TButton", background=p["surface_alt"], foreground=p["fg"], padding=(6, 3)
    )
    style.map(
        "TButton",
        background=[("disabled", p["surface"]), ("pressed", p["border"]), ("active", p["field"])],
        foreground=[("disabled", p["disabled_fg"])],
    )
    for name in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(
            name,
            fieldbackground=p["field"],
            foreground=p["fg"],
            background=p["surface_alt"],
            arrowcolor=p["fg"],
            insertcolor=p["fg"],
        )
        style.map(
            name,
            fieldbackground=[("disabled", p["surface"]), ("readonly", p["field"])],
            foreground=[("disabled", p["disabled_fg"])],
            selectbackground=[("!focus", p["border"])],
            selectforeground=[("!focus", p["fg"])],
        )
    for name in ("TCheckbutton", "TRadiobutton"):
        style.configure(name, background=p["bg"], foreground=p["fg"])
        style.map(
            name,
            background=[("active", p["bg"])],
            foreground=[("disabled", p["disabled_fg"])],
            indicatorcolor=[("selected", p["accent"]), ("!selected", p["field"])],
        )
    style.configure("TMenubutton", arrowcolor=p["fg"])
    style.configure("TNotebook", background=p["bg"], bordercolor=p["border"])
    style.configure(
        "TNotebook.Tab", background=p["surface"], foreground=p["fg_muted"], padding=(12, 5)
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", p["surface_alt"]), ("active", p["field"])],
        foreground=[("selected", p["fg"])],
    )
    style.configure(
        "Treeview",
        background=p["surface"],
        fieldbackground=p["surface"],
        foreground=p["fg"],
        bordercolor=p["border"],
        rowheight=24,
    )
    style.configure(
        "Treeview.Heading", background=p["surface_alt"], foreground=p["fg"], relief="flat"
    )
    style.map(
        "Treeview",
        background=[("selected", p["accent"])],
        foreground=[("selected", p["accent_fg"])],
    )
    style.map("Treeview.Heading", background=[("active", p["field"])])
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(
            name,
            background=p["surface_alt"],
            troughcolor=p["surface"],
            arrowcolor=p["fg"],
            bordercolor=p["border"],
        )
        style.map(name, background=[("active", p["field"])])
    style.configure("TPanedwindow", background=p["bg"])
    style.configure("Sash", background=p["border"])
    style.configure("TSeparator", background=p["border"])


def _configure_custom_styles(style: ttk.Style, theme: str) -> None:
    """Styles the app defines itself; set inside whichever theme is active."""
    p = PALETTES[theme]
    style.map(
        "Toolbutton",
        background=[("selected", p["accent"]), ("active", p["active_bg"])],
        foreground=[("selected", p["accent_fg"])],
    )
    style.configure("Warning.TLabel", foreground=p["warning_fg"])
    style.configure(
        "Preview.TLabel", background=p["preview_bg"], foreground=p["preview_fg"], padding=6
    )


def _use_tick_indicator(root: tk.Misc, style: ttk.Style) -> None:
    """Draw ticked boxes with a tick; some Tk themes draw a cross."""
    element = "Tick.indicator"
    if element not in style.element_names():
        images = []
        for ticked in (False, True):
            image = Image.new("RGBA", (22, 18), (0, 0, 0, 0))
            draw = ImageDraw.Draw(image)
            draw.rectangle(
                (1, 1, 16, 16), fill="#2f6fdd" if ticked else "#ffffff",
                outline="#2f6fdd" if ticked else "#70757d",
            )
            if ticked:
                draw.line([(4, 9), (7, 12), (13, 5)], fill="#ffffff", width=2)
            images.append(ImageTk.PhotoImage(image, master=root))
        # Tk does not keep its own reference to the images.
        kept = getattr(root, "_tick_images", [])
        root._tick_images = kept + images  # type: ignore[attr-defined]
        style.element_create(element, "image", images[0], ("selected", images[1]))
    style.layout("TCheckbutton", [
        ("Checkbutton.padding", {"sticky": "nswe", "children": [
            (element, {"side": "left", "sticky": ""}),
            ("Checkbutton.label", {"side": "left", "sticky": "nswe"}),
        ]}),
    ])


def _tk_option_defaults(theme: str) -> dict[str, str]:
    p = PALETTES[theme]
    entry_bg = p["field"]
    return {
        "*Background": p["bg"],
        "*Foreground": p["fg"],
        "*activeBackground": p["active_bg"],
        "*activeForeground": p["fg"],
        "*highlightBackground": p["bg"],
        "*selectBackground": p["accent"],
        "*selectForeground": p["accent_fg"],
        "*disabledForeground": p["disabled_fg"],
        "*Menu.selectColor": p["fg"],
        "*Dialog.msg.background": p["bg"],
        "*Dialog.msg.foreground": p["fg"],
        "*Entry.background": entry_bg,
        "*Entry.foreground": p["fg"],
        "*Text.background": entry_bg,
        "*Text.foreground": p["fg"],
        "*Listbox.background": entry_bg,
        "*Listbox.foreground": p["fg"],
        "*TCombobox*Listbox.background": entry_bg,
        "*TCombobox*Listbox.foreground": p["fg"],
        "*TCombobox*Listbox.selectBackground": p["accent"],
        "*TCombobox*Listbox.selectForeground": p["accent_fg"],
    }


def _system_prefers_dark() -> bool:
    try:
        if sys.platform == "win32":
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
        if sys.platform.startswith("linux"):
            setting = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True, text=True, timeout=0.5, check=False,
            )
            return setting.returncode == 0 and setting.stdout.strip().strip("'") == "prefer-dark"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return False


def apply_theme(root: tk.Misc, theme: str) -> ttk.Style:
    """Switch the whole UI to ``theme`` ("system", "light" or "dark"), live."""
    if theme not in PALETTES:
        raise ValueError(f"Unknown theme: {theme}")
    if theme == LIGHT:
        theme = SYSTEM
    elif theme == SYSTEM and _system_prefers_dark():
        theme = DARK
    style = ttk.Style(root)
    if not _state["native_theme"]:
        _state["native_theme"] = style.theme_use()
    if theme == SYSTEM:
        style.theme_use(_state["native_theme"])
    else:
        _create_custom_theme(style, theme)
    _configure_custom_styles(style, theme)
    _use_tick_indicator(root, style)

    root.configure(background=PALETTES[theme]["bg"])
    for pattern, value in _tk_option_defaults(theme).items():
        root.option_add(pattern, value, "interactive")
    # Already-open pop-up windows are plain Tk widgets and need recolouring.
    for child in root.winfo_children():
        if isinstance(child, tk.Toplevel):
            child.configure(background=PALETTES[theme]["bg"])
    _state["current"] = theme
    return style


def apply_dark_theme(root: tk.Misc) -> ttk.Style:
    return apply_theme(root, DARK)


def style_toplevel(window: tk.Toplevel) -> None:
    """Give a new Toplevel the active theme's background."""
    window.configure(background=PALETTES[_state["current"]]["bg"])
