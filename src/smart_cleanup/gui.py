from __future__ import annotations

import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from typing import Any

from PIL import Image, ImageDraw, ImageOps, ImageTk

from smart_cleanup.cleanup import CleanupPolicy, CleanupSummary, ImageRecommendation, analyse_cleanup_folder
from smart_cleanup.backends import (
    AutomaticFallbackBackend,
    BackendUnavailableError,
    OpenCvCpuBackend,
    OpenCvCudaBackend,
    select_backend,
)
from smart_cleanup.enrollment import EnrollmentSummary, enroll_reference_folder
from smart_cleanup.faces import DEFAULT_FACE_CONFIDENCE, OpenCvFaceEngine
from smart_cleanup.folder_picker import choose_folder
from smart_cleanup.people_store import PeopleStore, SavedCluster
from smart_cleanup.progress import (
    OperationCancelled,
    PauseController,
    ProgressCallback,
    ProgressEstimator,
    ProgressUpdate,
    format_duration,
)
from smart_cleanup.paths import (
    desktop_database_path,
    DEFAULT_APP_ICON,
    DEFAULT_DETECTOR_MODEL,
    DEFAULT_RECOGNIZER_MODEL,
    DEFAULT_TEXT_MODEL,
)
from smart_cleanup.buckets import is_generated_bucket
from smart_cleanup.content import OpenCvTextGraphicEngine
from smart_cleanup.decisions import DecisionStore, UserDecision
from smart_cleanup.deletion import (
    DeletionPlan,
    TrashResult,
    build_deletion_plan,
    confirmation_matches,
    confirmation_phrase,
    move_plan_to_trash,
    record_dry_run,
)
from smart_cleanup.segregation import (
    BUCKET_NAMES,
    SegregationResult,
    bucket_for,
    external_destination_overlaps_source,
    review_group,
    segregate_recommendations,
)
from smart_cleanup.theme import (
    DARK,
    audit_colours,
    SYSTEM,
    THEME_LABELS,
    apply_theme as apply_app_theme,
    current_theme,
    category_colours,
    duplicate_colours,
    label_for,
    listbox_colours,
    style_toplevel,
    theme_for_label,
)


class ToolTip:
    """Small accessible hover/focus hint for controls that need explanation."""

    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.widget = widget
        self.text = text
        self.window: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<FocusIn>", self._show, add="+")
        widget.bind("<FocusOut>", self._hide, add="+")

    def _show(self, _event: object | None = None) -> None:
        if self.window is not None:
            return
        self.window = tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        self.window.wm_geometry(
            f"+{self.widget.winfo_rootx() + 12}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 6}"
        )
        style_toplevel(self.window)
        ttk.Label(
            self.window,
            text=self.text,
            padding=(9, 6),
            wraplength=360,
            justify="left",
        ).pack()
        self._hide_when_inactive()

    def _hide_when_inactive(self) -> None:
        if self.window is None:
            return
        if _app_has_focus(self.widget):
            self.widget.after(200, self._hide_when_inactive)
        else:
            self._hide()

    def _hide(self, _event: object | None = None) -> None:
        if self.window is not None:
            self.window.destroy()
            self.window = None


def _app_has_focus(widget: tk.Misc) -> bool:
    try:
        return widget.focus_displayof() is not None
    except KeyError:
        # Tk's own drop-down widgets have no Python object, but are still ours.
        return True


def _text_toggle(
    parent: tk.Misc,
    variable: tk.BooleanVar,
    enable_label: str,
    disable_label: str,
    on_change: Callable[[], None] | None = None,
) -> ttk.Button:
    def toggle() -> None:
        variable.set(not variable.get())
        button.configure(text=disable_label if variable.get() else enable_label)
        if on_change is not None:
            on_change()

    button = ttk.Button(
        parent, text=disable_label if variable.get() else enable_label, command=toggle
    )
    return button


def adaptive_window_size(screen_width: int, screen_height: int) -> tuple[int, int]:
    usable_width = max(640, screen_width - 80)
    usable_height = max(480, screen_height - 100)
    return min(1180, usable_width), min(800, usable_height)


def format_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if amount < 1000 or unit == "TB":
            return f"{amount:.1f} {unit}"
        amount /= 1000
    raise AssertionError("unreachable")


def folder_display_name(value: str) -> str:
    """Return a friendly selected-folder name while keeping roots meaningful."""
    if not value.strip():
        return "No folder selected"
    folder = Path(value).expanduser()
    return folder.name or str(folder)




DEFAULT_MATCH_STRICTNESS = 0.45
PROTECTED_FILTER = "Protected person"
REVIEW_GROUP_FILTERS = {
    "Review: likely remove": "likely-remove",
    "Review: unsure": "unsure",
    "Review: likely keep": "likely-keep",
}
DUPLICATE_LINK_TAG = "duplicate_link"
DUPLICATE_EXTRA_TAG = "duplicate_extra"
DUPLICATE_GROUP_TAG = "duplicate_group"
DECISION_LABELS = {"keep": "Keep", "review": "Send to Review", "delete": "Marked for removal"}


def recommendation_values(item: ImageRecommendation) -> tuple[str, ...]:
    match = ""
    if item.best_match is not None:
        match = f"{item.best_match.cluster_id} ({item.best_match.similarity:.3f})"
    category = {
        "important": "Important",
        "review": "Needs a decision",
        "suggested_for_deletion": "Suggested removal",
    }.get(item.category, item.category.replace("_", " ").title())
    visual_type = {
        "photo_like": "Photo-like",
        "document_like": "Document-like",
        "forwarded_graphic": "Forwarded graphic",
        "uncertain": "Uncertain",
    }[item.visual_type]
    if item.duplicate_of is not None and item.category == "suggested_for_deletion":
        category = "Exact duplicate"
    return (
        category,
        visual_type,
        item.image.path.name,
        str(item.face_count),
        match,
        format_bytes(item.image.size_bytes),
        "; ".join(item.reasons),
        str(item.image.path),
    )


class PhotoSiftApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("PhotoSift")
        width, height = adaptive_window_size(
            self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        )
        left = max(0, (self.root.winfo_screenwidth() - width) // 2)
        top = max(0, (self.root.winfo_screenheight() - height) // 2)
        self.root.geometry(f"{width}x{height}+{left}+{top}")
        self.root.minsize(min(760, width), min(520, height))

        self.style = apply_app_theme(self.root, SYSTEM)
        self.dark_mode = False

        self._app_icon = self._load_brand_image(128)
        self._brand_logo = self._load_brand_image(40)
        if self._app_icon is not None:
            self.root.iconphoto(True, self._app_icon)

        database = desktop_database_path()
        PeopleStore(database)
        self.database_var = tk.StringVar(value=str(database))
        self.reference_var = tk.StringVar()
        self.cleanup_var = tk.StringVar()
        self._cleanup_folders: list[Path] = []
        self._completed_cleanup_folders: set[Path] = set()
        self.reference_name_var = tk.StringVar(value="No folder selected")
        self.cleanup_name_var = tk.StringVar(value="No folder selected")
        self.person_label_var = tk.StringVar()
        self.cluster_status_var = tk.StringVar(value="")
        self.cleanup_status_var = tk.StringVar(value="Choose a folder to get started.")
        self._streaming_counts: Counter[str] = Counter()
        self._marked_count = 0
        self._marked_bytes = 0
        self._visible_result_count = 0
        self._cleanup_base_status = "Choose a folder to get started."
        self.category_filter_var = tk.StringVar(value="All")
        self.visual_filter_var = tk.StringVar(value="All")
        self.text_cleanup_var = tk.BooleanVar(value=False)
        self.keep_photo_like_var = tk.BooleanVar(value=False)
        self.unmarked_only_var = tk.BooleanVar(value=False)
        self.deletion_for_forwards_var = tk.BooleanVar(value=True)
        self.clean_forwarded_clutter_var = tk.BooleanVar(value=False)
        self.deletion_for_duplicates_var = tk.BooleanVar(value=True)
        self.face_threshold_var = tk.DoubleVar(value=DEFAULT_FACE_CONFIDENCE)
        self.min_face_size_var = tk.IntVar(value=16)
        self.match_threshold_var = tk.DoubleVar(value=DEFAULT_MATCH_STRICTNESS)
        self.theme_var = tk.StringVar(value=label_for(SYSTEM))
        self.execution_mode_var = tk.StringVar(value="Automatic")
        self._work_queue: queue.Queue[tuple[bool, Any, Callable[[Any], None]]] = queue.Queue()
        self._progress_queue: queue.Queue[ProgressUpdate] = queue.Queue()
        self._partial_recommendation_queue: queue.Queue[ImageRecommendation] = (
            queue.Queue()
        )
        self._busy = False
        self._progress_dialog: tk.Toplevel | ttk.Frame | None = None
        self._progress_bar: ttk.Progressbar | None = None
        self._progress_cancel_button: ttk.Button | None = None
        self._progress_pause_button: ttk.Button | None = None
        self._progress_cancel_event: threading.Event | None = None
        self._progress_pause_controller: PauseController | None = None
        self._progress_estimator: ProgressEstimator | None = None
        self._progress_stage_var = tk.StringVar()
        self._progress_count_var = tk.StringVar()
        self._progress_detail_var = tk.StringVar()
        self._progress_eta_var = tk.StringVar()
        self._progress_backend_var = tk.StringVar(value="Active backend: CPU")
        self._progress_indeterminate = False
        self._cluster_items: dict[str, SavedCluster] = {}
        self._repeated_clusters: dict[str, int | None] = {}
        self._recommendations: dict[str, ImageRecommendation] = {}
        self._duplicate_highlighted: list[str] = []
        self._duplicate_keepers: set[Path] = set()
        self._decisions: dict[Path, UserDecision] = {}
        # Choices brought back from earlier scans, and ones made since this scan began.
        self._session_person_ids: set[int] = set()
        self._restored: set[Path] = set()
        self._cluster_preview_photos: list[ImageTk.PhotoImage] = []
        self._cleanup_preview_photos: list[ImageTk.PhotoImage] = []
        self._preview_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="photosift-preview")
        self._preview_future = None
        self._preview_poll_job = None
        self.root.bind("<Destroy>", self._close_preview_executor, add="+")

        self._build_ui()
        self._bind_shortcuts()
        self._change_theme()
        self.root.after(100, self._poll_workers)

    def _bind_shortcuts(self) -> None:
        bindings: tuple[tuple[str, Callable[[tk.Event[tk.Misc]], str | None]], ...] = (
            ("<Control-Key-1>", lambda event: self._shortcut_step(event, 0)),
            ("<Control-Key-2>", lambda event: self._shortcut_step(event, 1)),
            ("<Control-Key-3>", lambda event: self._shortcut_step(event, 2)),
            ("<Control-o>", self._shortcut_choose_folder),
            ("<Control-Return>", self._shortcut_primary_action),
            ("<Control-a>", self._shortcut_select_all),
            ("<Alt-i>", lambda event: self._shortcut_decision(event, "keep")),
            ("<Alt-r>", lambda event: self._shortcut_decision(event, "review")),
            ("<Alt-d>", lambda event: self._shortcut_decision(event, "delete")),
            ("<Escape>", self._shortcut_escape),
        )
        for sequence, callback in bindings:
            self.root.bind_all(sequence, callback, add="+")

    def _shortcut_blocked(self, event: tk.Event[tk.Misc]) -> bool:
        return event.widget.winfo_toplevel() is not self.root or isinstance(
            event.widget, (tk.Entry, ttk.Entry, ttk.Spinbox, ttk.Combobox)
        )

    def _shortcut_step(self, event: tk.Event[tk.Misc], index: int) -> str | None:
        if self._shortcut_blocked(event):
            return None
        if self.notebook.tab(index, "state") != "disabled":
            self.notebook.select(index)
        return "break"

    def _shortcut_choose_folder(self, event: tk.Event[tk.Misc]) -> str | None:
        if self._shortcut_blocked(event):
            return None
        if self.notebook.index("current") == 0:
            self._choose_reference()
        elif self.notebook.index("current") == 1:
            self._choose_cleanup()
        return "break"

    def _shortcut_primary_action(self, event: tk.Event[tk.Misc]) -> str | None:
        if self._shortcut_blocked(event):
            return None
        step = self.notebook.index("current")
        if step == 0:
            if self.reference_var.get():
                self._start_enrollment()
            else:
                self._choose_reference()
        elif step == 1:
            self._start_cleanup()
        return "break"

    def _shortcut_select_all(self, event: tk.Event[tk.Misc]) -> str | None:
        if self._shortcut_blocked(event):
            return None
        step = self.notebook.index("current")
        tree = self.cluster_tree if step == 0 else self.cleanup_tree if step == 1 else None
        if tree is not None:
            tree.selection_set(tree.get_children())
            if step == 0 or not self._gallery_visible.get():
                tree.focus_set()
        return "break"

    def _shortcut_decision(
        self, event: tk.Event[tk.Misc], decision: UserDecision
    ) -> str | None:
        if self._shortcut_blocked(event):
            return None
        if self.notebook.index("current") == 1 and self._recommendations and not self.keep_button.instate(["disabled"]):
            self._set_cleanup_decision(decision)
        return "break"

    def _shortcut_escape(self, event: tk.Event[tk.Misc]) -> str | None:
        window = event.widget.winfo_toplevel()
        if window is self._progress_dialog or (
            isinstance(self._progress_dialog, ttk.Frame)
            and window is self.root and self.notebook.index("current") == 1
        ):
            self._request_progress_cancel()
            return "break"
        if window is not self.root and isinstance(window, tk.Toplevel):
            window.destroy()
            return "break"
        return None

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)

        brand = ttk.Frame(outer)
        brand.pack(fill="x", pady=(0, 10))
        if self._brand_logo is not None:
            ttk.Label(brand, image=self._brand_logo).pack(side="left", padx=(0, 10))
        brand_text = ttk.Frame(brand)
        brand_text.pack(side="left", anchor="center")
        ttk.Label(
            brand_text, text="PhotoSift", font=("TkDefaultFont", 18, "bold")
        ).pack(anchor="w")
        ttk.Label(
            brand_text,
            text="Private, local photo review and cleanup",
        ).pack(anchor="w")
        ttk.Button(brand, text="Settings", command=self._show_settings).pack(
            side="right", anchor="center"
        )

        self.notebook = ttk.Notebook(outer)
        notebook = self.notebook
        people_tab = ttk.Frame(notebook, padding=10)
        cleanup_tab = ttk.Frame(notebook, padding=10)
        organize_tab = ttk.Frame(notebook, padding=10)
        notebook.add(people_tab, text="1. Protect people")
        notebook.add(cleanup_tab, text="2. Scan and review")
        notebook.add(organize_tab, text="3. Organize")
        notebook.bind("<<NotebookTabChanged>>", self._update_setup_navigation)
        self._build_people_tab(people_tab)
        self._build_cleanup_tab(cleanup_tab)
        self._build_organize_tab(organize_tab)
        self._update_people_actions()

        notebook.pack(fill="both", expand=True, pady=(12, 0))
        self._update_setup_navigation()
        self._update_result_actions()
        self._choose_people_button.focus_set()

    def _has_protected_people(self) -> bool:
        try:
            saved = PeopleStore(self.database_var.get().strip()).list_protected_people()
            self._session_person_ids.intersection_update(person.person_id for person in saved)
            return bool(self._session_person_ids)
        except (OSError, sqlite3.Error):
            return False

    def _update_setup_navigation(self, _event: object | None = None) -> None:
        ready = self._has_protected_people()
        self.notebook.tab(1, state="normal" if ready else "disabled")
        self._choose_people_button.configure(text=(
            f"Choose people to protect ({len(self._session_person_ids)})..."
            if ready else "Choose people to protect..."
        ))
        if ready:
            if self.reference_name_label.winfo_manager():
                self.continue_to_scan.pack(side="right", before=self.reference_name_label)
            else:
                self.continue_to_scan.pack(side="right")
        else:
            self.continue_to_scan.pack_forget()
        self.enroll_button.configure(
            state="normal" if self.reference_var.get() and not self._busy else "disabled",
        )

    def _continue_to_scan(self) -> None:
        self.notebook.select(1)
        self.add_cleanup_button.focus_set()

    def _toggle_theme(self) -> None:
        self.dark_mode = not self.dark_mode
        self._apply_theme()

    def _change_theme(self, _event: object | None = None) -> None:
        theme = theme_for_label(self.theme_var.get())
        self.style = apply_app_theme(self.root, theme)
        theme = current_theme()
        default_font = tkfont.nametofont("TkDefaultFont")
        self.style.configure(
            "Treeview", rowheight=max(26, default_font.metrics("linespace") + 10)
        )
        if hasattr(self, "cleanup_tree"):
            for tag, colours in category_colours(theme).items():
                self.cleanup_tree.tag_configure(tag, **colours)
            self.cleanup_tree.tag_configure(DUPLICATE_LINK_TAG, **duplicate_colours(theme))
            purple, text = ("#4d315e", "#f3e8ff") if theme == DARK else ("#e8d7f6", "#332044")
            self.cleanup_tree.tag_configure(DUPLICATE_EXTRA_TAG, background=purple, foreground=text)
        if hasattr(self, "cleanup_queue_list"):
            colours = listbox_colours(theme)
            self.cleanup_queue_list.configure(**colours)

    @staticmethod
    def _wrap_to(label: ttk.Label, container: tk.Misc, margin: int = 36) -> None:
        container.bind(
            "<Configure>",
            lambda event: label.configure(wraplength=max(180, event.width - margin)),
            add="+",
        )

    @staticmethod
    def _wrap_controls(row: ttk.Frame) -> None:
        controls = row.winfo_children()
        current_columns = 0

        def arrange(_event: tk.Event | None = None) -> None:
            nonlocal current_columns
            widths = [control.winfo_reqwidth() + 8 for control in controls]
            available = row.winfo_width()
            if available <= 1:
                available = sum(widths)
            columns = len(controls)
            while columns > 1:
                required = sum(max(widths[index::columns]) for index in range(columns))
                if required <= available:
                    break
                columns -= 1
            if columns == current_columns:
                return
            current_columns = columns
            for index, control in enumerate(controls):
                line, column = divmod(index, columns)
                control.grid(row=line, column=column, sticky="w", padx=(0, 8), pady=(0, 4))

        arrange()
        row.bind("<Configure>", arrange)
        row.bind("<Map>", arrange)

    @staticmethod
    def _init_sash(paned: ttk.Panedwindow, ratio: float) -> None:
        state = {"done": False}

        def place(_event: object | None = None) -> None:
            width = paned.winfo_width()
            if state["done"] or width < 200:
                return
            try:
                paned.sashpos(0, round(width * ratio))
            except tk.TclError:
                return
            state["done"] = True

        paned.bind("<Configure>", place, add="+")
        paned.after(200, place)

    @staticmethod
    def _column_width(character_count: int) -> int:
        font = tkfont.nametofont("TkDefaultFont")
        return font.measure("0") * character_count + 24

    def _apply_theme(self) -> None:
        if self.dark_mode:
            colors = {
                "background": "#17191d",
                "surface": "#22252b",
                "field": "#2b2f36",
                "foreground": "#f2f4f7",
                "muted": "#b5bbc5",
                "accent": "#d9dde4",
                "selection": "#46515f",
                "important": "#214333",
                "review": "#4b4021",
                "delete": "#4b2929",
            }
        else:
            colors = {
                "background": "#f4f5f7",
                "surface": "#ffffff",
                "field": "#ffffff",
                "foreground": "#17191d",
                "muted": "#555d68",
                "accent": "#1f2937",
                "selection": "#cfd8e3",
                "important": "#e2f3e8",
                "review": "#fff2c7",
                "delete": "#f9dddd",
            }
        self._colors = colors
        self.root.configure(background=colors["background"])
        default_font = tkfont.nametofont("TkDefaultFont")
        row_height = max(26, default_font.metrics("linespace") + 10)
        self.style.configure(
            ".", background=colors["background"], foreground=colors["foreground"]
        )
        self.style.configure("TFrame", background=colors["background"])
        self.style.configure(
            "TLabel", background=colors["background"], foreground=colors["foreground"]
        )
        self.style.configure(
            "Status.TLabel",
            background=colors["background"],
            foreground=colors["muted"],
        )
        self.style.configure(
            "TLabelframe", background=colors["background"], foreground=colors["foreground"]
        )
        self.style.configure(
            "TLabelframe.Label",
            background=colors["background"],
            foreground=colors["foreground"],
        )
        self.style.configure(
            "TButton", background=colors["field"], foreground=colors["foreground"]
        )
        self.style.map(
            "TButton",
            background=[("active", colors["selection"]), ("disabled", colors["surface"])],
            foreground=[("disabled", colors["muted"])],
        )
        for widget_style in ("TEntry", "TSpinbox", "TCombobox"):
            self.style.configure(
                widget_style,
                fieldbackground=colors["field"],
                background=colors["field"],
                foreground=colors["foreground"],
                arrowcolor=colors["foreground"],
            )
        self.style.configure(
            "TNotebook", background=colors["background"], borderwidth=0
        )
        self.style.configure(
            "TNotebook.Tab",
            background=colors["surface"],
            foreground=colors["foreground"],
            padding=(14, 8),
        )
        self.style.map(
            "TNotebook.Tab", background=[("selected", colors["selection"])]
        )
        self.style.configure(
            "Treeview",
            background=colors["field"],
            fieldbackground=colors["field"],
            foreground=colors["foreground"],
            rowheight=row_height,
        )
        self.style.configure(
            "Treeview.Heading",
            background=colors["surface"],
            foreground=colors["foreground"],
            padding=(6, 5),
        )
        self.style.map(
            "Treeview",
            background=[("selected", colors["selection"])],
            foreground=[("selected", colors["foreground"])],
        )
        if hasattr(self, "cleanup_tree"):
            self.cleanup_tree.tag_configure(
                "important", background=colors["important"], foreground=colors["foreground"]
            )
            self.cleanup_tree.tag_configure(
                "review", background=colors["review"], foreground=colors["foreground"]
            )
            self.cleanup_tree.tag_configure(
                "suggested_for_deletion",
                background=colors["delete"],
                foreground=colors["foreground"],
            )
            self.cleanup_tree.tag_configure(
                DUPLICATE_LINK_TAG, **duplicate_colours()
            )
        if hasattr(self, "theme_button"):
            self.theme_button.configure(
                text="Light mode" if self.dark_mode else "Dark mode"
            )

    @staticmethod
    def _load_brand_image(size: int) -> ImageTk.PhotoImage | None:
        try:
            with Image.open(DEFAULT_APP_ICON) as source:
                image = source.convert("RGBA")
                image.thumbnail((size, size), Image.Resampling.LANCZOS)
                copy = image.copy()
            return ImageTk.PhotoImage(copy)
        except (OSError, ValueError):
            return None

    def _build_people_tab(self, tab: ttk.Frame) -> None:
        ttk.Label(
            tab, text="Choose people to protect", font=("TkDefaultFont", 14, "bold")
        ).pack(anchor="w")
        ttk.Label(
            tab,
            text=(
                "Choose saved people for this session or add reference photos to find someone new."
            ),
            style="Status.TLabel",
        ).pack(fill="x", anchor="w", pady=(2, 10))
        controls = ttk.Frame(tab)
        controls.pack(fill="x", pady=(12, 0))
        self._choose_people_button = ttk.Button(
            controls, text="Choose people to protect...", command=self._show_protected_people,
        )
        self._choose_people_button.pack(side="left")
        self.reference_name_label = ttk.Label(controls, textvariable=self.reference_name_var)
        self.enroll_button = ttk.Button(
            controls, text="Find people", command=self._start_enrollment,
        )
        self.continue_to_scan = ttk.Button(
            controls, text="Continue to scan", command=self._continue_to_scan,
        )
        ttk.Label(tab, textvariable=self.cluster_status_var).pack(fill="x", pady=(12, 6))

        self._people_results = ttk.Frame(tab)
        body = ttk.Panedwindow(self._people_results, orient="horizontal")
        table_frame = ttk.Frame(body)
        preview_frame = ttk.LabelFrame(body, text="Face examples", padding=8)
        body.add(table_frame, weight=4)
        body.add(preview_frame, weight=2)
        self._init_sash(body, 0.66)

        columns = ("faces", "decision", "label", "path")
        self.cluster_tree = ttk.Treeview(
            table_frame, columns=columns, displaycolumns=("faces", "decision", "label"),
            show="tree headings", selectmode="extended"
        )
        self.cluster_tree.heading("#0", text="Person group")
        self.cluster_tree.heading("faces", text="Faces")
        self.cluster_tree.heading("decision", text="Protection")
        self.cluster_tree.heading("label", text="Protected label")
        self.cluster_tree.heading("path", text="Representative path")
        self.cluster_tree.column("#0", width=105, stretch=False)
        self.cluster_tree.column("faces", width=65, stretch=False, anchor="center")
        self.cluster_tree.column("decision", width=90, stretch=False)
        self.cluster_tree.column("label", width=150)
        self.cluster_tree.column("path", width=360)
        scrollbar = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.cluster_tree.yview
        )
        self.cluster_tree.configure(yscrollcommand=scrollbar.set)
        self.cluster_tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.cluster_tree.bind("<<TreeviewSelect>>", self._show_cluster_preview)

        self.cluster_preview = ttk.Label(
            preview_frame,
            text="Select a cluster to preview its representative image.",
            anchor="center",
            justify="center",
        )
        self.cluster_examples = ttk.Frame(preview_frame)
        self.cluster_examples.pack(fill="x")
        self._cluster_preview_slot = ttk.Frame(preview_frame)
        self._cluster_preview_slot.pack(fill="both", expand=True)
        # Overlay the label so its image cannot change the size of the preview area.
        self.cluster_preview.place(in_=self._cluster_preview_slot, relwidth=1, relheight=1)
        self._bind_preview_resize(self._cluster_preview_slot, self._resize_cluster_preview)
        self._wrap_to(self.cluster_preview, preview_frame)

        decisions = ttk.Frame(self._people_results)
        decisions.pack(side="bottom", fill="x", pady=(8, 0))
        people_hint = ttk.Label(
            decisions, text="Protect keeps groups separate. Merge groups only if they show the same person.",
            style="Status.TLabel", justify="left",
        )
        people_hint.pack(fill="x")
        self._wrap_to(people_hint, decisions)
        label_row = ttk.Frame(decisions)
        label_row.pack(fill="x", pady=(0, 6))
        ttk.Label(label_row, text="Optional label").pack(side="left")
        ttk.Entry(label_row, textvariable=self.person_label_var, width=28).pack(
            side="left", padx=8
        )
        ttk.Button(
            label_row, text="Refresh", command=self._refresh_clusters
        ).pack(side="right")
        ttk.Button(
            decisions, text="Select all", command=self._select_all_clusters
        ).pack(side="left", padx=(0, 8))
        self.protect_button = ttk.Button(
            decisions, text="Protect selected", command=self._protect_selected
        )
        self.protect_button.pack(side="left")
        self.merge_button = ttk.Button(
            decisions, text="Merge selected", command=self._merge_selected
        )
        self.merge_button.pack(side="left", padx=(8, 0))
        self.ignore_button = ttk.Button(
            decisions, text="Ignore selected", command=self._ignore_selected
        )
        self.ignore_button.pack(side="left", padx=8)
        self._attach_examples_button = ttk.Button(
            decisions, text="Add to saved person...", command=self._attach_selected_examples,
            state="disabled",
        )
        self._attach_examples_button.pack(side="left", padx=(6, 0))
        self._ignore_tooltip = ToolTip(
            self.ignore_button,
            "Excludes this detected face group from protected people. It does not delete or ignore any photos during cleanup.",
        )
        body.pack(fill="both", expand=True)

    def _show_protected_people(
        self, only: tuple[int, ...] | None = None, *, attach: SavedCluster | None = None,
    ) -> None:
        """List everyone protected, including people saved by earlier searches."""
        busy = self._busy
        store = PeopleStore(self.database_var.get().strip())
        dialog = tk.Toplevel(self.root)
        style_toplevel(dialog)
        dialog.title("Add examples to a saved person" if attach else (
            "Choose people to protect" if only is None else "Matched protected people"
        ))
        self._size_dialog(dialog, 720, 520)
        dialog.transient(self.root)
        if not busy:
            # During a scan, leave Pause and Cancel usable.
            dialog.grab_set()
        footer = ttk.Frame(dialog, padding=8)
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="Close", command=dialog.destroy).pack(side="right")
        if only is None and attach is None and not busy:
            def choose_reference() -> None:
                dialog.destroy()
                self._choose_reference()

            ttk.Button(footer, text="Add reference photos...", command=choose_reference).pack(side="left")
            more = ttk.Menubutton(footer, text="More options")
            more.pack(side="left", padx=(8, 0))
            menu = tk.Menu(more, tearoff=False)
            more.configure(menu=menu)
            menu.add_command(
                label="Merge saved people...",
                command=lambda: self._merge_saved_people(dialog, store, refresh_people),
            )
        if busy:
            ttk.Label(footer, text="Protection can be changed after the scan.").pack(side="left")
        body = self._scrollable_dialog_body(dialog)
        photos: list[ImageTk.PhotoImage] = []
        dialog._photos = photos  # type: ignore[attr-defined]

        suggestion = None
        if attach is not None:
            try:
                suggestion = store.suggest_person(attach)
            except (OSError, ValueError, sqlite3.Error):
                pass
            for path, box in store.cluster_face_examples(attach)[:3]:
                try:
                    crop = self._face_crop(path, box)
                except (OSError, ValueError, Image.DecompressionBombError, tk.TclError):
                    continue
                photos.append(crop)
                ttk.Label(body, image=crop).pack(anchor="w")

        def show_people() -> None:
            people = [
                person for person in store.list_protected_people()
                if only is None or person.person_id in only
            ]
            intro = ttk.Label(
                body,
                text=(
                    "Confirm which saved person these new examples belong to." if attach else
                    "Check the people you want to protect for this session. Saved people are available next time." if only is None else
                    "Protected people matched in the selected photo."
                ) if people else "No saved people. Add reference photos to get started.",
                wraplength=620, justify="left",
            )
            intro.pack(anchor="w", pady=(0, 8))
            for person in people:
                name = f"person-{person.person_id:03d}"
                if person.label:
                    name = f"{person.label} [{name}]"
                box = ttk.LabelFrame(
                    body, text=f"{name} - {person.example_count} face example(s)", padding=6,
                )
                box.pack(fill="x", pady=(0, 8))
                if attach is not None:
                    def add_examples(person_id=person.person_id, shown=name) -> None:
                        if self._busy or not messagebox.askyesno(
                            "Confirm face examples", f"Do these examples show {shown}?",
                            parent=dialog, default="no",
                        ):
                            return
                        try:
                            store.protect_clusters(
                                [attach.cluster_id], run_id=attach.run_id, person_id=person_id,
                            )
                        except (OSError, ValueError, sqlite3.Error) as error:
                            messagebox.showerror("Could not add examples", str(error), parent=dialog)
                            return
                        self._session_person_ids.add(person_id)
                        dialog.destroy()
                        self._refresh_clusters()
                        self._update_setup_navigation()

                    if suggestion == person.person_id:
                        ttk.Label(box, text="Suggested match").pack(anchor="w")
                    ttk.Button(box, text=f"Add examples to {name}", command=add_examples).pack(anchor="w")
                elif only is None:
                    included = tk.BooleanVar(master=dialog, value=person.person_id in self._session_person_ids)

                    def toggle(person_id=person.person_id, checked=included) -> None:
                        if checked.get():
                            self._session_person_ids.add(person_id)
                        else:
                            self._session_person_ids.discard(person_id)
                        self._update_setup_navigation()
                        if self._recommendations:
                            self._scan_rules_changed()

                    ttk.Checkbutton(
                        box, text="Protect this session", variable=included, command=toggle,
                        state="disabled" if busy else "normal",
                    ).pack(anchor="w")
                faces = ttk.Frame(box)
                faces.pack(fill="x")
                for index, (path, face) in enumerate(store.person_face_examples(person.person_id, limit=2 if only is None else 12)):
                    cell: dict[str, Any] = {"padding": 3}
                    try:
                        photo = self._face_crop(path, face)
                    except (OSError, ValueError, Image.DecompressionBombError, tk.TclError):
                        # Say which photo is gone instead of leaving a blank row.
                        cell["text"] = f"Photo not found:\n{path.name}"
                    else:
                        photos.append(photo)
                        cell["image"] = photo
                    ttk.Label(faces, **cell).grid(row=index // 6, column=index % 6, padx=3, pady=3)

                def remove(
                    person_id: int = person.person_id, shown: str = name,
                    card: ttk.LabelFrame = box,
                ) -> None:
                    if not messagebox.askyesno(
                        "Remove saved person", f"Remove {shown} from saved people for all sessions? No photos are deleted.",
                        parent=dialog, default="no",
                    ):
                        return
                    try:
                        store.remove_person(person_id)
                    except (OSError, sqlite3.Error) as error:
                        messagebox.showerror("Could not remove person", str(error), parent=dialog)
                        return
                    self._session_person_ids.discard(person_id)
                    if self._recommendations:
                        self._scan_rules_changed()
                    card.destroy()
                    self._refresh_clusters()
                    if not store.list_protected_people():
                        refresh_people()

                if only is None and attach is None:
                    def rename(person_id=person.person_id, old_label=person.label) -> None:
                        if self._busy:
                            return
                        label = simpledialog.askstring(
                            "Rename saved person", "Name (leave blank to use the person ID)",
                            initialvalue=old_label or "", parent=dialog,
                        )
                        if label is None:
                            return
                        try:
                            store.rename_person(person_id, label)
                        except (OSError, ValueError, sqlite3.Error) as error:
                            messagebox.showerror("Could not rename person", str(error), parent=dialog)
                            return
                        self._refresh_clusters()
                        refresh_people()

                    actions = ttk.Frame(box)
                    actions.pack(anchor="e")
                    ttk.Button(
                        actions, text="Rename...", command=rename,
                        state="disabled" if busy else "normal",
                    ).pack(side="left", padx=(0, 6))
                    ttk.Button(
                        actions, text="Remove saved person", command=remove,
                        state="disabled" if busy else "normal",
                    ).pack(side="left")

        def refresh_people() -> None:
            for child in body.winfo_children():
                child.destroy()
            photos.clear()
            show_people()

        show_people()

    def _merge_saved_people(
        self, parent: tk.Toplevel, store: PeopleStore, on_merge: Callable[[], None],
    ) -> None:
        if self._busy:
            return
        people = store.list_protected_people()
        if len(people) < 2:
            messagebox.showinfo("Merge saved people", "Save at least two people to merge them.", parent=parent)
            return
        ids = {
            f"{person.label or 'Saved person'} [person-{person.person_id:03d}]": person.person_id
            for person in people
        }
        dialog = tk.Toplevel(parent)
        style_toplevel(dialog)
        dialog.title("Merge saved people")
        self._size_dialog(dialog, 700, 420)
        dialog.transient(parent)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame, text="Choose two profiles that show the same person.",
        ).pack(anchor="w", pady=(0, 8))
        footer = ttk.Frame(frame)
        footer.pack(side="bottom", fill="x")
        profiles = ttk.Frame(frame)
        profiles.pack(fill="both", expand=True)
        choices: list[tk.StringVar] = []
        previews: list[ttk.Frame] = []
        images: list[ImageTk.PhotoImage] = []

        def close(_event: object | None = None) -> str:
            dialog.destroy()
            if parent.winfo_exists():
                parent.grab_set()
            return "break"

        def refresh(_event: object | None = None) -> None:
            for preview in previews:
                for child in preview.winfo_children():
                    child.destroy()
            images.clear()
            for choice, preview in zip(choices, previews):
                person_id = ids.get(choice.get())
                if person_id is None:
                    continue
                for path, face in store.person_face_examples(person_id, limit=3):
                    try:
                        crop = self._face_crop(path, face)
                    except (OSError, ValueError, Image.DecompressionBombError, tk.TclError):
                        continue
                    images.append(crop)
                    ttk.Label(preview, image=crop).pack(side="left", padx=2)
                if not preview.winfo_children():
                    ttk.Label(preview, text="No preview available for this profile.").pack()
            selected = [choice.get() for choice in choices]
            merge_button.configure(state="normal" if all(selected) and selected[0] != selected[1] else "disabled")

        for column, caption in enumerate(("Profile and name to keep", "Profile to merge into it")):
            pane = ttk.LabelFrame(profiles, text=caption, padding=8)
            pane.grid(row=0, column=column, sticky="nsew", padx=3)
            profiles.columnconfigure(column, weight=1)
            choice = tk.StringVar(master=dialog)
            picker = ttk.Combobox(pane, textvariable=choice, values=tuple(ids), state="readonly", width=22)
            picker.pack(fill="x")
            picker.bind("<<ComboboxSelected>>", refresh)
            preview = ttk.Frame(pane)
            preview.pack(fill="x", pady=8)
            choices.append(choice)
            previews.append(preview)

        def merge() -> None:
            keep, other = (ids.get(choice.get()) for choice in choices)
            if keep is None or other is None or keep == other or self._busy:
                return
            if not messagebox.askyesno(
                "Confirm merge",
                f"Merge these saved profiles and keep the name {choices[0].get()}?",
                parent=dialog, default="no",
            ):
                return
            try:
                store.merge_people(keep, other)
            except (OSError, ValueError, sqlite3.Error) as error:
                messagebox.showerror("Could not merge people", str(error), parent=dialog)
                return
            if other in self._session_person_ids:
                self._session_person_ids.remove(other)
                self._session_person_ids.add(keep)
            close()
            self._refresh_clusters()
            if self._recommendations:
                self._scan_rules_changed()
            on_merge()

        ttk.Button(footer, text="Cancel", command=close).pack(side="right")
        merge_button = ttk.Button(footer, text="Merge profiles", command=merge, state="disabled")
        merge_button.pack(side="right", padx=(0, 8))
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", close)

    @staticmethod
    def _face_crop(path: Path, face: tuple[float, float, float, float]) -> ImageTk.PhotoImage:
        x, y, width, height = face
        with Image.open(path) as source:
            # Face boxes come from OpenCV, which already applies EXIF rotation.
            source = ImageOps.exif_transpose(source)
            pad = round(max(width, height) * 0.15)
            crop = source.crop((
                max(0, int(x) - pad), max(0, int(y) - pad),
                min(source.width, round(x + width) + pad),
                min(source.height, round(y + height) + pad),
            ))
            crop.thumbnail((80, 80), Image.Resampling.LANCZOS)
            return ImageTk.PhotoImage(crop.convert("RGB"))

    def _select_all_clusters(self) -> None:
        self.cluster_tree.selection_set(self.cluster_tree.get_children())
        self.cluster_tree.focus_set()

    def _build_cleanup_tab(self, tab: ttk.Frame) -> None:
        intro = ttk.Label(
            tab,
            text="Add a folder to see what PhotoSift recommends keeping or removing.",
            style="Status.TLabel",
        )
        intro.pack(fill="x", anchor="w", pady=(2, 10))
        controls = ttk.Frame(tab)
        controls.pack(fill="x")

        def fit_scan_header(_event: tk.Event | None = None) -> None:
            compact = tab.winfo_height() < 540
            # Keep folder selection visible whenever Remove is available.
            if self._cleanup_folders:
                rows = 1 if compact else min(3, len(self._cleanup_folders))
                self.cleanup_queue_list.configure(height=rows)
                if compact and self._scan_progress_slot.winfo_manager():
                    self.cleanup_queue_list.grid_remove()
                    self._scan_options.grid_remove()
                else:
                    self.cleanup_queue_list.grid()
                    self._scan_options.grid()
            if compact or self._gallery_visible.get():
                intro.pack_forget()
                summary_row.pack_forget()
            else:
                if not intro.winfo_manager():
                    intro.pack(before=controls, fill="x", anchor="w", pady=(2, 10))
                if not summary_row.winfo_manager():
                    summary_row.pack(before=categories, fill="x", pady=(8, 6))

        self._fit_scan_header = fit_scan_header
        tab.bind("<Configure>", fit_scan_header, add="+")
        toolbar = ttk.Frame(controls)
        toolbar.grid(row=0, column=0, sticky="ew")
        ttk.Label(toolbar, text="Folders to scan").pack(side="left")
        self.add_cleanup_button = ttk.Button(
            toolbar, text="Add folder...", command=self._choose_cleanup,
        )
        self.add_cleanup_button.pack(side="left", padx=(8, 0))
        self.remove_cleanup_button = ttk.Button(
            toolbar, text="Remove", command=self._remove_cleanup_folders,
        )
        self.cleanup_button = ttk.Button(
            toolbar, text="Analyze photos", command=self._start_cleanup,
        )
        self.cleanup_queue_list = tk.Listbox(
            controls,
            height=1,
            exportselection=False,
            selectmode="extended",
        )
        self.cleanup_queue_list.grid(row=1, column=0, sticky="ew", pady=(7, 0))
        self._scan_options = ttk.Frame(controls)
        self._scan_options.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        options_row = ttk.Frame(self._scan_options)
        options_row.pack(fill="x")
        ttk.Label(options_row, text="Scan options", font=("TkDefaultFont", 10, "bold"))
        self._scan_rule_buttons = []
        for label, setting in (
            ("Text cleanup", self.text_cleanup_var),
            ("Flag shared graphics", self.deletion_for_forwards_var),
            ("Extra exact copies", self.deletion_for_duplicates_var),
        ):
            button = _text_toggle(
                options_row, setting, f"{label}: Off", f"{label}: On",
                self._scan_rules_changed,
            )
            self._scan_rule_buttons.append(button)
        self._shared_graphics_tip = ToolTip(
            self._scan_rule_buttons[1],
            "On: suggest removal for images that look like shared graphics, such as memes and "
            "quote cards. Off: stop this rule. Other scan options still apply.",
        )
        self._text_cleanup_tip = ToolTip(
            self._scan_rule_buttons[0],
            "On: also suggest removing photos of text, such as notes, pages, slides and "
            "receipts. Turn it on only for folders where you no longer need them. "
            "Off: they stay in Needs a decision.",
        )
        self._exact_copies_tip = ToolTip(
            self._scan_rule_buttons[2],
            "On: suggest removing extra files that are byte-for-byte identical. One copy "
            "is always kept.",
        )
        self._wrap_controls(options_row)
        self._scan_options_note = ttk.Label(
            self._scan_options,
            text="Choose Analyze photos to apply the new options. Existing results are from the previous scan.",
            style="Status.TLabel", justify="left",
        )
        self._wrap_to(self._scan_options_note, self._scan_options)
        self.cleanup_queue_list.bind(
            "<<ListboxSelect>>", self._select_cleanup_queue_item
        )
        controls.columnconfigure(0, weight=1)

        self._scan_controls = controls
        self._scan_progress_slot = ttk.Frame(tab)
        self._scan_results = ttk.Frame(tab)
        summary_row = ttk.Frame(self._scan_results)
        summary_row.pack(fill="x", pady=(8, 6))
        status_label = ttk.Label(summary_row, textvariable=self.cleanup_status_var, justify="left")
        status_label.pack(side="left", fill="x", expand=True)
        self._wrap_to(status_label, summary_row, margin=20)
        filter_row = ttk.Frame(self._scan_results)
        filter_row.pack(fill="x")
        categories = ttk.Frame(self._scan_results)
        categories.pack(before=filter_row, fill="x", pady=(0, 6))
        self._result_counts = {}
        for category, label in (
            ("All", "All photos"),
            ("Important", "Important"),
            ("Review", "Needs a decision"),
            ("Deletion", "Suggested removal"),
        ):
            count = tk.StringVar(value=label)
            self._result_counts[category] = (count, label)
            ttk.Radiobutton(
                categories, textvariable=count, variable=self.category_filter_var,
                value=category, command=self._apply_filters, style="Toolbutton",
            ).pack(side="left", padx=(0, 6))
        ttk.Label(filter_row, text="Show only").pack(side="left")
        visual_filter = ttk.Combobox(
            filter_row,
            textvariable=self.visual_filter_var,
            values=(
                "All",
                "Photo-like",
                "Document-like",
                "Forwarded graphic",
                "Uncertain",
                PROTECTED_FILTER,
                *REVIEW_GROUP_FILTERS,
            ),
            state="readonly",
            width=21,
        )
        visual_filter.pack(side="left", padx=8)
        visual_filter.bind("<<ComboboxSelected>>", lambda _event: self._apply_filters())

        # Shown only while something is hidden, so a filtered list is obvious.
        self._filter_notice = ttk.Frame(self._scan_results)
        self._filter_notice_label = ttk.Label(self._filter_notice, style="Warning.TLabel")
        self._filter_notice_label.pack(side="left")
        ttk.Button(
            self._filter_notice, text="Show all photos", command=self._clear_filters,
        ).pack(side="left", padx=(8, 0))
        self._filter_row = filter_row
        self._restored_notice = ttk.Frame(self._scan_results)
        self._restored_label = ttk.Label(self._restored_notice, style="Warning.TLabel")
        self._restored_label.pack(side="left")
        ttk.Button(
            self._restored_notice, text="Clear saved decisions",
            command=self._clear_restored_decisions,
        ).pack(side="left", padx=(8, 0))

        body = ttk.Panedwindow(self._scan_results, orient="horizontal")
        table_frame = ttk.Frame(body)
        preview_frame = ttk.LabelFrame(body, text="Image review", padding=8)
        body.add(table_frame, weight=5)
        body.add(preview_frame, weight=2)
        preview_visible = tk.BooleanVar(value=True)

        def toggle_preview() -> None:
            if preview_visible.get():
                body.add(preview_frame, weight=2)
                self._set_review_sash(body, tab)
            else:
                body.forget(preview_frame)

        _text_toggle(
            filter_row, preview_visible, "Show preview", "Hide preview", toggle_preview,
        ).pack(side="left")

        columns = (
            "category",
            "decision",
            "visual_type",
            "file",
            "faces",
            "match",
            "size",
            "reasons",
            "path",
        )
        self.cleanup_tree = ttk.Treeview(
            table_frame,
            columns=columns,
            displaycolumns=("file", "category", "decision"),
            show="headings",
            selectmode="extended",
        )
        self.cleanup_tree.heading("category", text="Recommendation")
        self.cleanup_tree.heading("decision", text="Your decision")
        self.cleanup_tree.heading("visual_type", text="Visual type")
        self.cleanup_tree.heading("file", text="File")
        self.cleanup_tree.heading("faces", text="Faces")
        self.cleanup_tree.heading("match", text="Best protected match")
        self.cleanup_tree.heading("size", text="Size")
        self.cleanup_tree.heading("reasons", text="Why")
        self.cleanup_tree.heading("path", text="Full path")
        cw = self._column_width
        self.cleanup_tree.column(
            "category", width=cw(23), minwidth=cw(23), stretch=False
        )
        self.cleanup_tree.column(
            "decision", width=cw(20), minwidth=cw(20), stretch=False
        )
        self.cleanup_tree.column(
            "visual_type", width=cw(19), minwidth=cw(15), stretch=False
        )
        self.cleanup_tree.column("file", width=cw(24), minwidth=cw(18))
        self.cleanup_tree.column(
            "faces", width=cw(7), minwidth=cw(7), stretch=False, anchor="center"
        )
        self.cleanup_tree.column("match", width=cw(22), minwidth=cw(18))
        self.cleanup_tree.column(
            "size", width=cw(11), minwidth=cw(11), stretch=False
        )
        self.cleanup_tree.column("reasons", width=cw(40), minwidth=cw(24))
        self.cleanup_tree.column("path", width=cw(40), minwidth=cw(24))
        yscroll = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.cleanup_tree.yview
        )
        xscroll = ttk.Scrollbar(
            table_frame, orient="horizontal", command=self.cleanup_tree.xview
        )
        self.cleanup_tree.configure(
            yscrollcommand=yscroll.set,
            xscrollcommand=xscroll.set,
        )
        self.cleanup_tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.cleanup_tree.tag_configure(DUPLICATE_LINK_TAG, **duplicate_colours())
        self._duplicate_group_font = tkfont.nametofont("TkDefaultFont").copy()
        self._duplicate_group_font.configure(weight="bold")
        self.cleanup_tree.tag_configure(DUPLICATE_GROUP_TAG, font=self._duplicate_group_font)
        self.cleanup_tree.bind("<<TreeviewSelect>>", self._on_cleanup_select)

        self._gallery_page = 0
        self._gallery_visible = tk.BooleanVar(value=False)
        self._gallery_job: str | None = None
        self._gallery_images: list[ImageTk.PhotoImage] = []
        self._gallery_buttons: dict[str, ttk.Button] = {}
        self._gallery_rendered = None
        self._gallery = ttk.Frame(table_frame)
        self._gallery_tiles = ttk.Frame(self._gallery)
        self._gallery_nav = ttk.Frame(self._gallery)
        self._gallery_nav.pack(side="bottom", fill="x")
        self._gallery_tiles.pack(fill="both", expand=True)
        # Tile size follows the window, never the other way round.
        self._gallery_tiles.grid_propagate(False)
        self._gallery_tile_size = (96, 64)
        self._bind_preview_resize(self._gallery_tiles, self._resize_gallery)
        self._gallery_previous = ttk.Button(
            self._gallery_nav, text="Previous", command=lambda: self._turn_gallery_page(-1),
        )
        self._gallery_previous.pack(side="left")
        self._gallery_next = ttk.Button(
            self._gallery_nav, text="Next", command=lambda: self._turn_gallery_page(1),
        )
        self._gallery_next.pack(side="right")
        self._gallery_range = ttk.Label(self._gallery_nav, anchor="center")
        self._gallery_range.pack(fill="x", expand=True)
        self._gallery.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
        self._gallery.grid_remove()
        self._gallery_toggle = ttk.Button(
            filter_row, text="Show photos", command=self._toggle_gallery,
        )
        self._gallery_toggle.pack(side="right")
        for column in range(2):
            self._gallery_tiles.columnconfigure(column, weight=1, uniform="tiles")
        for row in range(2):
            self._gallery_tiles.rowconfigure(row, weight=1, uniform="tiles")
        self._schedule_gallery()

        self._cleanup_preview_slot = ttk.Frame(preview_frame)
        self.cleanup_primary_preview = ttk.Label(
            self._cleanup_preview_slot,
            text="Select an image to preview it.",
            anchor="center",
            justify="center",
        )
        self.cleanup_primary_preview.place(relwidth=1, relheight=1)
        self.cleanup_duplicate_preview = ttk.Label(
            self._cleanup_preview_slot, anchor="center", justify="center",
        )
        self._bind_preview_resize(self._cleanup_preview_slot, self._show_cleanup_preview)

        self._cleanup_detail_text = ""
        detail_bar = ttk.Frame(preview_frame)
        detail_bar.pack(side="bottom", fill="x", pady=(6, 0))
        self._cleanup_preview_slot.pack(fill="both", expand=True)
        self.cleanup_details_button = ttk.Button(
            filter_row, text="Details...", command=self._show_cleanup_details, state="disabled",
        )
        self.cleanup_details_button.pack(side="right", padx=(0, 6))
        self.cleanup_detail_label = ttk.Label(detail_bar, text="", justify="left")
        self.cleanup_detail_label.pack(fill="x")
        self._wrap_to(self.cleanup_detail_label, detail_bar, margin=8)
        self.cleanup_reason_label = ttk.Label(
            detail_bar, text="", justify="left", style="Status.TLabel",
        )
        self.cleanup_reason_label.pack(fill="x")

        self._matched_button = ttk.Button(detail_bar, command=self._show_matched_people)

        def fit_image_reason(event: tk.Event) -> None:
            compact = event.height < 190
            if compact:
                self.cleanup_detail_label.pack_forget()
            elif not self.cleanup_detail_label.winfo_manager():
                self.cleanup_detail_label.pack(before=self.cleanup_reason_label, fill="x")
            self.cleanup_reason_label.configure(
                wraplength=0 if compact else max(100, event.width - 24),
            )

        preview_frame.bind("<Configure>", fit_image_reason, add="+")


        actions = ttk.LabelFrame(self._scan_results, text="Decide for selected photos", padding=6)
        actions.pack(before=summary_row, side="bottom", fill="x", pady=(6, 0))
        decision_row = ttk.Frame(actions)
        decision_row.pack(fill="x")
        self.organize_results_button = ttk.Button(
            decision_row, text="Continue to organize", command=lambda: self.notebook.select(2),
            state="disabled",
        )
        self.organize_results_button.pack(side="right")
        self.keep_button = ttk.Button(
            decision_row, text="Keep", command=lambda: self._set_cleanup_decision("keep")
        )
        self.keep_button.pack(side="left", padx=(0, 8))
        self.delete_select_button = ttk.Button(
            decision_row,
            text="Mark for removal",
            command=lambda: self._set_cleanup_decision("delete"),
        )
        self.delete_select_button.pack(side="left")
        more_row = self._more_row = ttk.Frame(actions)
        more_visible = tk.BooleanVar(value=False)

        def toggle_more() -> None:
            if more_visible.get():
                more_row.pack(fill="x", pady=(6, 0))
                self._update_more_options()
            else:
                more_row.pack_forget()

        _text_toggle(
            decision_row, more_visible, "More options", "Fewer options", toggle_more,
        ).pack(side="left", padx=(8, 0))
        self._select_all_var = tk.BooleanVar(value=False)
        self._memes_var = tk.BooleanVar(value=False)
        self._filters_before_memes = ("All", "All")
        self._send_review_button = ttk.Button(
            more_row, text="Send to Review",
            command=lambda: self._set_cleanup_decision("review"),
        )
        self._clear_decision_button = ttk.Button(
            more_row, text="Clear decision", command=self._clear_cleanup_decision,
        )
        self._select_all_check = ttk.Checkbutton(
            more_row, text="Select all filtered (0)", variable=self._select_all_var,
            command=self._toggle_select_all,
        )
        ttk.Checkbutton(
            more_row, text="Show only undecided", variable=self.unmarked_only_var,
            command=self._apply_filters,
        )
        self._memes_check = ttk.Checkbutton(
            more_row, text="Show memes and quotes (0)", variable=self._memes_var,
            command=self._toggle_memes,
        )
        self._restore_decisions_button = ttk.Button(
            more_row, text="Restore saved decisions", command=self._restore_saved_decisions,
        )
        self._wrap_controls(more_row)
        body.pack(fill="both", expand=True)
        self._init_sash(body, 0.68)
        self._update_folder_controls()

    def _toggle_memes(self) -> None:
        if self._memes_var.get():
            self._filters_before_memes = (
                self.category_filter_var.get(), self.visual_filter_var.get(),
            )
            self._review_likely_forwards()
            return
        category, visual = self._filters_before_memes
        self.category_filter_var.set(category)
        self.visual_filter_var.set(visual)
        self._apply_filters()

    def _toggle_select_all(self) -> None:
        if self._select_all_var.get():
            self._select_visible_batch()
        else:
            self.cleanup_tree.selection_set(())

    def _review_likely_forwards(self) -> None:
        self.category_filter_var.set("Review")
        self.visual_filter_var.set("Forwarded graphic")
        self._apply_filters()

    def _apply_filters(self) -> None:
        self._gallery_page = 0
        self._render_cleanup()

    def _clear_filters(self) -> None:
        self.category_filter_var.set("All")
        self.visual_filter_var.set("All")
        self.unmarked_only_var.set(False)
        self._apply_filters()

    def _build_organize_tab(self, tab: ttk.Frame) -> None:
        ttk.Label(
            tab, text="Organize reviewed photos", font=("TkDefaultFont", 14, "bold")
        ).pack(anchor="w")
        organize = ttk.LabelFrame(tab, text="Sort into folders", padding=10)
        organize.pack(fill="x", pady=(8, 0))
        hint = ttk.Label(
            organize, text="Preview the folder layout before copying or moving photos. Copy keeps the originals in place.",
            justify="left",
        )
        hint.pack(anchor="w", fill="x")
        self._wrap_to(hint, organize)
        self.segregate_button = ttk.Button(
            organize,
            text="Preview sorting plan...",
            command=self._show_segregation_dialog,
        )
        self.segregate_button.pack(anchor="w", pady=(8, 0))

        danger = ttk.LabelFrame(tab, text="Delete reviewed files", padding=10)
        danger.pack(fill="x", pady=(8, 0))
        hint = ttk.Label(
            danger, text="Mark photos for removal in Scan and review. Check the safety report before sending files to the Recycle Bin.",
            justify="left",
        )
        hint.pack(anchor="w", fill="x")
        self._wrap_to(hint, danger)
        ttk.Label(danger, text="Source folder").pack(anchor="w", pady=(8, 0))
        self.deletion_source = ttk.Combobox(danger, state="readonly", values=())
        self.deletion_source.pack(fill="x", pady=(4, 0))
        self.deletion_source.bind(
            "<<ComboboxSelected>>", lambda _event: self._update_result_actions()
        )
        self.plan_button = ttk.Button(
            danger, text="Review marked files...", command=self._start_deletion_plan
        )
        self.plan_button.pack(anchor="w", pady=(8, 0))

    def _show_settings(self) -> None:
        dialog = tk.Toplevel(self.root)
        style_toplevel(dialog)
        dialog.title("PhotoSift settings")
        self._size_dialog(dialog, 720, 540)
        dialog.transient(self.root)
        dialog.grab_set()
        footer = ttk.Frame(dialog, padding=8)
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text="Close", command=dialog.destroy).pack(side="right")
        ttk.Button(footer, text="Report a bug...", command=self._report_bug).pack(side="left")
        frame = self._scrollable_dialog_body(dialog)
        ttk.Label(frame, text="Settings", font=("TkDefaultFont", 14, "bold")).pack(anchor="w")

        general = ttk.LabelFrame(frame, text="General", padding=10)
        general.pack(fill="x", pady=(12, 0))
        ttk.Label(general, text="Theme").grid(row=0, column=0, sticky="w")
        self.theme_box = ttk.Combobox(
            general,
            textvariable=self.theme_var,
            values=list(THEME_LABELS.values()),
            state="readonly",
            width=18,
        )
        self.theme_box.grid(row=0, column=1, sticky="w", padx=10)
        self.theme_box.bind("<<ComboboxSelected>>", self._change_theme)

        technical = ttk.Frame(frame)
        self._build_classification_rules(technical)
        advanced_visible = tk.BooleanVar(value=False)

        def toggle_technical_settings() -> None:
            if advanced_visible.get():
                technical.pack(fill="x")
            else:
                technical.pack_forget()

        _text_toggle(
            frame, advanced_visible, "Show advanced settings", "Hide advanced settings",
            toggle_technical_settings,
        ).pack(anchor="w", pady=(6, 0))

        performance = ttk.LabelFrame(technical, text="Performance", padding=10)
        performance.pack(fill="x", pady=(12, 0))
        ttk.Label(performance, text="Processing mode").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            performance,
            textvariable=self.execution_mode_var,
            values=("Automatic", "CPU", "GPU"),
            state="readonly",
            width=18,
        ).grid(row=0, column=1, sticky="w", padx=10)
        ttk.Label(
            performance,
            text=(
                "Automatic uses a compatible local GPU when available and safely falls "
                "back to CPU. GPU mode reports an error if acceleration is unavailable."
            ),
            style="Status.TLabel",
            wraplength=620,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))

        data = ttk.LabelFrame(technical, text="Data and privacy", padding=10)
        data.pack(fill="x", pady=(12, 0))
        ttk.Label(data, text="Local database").grid(row=0, column=0, sticky="w")
        ttk.Entry(data, textvariable=self.database_var, state="readonly").grid(
            row=0, column=1, sticky="ew", padx=10
        )
        ttk.Label(
            data,
            text="Stores protected faces and review decisions locally; it never contains image files.",
            style="Status.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        data.columnconfigure(1, weight=1)

        advanced = ttk.LabelFrame(technical, text="Advanced face detection", padding=10)
        advanced.pack(fill="x", pady=(12, 0))
        ttk.Label(advanced, text="Face confidence").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(
            advanced, from_=0.80, to=0.99, increment=0.005,
            textvariable=self.face_threshold_var, width=8,
        ).grid(row=0, column=1, sticky="w", padx=10)
        ttk.Label(advanced, text="Minimum face size (pixels)").grid(row=0, column=2, sticky="w")
        ttk.Spinbox(
            advanced, from_=10, to=80, increment=2,
            textvariable=self.min_face_size_var, width=8,
        ).grid(row=0, column=3, sticky="w", padx=10)
        ttk.Label(
            advanced,
            text="Lower values may find more faces but can also introduce false detections.",
            style="Status.TLabel",
        ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Label(advanced, text="Match strictness").grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Spinbox(
            advanced, from_=0.36, to=0.80, increment=0.01,
            textvariable=self.match_threshold_var, width=8,
        ).grid(row=2, column=1, sticky="w", padx=10, pady=(8, 0))
        ttk.Label(
            advanced,
            text="Raise this (try 0.55) if relatives are matched as a protected person.",
            style="Status.TLabel",
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 0))

    @staticmethod
    def _set_review_sash(body: ttk.Panedwindow, tab: ttk.Frame) -> None:
        width = tab.winfo_width()
        if width > 1:
            body.sashpos(0, round(width * 0.68))

    def _choose_reference(self) -> None:
        selected = choose_folder(
            title="Choose reference photo folder",
            initialdir=self.reference_var.get().strip() or None,
            parent=self.root,
        )
        if selected:
            self.reference_var.set(selected)
            self.reference_name_var.set(folder_display_name(selected))
            self.enroll_button.pack(side="left", padx=(8, 0))
            self.reference_name_label.pack(side="left", padx=10)
            self.cluster_status_var.set("Choose Find people to look for faces in this folder.")
            self._update_setup_navigation()
            self.enroll_button.focus_set()

    def _choose_cleanup(self) -> None:
        if self._busy:
            return
        selected = choose_folder(
            title="Choose photo folder to review",
            initialdir=self.cleanup_var.get().strip() or None,
            parent=self.root,
        )
        if selected:
            folder = Path(selected).expanduser().resolve()
            for queued in self._cleanup_folders:
                if folder == queued:
                    self._refresh_cleanup_queue(selected=folder)
                    return
                if folder in queued.parents or queued in folder.parents:
                    messagebox.showwarning(
                        "Overlapping folders",
                        "That folder overlaps a folder already in the queue. "
                        "Choose only the parent or the nested folder to avoid analyzing "
                        "the same photos twice.",
                    )
                    return
            self._cleanup_folders.append(folder)
            self._refresh_cleanup_queue(selected=folder)

    def _scan_rules_changed(self) -> None:
        self._scan_options_note.pack(fill="x", pady=(4, 0))

    def _update_folder_controls(self) -> None:
        if self._cleanup_folders:
            self.remove_cleanup_button.pack(side="left", padx=(6, 0))
            self.cleanup_button.pack(side="right")
            self._fit_scan_header()
        else:
            self.remove_cleanup_button.pack_forget()
            self.cleanup_button.pack_forget()
            self.cleanup_queue_list.grid_remove()
            self._scan_options.grid_remove()

    def _scan_folder_label(self, folder: Path) -> str:
        name = folder.name or folder.anchor
        same_name = [
            other for other in self._cleanup_folders
            if other != folder and other.name.casefold() == folder.name.casefold()
        ]
        if not same_name:
            return name
        for depth in range(1, len(folder.parents)):
            suffix = folder.parent.parts[-depth:]
            if all(other.parent.parts[-depth:] != suffix for other in same_name):
                return f"{name} ({Path(*suffix)})"
        return f"{name} ({folder.parent})"

    def _refresh_cleanup_queue(self, *, selected: Path | None = None) -> None:
        self._update_folder_controls()
        self.cleanup_queue_list.delete(0, "end")
        for folder in self._cleanup_folders:
            if folder in self._completed_cleanup_folders:
                state = "Done"
            else:
                state = "Ready"
            self.cleanup_queue_list.insert("end", f"{self._scan_folder_label(folder)}  |  {state}")
        if selected is None and self._cleanup_folders:
            selected = self._cleanup_folders[0]
        if selected is not None and selected in self._cleanup_folders:
            index = self._cleanup_folders.index(selected)
            self.cleanup_queue_list.selection_set(index)
            self.cleanup_queue_list.see(index)
            self.cleanup_var.set(str(selected))
            count = len(self._cleanup_folders)
            self.cleanup_name_var.set(
                folder_display_name(str(selected))
                if count == 1
                else f"{count} folders selected"
            )
        else:
            self.cleanup_var.set("")
            self.cleanup_name_var.set("No folder selected")

    def _select_cleanup_queue_item(self, _event: object | None = None) -> None:
        selection = self.cleanup_queue_list.curselection()
        if not selection:
            return
        folder = self._cleanup_folders[int(selection[0])]
        self.cleanup_var.set(str(folder))

    def _remove_cleanup_folders(self) -> None:
        if self._busy:
            return
        selected = set(int(index) for index in self.cleanup_queue_list.curselection())
        if not selected:
            return
        removed = {
            folder
            for index, folder in enumerate(self._cleanup_folders)
            if index in selected
        }
        self._cleanup_folders = [
            folder
            for index, folder in enumerate(self._cleanup_folders)
            if index not in selected
        ]
        self._completed_cleanup_folders.difference_update(removed)
        self._refresh_cleanup_queue()
        if any(item.image.root.resolve() in removed for item in self._recommendations.values()):
            self._recommendations = {
                key: item for key, item in self._recommendations.items()
                if item.image.root.resolve() not in removed
            }
            self._decisions = {
                path: decision for path, decision in self._decisions.items()
                if str(path) in self._recommendations
            }
            self._update_completed_results(organize=bool(self.deletion_source.cget("values")))

    def _open_selected_folder(self, variable: tk.StringVar, label: str) -> None:
        value = variable.get().strip()
        folder = Path(value).expanduser()
        if not value or not folder.is_dir():
            messagebox.showwarning(
                "Folder unavailable", f"Choose a valid {label} first."
            )
            return
        try:
            if sys.platform.startswith("win"):
                command = ["explorer", str(folder)]
            elif sys.platform == "darwin":
                command = ["open", str(folder)]
            else:
                command = ["xdg-open", str(folder)]
            subprocess.Popen(  # noqa: S603 - fixed executable and user-selected path
                command,
                start_new_session=True,
            )
        except OSError as error:
            messagebox.showerror(
                "Could not open folder", f"The file manager could not open it:\n{error}"
            )

    def _face_settings(self) -> tuple[float, int]:
        try:
            threshold = float(self.face_threshold_var.get())
            min_size = int(self.min_face_size_var.get())
        except (tk.TclError, ValueError) as error:
            raise ValueError("face confidence and minimum size must be numbers") from error
        if not 0.5 <= threshold <= 0.99:
            raise ValueError("face confidence must be between 0.50 and 0.99")
        if not 10 <= min_size <= 200:
            raise ValueError("minimum face size must be between 10 and 200 pixels")
        return threshold, min_size

    def _match_threshold(self) -> float:
        try:
            value = float(self.match_threshold_var.get())
        except (tk.TclError, ValueError):
            return DEFAULT_MATCH_STRICTNESS
        return min(0.80, max(0.36, value))

    def _execution_mode(self) -> str:
        return self.execution_mode_var.get().strip().lower()

    def _face_engine(self, threshold: float, min_size: int) -> OpenCvFaceEngine:
        capability = select_backend(self._execution_mode())
        accelerated = capability.backend_id == "opencv-cuda"
        kwargs: dict[str, object] = {"runtime_label": capability.backend_id}
        if accelerated:
            import cv2
            kwargs.update(
                dnn_backend=cv2.dnn.DNN_BACKEND_CUDA,
                dnn_target=cv2.dnn.DNN_TARGET_CUDA,
            )
        return OpenCvFaceEngine(
            DEFAULT_DETECTOR_MODEL,
            DEFAULT_RECOGNIZER_MODEL,
            detection_threshold=threshold,
            min_face_size=min_size,
            **kwargs,
        )

    def _cleanup_backend(self, threshold: float, min_size: int):
        capability = select_backend(self._execution_mode())
        if capability.backend_id == "opencv-cuda":
            import cv2
            runtime = dict(
                dnn_backend=cv2.dnn.DNN_BACKEND_CUDA,
                dnn_target=cv2.dnn.DNN_TARGET_CUDA,
                runtime_label="opencv-cuda",
            )
            face = OpenCvFaceEngine(
                DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL,
                detection_threshold=threshold, min_face_size=min_size, **runtime,
            )
            content = OpenCvTextGraphicEngine(DEFAULT_TEXT_MODEL, **runtime)
            primary = OpenCvCudaBackend(face, content)
            if self._execution_mode() == "automatic":
                cpu_face = OpenCvFaceEngine(
                    DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL,
                    detection_threshold=threshold, min_face_size=min_size,
                )
                fallback = OpenCvCpuBackend(
                    cpu_face, OpenCvTextGraphicEngine(DEFAULT_TEXT_MODEL)
                )
                return face, content, AutomaticFallbackBackend(primary, fallback)
            return face, content, primary
        face = OpenCvFaceEngine(
            DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL,
            detection_threshold=threshold, min_face_size=min_size,
        )
        content = OpenCvTextGraphicEngine(DEFAULT_TEXT_MODEL)
        return face, content, OpenCvCpuBackend(face, content)

    def _show_missing_model(self, error: FileNotFoundError) -> None:
        messagebox.showerror(
            "Model file missing",
            f"{error}\n\nIf you installed PhotoSift from a release, extract the full package again. "
            "If you run from source, install the models using the setup guide.",
            parent=self.root,
        )

    def _start_enrollment(self) -> None:
        if self._busy:
            return
        folder = self.reference_var.get().strip()
        if not folder:
            messagebox.showwarning("Reference folder required", "Select a reference folder.")
            return
        database = self.database_var.get().strip()
        try:
            threshold, min_size = self._face_settings()
        except (ValueError, BackendUnavailableError) as error:
            messagebox.showwarning("Invalid face settings", str(error))
            return
        try:
            face_engine = self._face_engine(threshold, min_size)
        except BackendUnavailableError as error:
            if self._execution_mode() == "gpu" and messagebox.askyesno(
                "GPU unavailable",
                f"PhotoSift cannot use the GPU on this installation.\n\n{error}\n\n"
                "Continue with CPU processing?",
            ):
                self.execution_mode_var.set("CPU")
                try:
                    face_engine = self._face_engine(threshold, min_size)
                except FileNotFoundError as cpu_error:
                    self._show_missing_model(cpu_error)
                    return
                except (BackendUnavailableError, RuntimeError) as cpu_error:
                    messagebox.showerror("Processing mode unavailable", str(cpu_error))
                    return
            else:
                return
        except FileNotFoundError as error:
            self._show_missing_model(error)
            return
        except RuntimeError as error:
            messagebox.showerror("Processing mode unavailable", str(error))
            return
        self.cluster_status_var.set("Analyzing reference faces...")
        self._progress_backend_var.set("")
        self._run_with_progress(
            lambda progress, cancel_event, pause_controller: enroll_reference_folder(
                folder, database, face_engine, progress=progress,
                cancel_event=cancel_event, pause_controller=pause_controller,
            ),
            self._enrollment_finished,
            title="Finding people",
            description="PhotoSift scans reference photos, finds faces, and groups similar faces locally.",
        )

    def _enrollment_finished(self, summary: EnrollmentSummary) -> None:
        if summary.clusters:
            status = (
                f"{len(summary.clusters)} groups found in {summary.images_with_faces} photos. "
                "Select the people you want to protect."
            )
        else:
            status = "No face groups found. Choose a folder with clear photos of people and try again."
        failures = summary.result.failures
        if failures:
            skipped = f"{len(failures):,} entries" if len(failures) > 1 else "1 entry"
            status += f" {skipped} could not be processed."
        self.cluster_status_var.set(status)
        self._refresh_clusters(summary.enrollment_run_id)
        if failures:
            examples = "\n".join(
                f"{failure.path.name}: {failure.reason}" for failure in failures[:4]
            )
            messagebox.showwarning(
                "Some reference photos could not be processed",
                f"PhotoSift found {len(failures):,} errors. "
                "Any face groups it found are still available.\n\n"
                f"{examples}",
                parent=self.root,
            )

    def _refresh_clusters(self, run_id: int | None = None) -> None:
        try:
            store = PeopleStore(self.database_var.get().strip())
            clusters = store.list_clusters(run_id)
            self._repeated_clusters = store.repeated_clusters(clusters[0].run_id) if clusters else {}
        except Exception as error:
            messagebox.showerror("Could not load clusters", str(error))
            return
        self.cluster_tree.delete(*self.cluster_tree.get_children())
        self._cluster_items = {item.cluster_id: item for item in clusters}
        for item in clusters:
            self.cluster_tree.insert(
                "",
                "end",
                iid=item.cluster_id,
                text=item.cluster_id,
                values=(
                    item.face_count,
                    item.decision or (
                        "Already saved" if self._repeated_clusters.get(item.cluster_id) is not None
                        else "Confirm saved person" if item.cluster_id in self._repeated_clusters
                        else "review"
                    ),
                    item.person_label or "",
                    str(item.representative_path),
                ),
            )
        if clusters:
            self._people_results.pack(fill="both", expand=True)
        else:
            self._people_results.pack_forget()
        self._update_setup_navigation()
        if clusters and run_id is None:
            self.cluster_status_var.set(
                f"{sum(item.decision == 'protected' for item in clusters)} of "
                f"{len(clusters)} groups protected."
            )

    def _selected_clusters(self) -> list[str]:
        return list(self.cluster_tree.selection())

    def _attach_selected_examples(self) -> None:
        selected = self._selected_clusters()
        if len(selected) == 1 and not self._busy:
            cluster = self._cluster_items.get(selected[0])
            if cluster is not None:
                self._show_protected_people(attach=cluster)

    def _protect_selected(self) -> None:
        selected = self._selected_clusters()
        if not selected:
            messagebox.showwarning(
                "Select people",
                "Select one or more detected groups to protect.",
            )
            return
        store = PeopleStore(self.database_var.get().strip())
        label = self.person_label_var.get().strip() or None
        for cluster_id in selected:
            if cluster_id in self._repeated_clusters and self._repeated_clusters[cluster_id] is None:
                self._show_protected_people(attach=self._cluster_items[cluster_id])
                return
        try:
            person_ids = [
                self._cluster_items[cluster_id].person_id
                or self._repeated_clusters.get(cluster_id)
                or store.protect_clusters(
                    [cluster_id], run_id=self._cluster_items[cluster_id].run_id, label=label,
                )
                for cluster_id in selected
            ]
        except Exception as error:
            messagebox.showerror("Could not protect people", str(error))
            return
        self._session_person_ids.update(person_ids)
        self.person_label_var.set("")
        self._refresh_clusters()
        self._update_setup_navigation()
        self.cluster_status_var.set(
            f"Protected {len(person_ids)} selected group(s). You can continue to scan."
        )
        self.continue_to_scan.focus_set()

    def _merge_selected(self) -> None:
        selected = self._selected_clusters()
        if len(selected) < 2:
            messagebox.showwarning(
                "Select multiple groups",
                "Select two or more groups belonging to the same person, then choose Merge selected.",
            )
            return
        if not messagebox.askyesno(
            "Merge detected groups",
            f"Treat these {len(selected)} groups as the same protected person? Use this for different ages or appearances of one person.",
        ):
            return
        self._save_protected_clusters(selected, "Groups merged and protected")

    def _save_protected_clusters(self, selected: list[str], title: str) -> None:
        try:
            person_id = PeopleStore(self.database_var.get().strip()).protect_clusters(
                selected, label=self.person_label_var.get().strip() or None
            )
        except Exception as error:
            messagebox.showerror("Could not protect clusters", str(error))
            return
        self._session_person_ids.add(person_id)
        self._update_setup_navigation()
        self.person_label_var.set("")
        self._refresh_clusters()
        messagebox.showinfo(
            title,
            f"Saved protected person #{person_id} from {len(selected)} cluster(s).",
        )

    def _ignore_selected(self) -> None:
        selected = self._selected_clusters()
        if not selected:
            messagebox.showwarning("Select clusters", "Select one or more clusters.")
            return
        try:
            PeopleStore(self.database_var.get().strip()).ignore_clusters(selected)
        except Exception as error:
            messagebox.showerror("Could not ignore clusters", str(error))
            return
        self._refresh_clusters()

    def _show_cluster_preview(self, _event: object | None = None) -> None:
        for widget in self.cluster_examples.winfo_children():
            widget.destroy()
        self.cluster_preview.configure(image="", text="Select a person group to see examples.")
        self._cluster_preview_photos.clear()
        selected = self._selected_clusters()
        self._update_people_actions()
        if not selected:
            return
        item = self._cluster_items.get(selected[0])
        if item is None:
            return
        try:
            examples = PeopleStore(self.database_var.get().strip()).cluster_face_examples(item)
        except (OSError, sqlite3.Error):
            examples = ()
        for index, (path, face) in enumerate(examples):
            try:
                photo = self._face_crop(path, face)
            except (OSError, ValueError, Image.DecompressionBombError, tk.TclError):
                continue
            self._cluster_preview_photos.append(photo)
            ttk.Label(self.cluster_examples, image=photo).grid(
                row=index // 4, column=index % 4, padx=3, pady=2,
            )
        self._resize_cluster_preview()

    def _resize_cluster_preview(self) -> None:
        selected = self._selected_clusters()
        if not selected:
            return
        item = self._cluster_items.get(selected[0])
        if item is None:
            return
        try:
            self._cluster_original_photo = self._thumbnail(
                item.representative_path, self._preview_bounds(self._cluster_preview_slot),
                enlarge=True,
            )
            self.cluster_preview.configure(image=self._cluster_original_photo, text="")
        except (OSError, ValueError, Image.DecompressionBombError, tk.TclError):
            self.cluster_preview.configure(image="", text="Original photo unavailable.")

    def _update_people_actions(self) -> None:
        count = len(self.cluster_tree.selection())
        for button, minimum in (
            (self.protect_button, 1), (self.ignore_button, 1), (self.merge_button, 2),
        ):
            button.configure(state="normal" if count >= minimum and not self._busy else "disabled")

        selection = self.cluster_tree.selection()
        cluster = self._cluster_items.get(selection[0]) if count == 1 else None
        self._attach_examples_button.configure(
            state="normal" if cluster and cluster.person_id is None
            and self._repeated_clusters.get(cluster.cluster_id) is None
            and not self._busy else "disabled"
        )

    @staticmethod
    def _report_bug() -> None:
        url = "https://github.com/joyboy147/PhotoSift/issues/new"
        try:
            if webbrowser.open(url):
                return
        except (OSError, webbrowser.Error):
            pass
        messagebox.showinfo("Report a bug", f"Open this address in your browser:\n{url}")

    def _build_classification_rules(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="Classification rules", padding=10)
        frame.pack(fill="x", pady=(12, 0))
        ttk.Label(frame, text="These rules change suggestions on the next scan.").pack(anchor="w")
        ttk.Label(
            frame, text="Include graphics with small faces makes Flag shared graphics more "
            "aggressive. For example, it can suggest a quote card with a tiny portrait for removal. "
            "It requires Flag shared graphics to be on. Protected people still take priority.",
            wraplength=440, justify="left",
        ).pack(anchor="w", pady=(4, 0))
        for label, variable in (
            ("Mark low-text photos Important", self.keep_photo_like_var),
            ("Include graphics with small faces", self.clean_forwarded_clutter_var),
        ):
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=(8, 0))
            rule_label = ttk.Label(row, text=label, justify="left")
            choice = ttk.Combobox(row, values=("On", "Off"), state="readonly", width=5)
            choice.set("On" if variable.get() else "Off")

            def update_rule(_event, *, control=choice, setting=variable) -> None:
                setting.set(control.get() == "On")
                self._scan_rules_changed()

            choice.bind("<<ComboboxSelected>>", update_rule)
            choice.pack(side="right")
            rule_label.pack(side="left", fill="x", expand=True, padx=(0, 12))
            self._wrap_to(rule_label, row, margin=90)

    def _start_cleanup(self) -> None:
        policy = CleanupPolicy(
            keep_photo_like=self.keep_photo_like_var.get(),
            deletion_for_forwards=self.deletion_for_forwards_var.get(),
            deletion_for_duplicates=self.deletion_for_duplicates_var.get(),
            clean_forwarded_clutter=self.clean_forwarded_clutter_var.get(),
            text_cleanup=self.text_cleanup_var.get(),
        )
        folders = tuple(self._cleanup_folders)
        if not folders:
            messagebox.showwarning(
                "No folders to analyze",
                "Add at least one folder to scan.",
            )
            return
        if self._busy:
            return
        database = self.database_var.get().strip()
        try:
            threshold, min_size = self._face_settings()
        except ValueError as error:
            messagebox.showwarning("Invalid face settings", str(error))
            return
        try:
            face_engine, content_engine, backend = self._cleanup_backend(threshold, min_size)
        except BackendUnavailableError as error:
            if self._execution_mode() == "gpu" and messagebox.askyesno(
                "GPU unavailable",
                f"PhotoSift cannot use the GPU on this installation.\n\n{error}\n\n"
                "Continue with CPU processing?",
            ):
                self.execution_mode_var.set("CPU")
                try:
                    face_engine, content_engine, backend = self._cleanup_backend(
                        threshold, min_size
                    )
                except FileNotFoundError as cpu_error:
                    self._show_missing_model(cpu_error)
                    return
                except (BackendUnavailableError, RuntimeError) as cpu_error:
                    messagebox.showerror("Processing mode unavailable", str(cpu_error))
                    return
            else:
                if self._execution_mode() != "gpu":
                    messagebox.showerror("Processing mode unavailable", str(error))
                return
        except FileNotFoundError as error:
            self._show_missing_model(error)
            return
        except RuntimeError as error:
            messagebox.showerror("Processing mode unavailable", str(error))
            return
        model_keys = getattr(backend, "compatible_face_model_keys", (backend.face_model_key,))
        session_people = frozenset(self._session_person_ids)
        try:
            people = PeopleStore(database)
            protected = any(
                people.load_protected_embeddings(key, person_ids=session_people) for key in model_keys
            )
        except Exception as error:
            messagebox.showerror("Could not load protected people", str(error))
            return
        if not protected:
            self.notebook.select(0)
            messagebox.showwarning(
                "Protect people before scanning",
                "Choose at least one saved person with face examples for the current settings, or add reference photos.",
                parent=self.root,
            )
            return
        self._progress_backend_var.set(f"Active backend: {backend.capabilities.label}")
        self._recommendations.clear()
        self._streaming_counts.clear()
        self._marked_count = self._marked_bytes = 0
        self._clear_filters()
        self._gallery_rendered = None
        self._set_result_counts(0, 0, 0)
        self._decisions.clear()
        self._restored.clear()
        self._update_restored_notice()
        self.deletion_source.configure(values=())
        self.deletion_source.set("")
        self._update_result_actions()
        self._render_cleanup()
        self._completed_cleanup_folders.difference_update(folders)
        self._refresh_cleanup_queue(selected=folders[0])
        self._scan_options_note.pack_forget()
        self._cleanup_base_status = f"Analyzing {len(folders)} queued folder(s)..."
        self.cleanup_status_var.set(self._cleanup_base_status)

        match_threshold = self._match_threshold()

        def analyse_queue(progress, cancel_event, pause_controller):
            summaries: list[CleanupSummary] = []
            for index, folder in enumerate(folders, 1):
                if cancel_event.is_set():
                    raise OperationCancelled("Scan cancelled before the next folder.")

                def folder_progress(update: ProgressUpdate) -> None:
                    progress(
                        ProgressUpdate(
                            stage=f"Folder {index} of {len(folders)}: {update.stage}",
                            completed=update.completed,
                            total=update.total,
                            processed_bytes=update.processed_bytes,
                            total_bytes=update.total_bytes,
                            succeeded=update.succeeded,
                            skipped=update.skipped,
                            failed=update.failed,
                            detail=(
                                f"{folder.name}: {update.detail}"
                                if update.detail
                                else folder.name
                            ),
                        )
                    )

                summaries.append(
                    analyse_cleanup_folder(
                        folder,
                        database,
                        face_engine,
                        content_engine=content_engine,
                        backend=backend,
                        match_threshold=match_threshold,
                        progress=folder_progress,
                        cancel_event=cancel_event,
                        pause_controller=pause_controller,
                        result_callback=self._partial_recommendation_queue.put,
                        policy=policy,
                        protected_person_ids=session_people,
                    )
                )
            return tuple(summaries)

        self._run_with_progress(
            analyse_queue,
            self._cleanup_queue_finished,
            title="Analyzing photos",
            inline=True,
            description=(
                "PhotoSift is scanning and analyzing the queued folders locally. "
                "You can cancel safely between images."
            ),
        )

    def _cleanup_queue_finished(self, summaries: tuple[CleanupSummary, ...]) -> None:
        recommendations = tuple(
            item for summary in summaries for item in summary.recommendations
        )
        self._recommendations = {
            str(item.image.path): item for item in recommendations
        }
        self._completed_cleanup_folders.update(
            summary.result.root.resolve() for summary in summaries
        )
        self._refresh_cleanup_queue()
        self._update_completed_results()
        failures = tuple(failure for summary in summaries for failure in summary.result.failures)
        if failures:
            examples = "\n".join(
                f"{failure.path.name}: {failure.reason}" for failure in failures[:4]
            )
            messagebox.showwarning(
                "Some files or folders could not be read",
                f"PhotoSift found {len(failures):,} read errors. "
                f"The results include {len(recommendations):,} readable photos.\n\n{examples}",
                parent=self.root,
            )
        elif not recommendations:
            messagebox.showinfo(
                "Scan complete",
                "No supported photos were found. Choose another folder or scan again.",
                parent=self.root,
            )

    def _update_completed_results(self, *, organize: bool = True) -> None:
        recommendations = tuple(self._recommendations.values())
        sources = tuple(sorted({str(item.image.root.resolve()) for item in recommendations}))
        self.deletion_source.configure(values=sources if organize else ())
        self.deletion_source.set(sources[0] if organize and len(sources) == 1 else "")
        important = sum(item.category == "important" for item in recommendations)
        review = sum(item.category == "review" for item in recommendations)
        deletion = sum(
            item.category == "suggested_for_deletion" for item in recommendations
        )
        deletion_bytes = sum(
            item.image.size_bytes
            for item in recommendations
            if item.category == "suggested_for_deletion"
        )
        self._set_result_counts(important, review, deletion)
        self._cleanup_base_status = (
            f"{len(recommendations):,} photos across {len(sources)} "
            f"{'folder' if len(sources) == 1 else 'folders'}"
            f"  |  {format_bytes(deletion_bytes)} suggested for removal"
        )
        self.cleanup_status_var.set(self._cleanup_base_status)
        self._render_cleanup()
        self._update_decision_summary()

    def _append_partial_recommendations(
        self, items: tuple[ImageRecommendation, ...]
    ) -> None:
        if not items:
            return
        for item in items:
            path = item.image.path
            prior = self._recommendations.get(str(path))
            if prior is not None:
                self._streaming_counts[prior.category] -= 1
            self._recommendations[str(path)] = item
            self._streaming_counts[item.category] += 1
        self._set_result_counts(
            self._streaming_counts["important"], self._streaming_counts["review"],
            self._streaming_counts["suggested_for_deletion"],
        )
        self._cleanup_base_status = f"Scan in progress  |  {len(self._recommendations):,} results available"
        self._render_cleanup(items)
        self._update_decision_summary(recount=False)

    def _set_result_counts(self, important: int, review: int, deletion: int) -> None:
        counts = (important + review + deletion, important, review, deletion)
        for (variable, label), count in zip(self._result_counts.values(), counts):
            variable.set(f"{label} ({count:,})")

    def _toggle_gallery(self) -> None:
        visible = not self._gallery_visible.get()
        self._gallery_visible.set(visible)
        if visible:
            self._gallery.grid()
            self._gallery.tkraise()
            self._schedule_gallery()
        else:
            self._gallery.grid_remove()
            self.cleanup_tree.focus_set()
        # Photo view gives the folder and scan setup area to the pictures.
        if visible:
            self._scan_controls.pack_forget()
        else:
            before = self._scan_progress_slot if self._scan_progress_slot.winfo_manager() else self._scan_results
            self._scan_controls.pack(before=before, fill="x")
        self._fit_scan_header()
        self._gallery_toggle.configure(text="Show list" if visible else "Show photos")

    def _turn_gallery_page(self, offset: int) -> None:
        self._gallery_page += offset
        self._render_gallery()

    def _schedule_gallery(self) -> None:
        if self._gallery_visible.get() and self._gallery_job is None:
            self._gallery_job = self.root.after(120, self._render_gallery)

    def _resize_gallery(self) -> None:
        size = (
            max(96, self._gallery_tiles.winfo_width() // 2 - 24),
            # Leave room in each tile for the file name and recommendation.
            max(64, self._gallery_tiles.winfo_height() // 2 - 64),
        )
        if size != self._gallery_tile_size:
            self._gallery_tile_size = size
            self._gallery_rendered = None
            self._render_gallery()

    def _render_gallery(self) -> None:
        if self._gallery_job is not None:
            self.root.after_cancel(self._gallery_job)
            self._gallery_job = None
        if not self._gallery_visible.get():
            return
        items = self.cleanup_tree.get_children()
        page_size = 4
        last_page = max(0, (len(items) - 1) // page_size)
        self._gallery_page = min(max(0, self._gallery_page), last_page)
        start = self._gallery_page * page_size
        page = items[start:start + page_size]
        self._gallery_range.configure(
            text=f"{start + 1:,}-{start + len(page):,} of {len(items):,}" if page else "",
        )
        self._gallery_previous.configure(state="normal" if self._gallery_page else "disabled")
        self._gallery_next.configure(state="normal" if self._gallery_page < last_page else "disabled")
        if page == self._gallery_rendered:
            self._update_gallery_selection()
            return
        self._gallery_rendered = page
        for widget in self._gallery_tiles.winfo_children():
            widget.destroy()
        self._gallery_images.clear()
        self._gallery_buttons.clear()
        if not page:
            ttk.Label(self._gallery_tiles, text="No photos in this view.").grid(
                row=0, column=0, columnspan=2, sticky="w", padx=8,
            )
        for index, item_id in enumerate(page):
            item = self._recommendations[item_id]
            button = ttk.Button(
                self._gallery_tiles, text=item.image.path.name, compound="top",
                command=lambda path=item_id: self._toggle_gallery_selection(path),
                width=20,
            )
            try:
                photo = self._thumbnail(item.image.path, self._gallery_tile_size)
                self._gallery_images.append(photo)
                button.configure(image=photo)
            except (OSError, ValueError, Image.DecompressionBombError, tk.TclError):
                pass
            button.grid(row=index // 2, column=index % 2, sticky="nsew", padx=3, pady=3)
            self._gallery_buttons[item_id] = button
        self._update_gallery_selection()

    def _toggle_gallery_selection(self, item_id: str) -> None:
        if item_id in self.cleanup_tree.selection():
            self.cleanup_tree.selection_remove(item_id)
        else:
            self.cleanup_tree.focus(item_id)
            self.cleanup_tree.selection_add(item_id)

    def _update_gallery_selection(self) -> None:
        selected = set(self.cleanup_tree.selection())
        for item_id, button in self._gallery_buttons.items():
            item = self._recommendations.get(item_id)
            if item is None:
                continue
            decision = self._decisions.get(item.image.path)
            detail = DECISION_LABELS[decision] if decision else recommendation_values(item)[0]
            marker = "Selected | " if item_id in selected else ""
            name = item.image.path.name
            short_name = name if len(name) <= 25 else f"{name[:15]}...{name[-7:]}"
            button.configure(text=f"{short_name}\n{marker}{detail}")

    def _render_cleanup(self, added: tuple[ImageRecommendation, ...] | None = None) -> None:
        if self._recommendations:
            self._scan_results.pack(fill="both", expand=True)
        else:
            if self._gallery_visible.get() is True:
                self._toggle_gallery()
            self._scan_results.pack_forget()
        if added is not None:
            self._visible_result_count += self._insert_cleanup_rows(
                (str(item.image.path), item) for item in added
            )
            self._update_filtered_count()
            self._schedule_gallery()
            return
        selected_ids = tuple(self.cleanup_tree.selection())
        focused_id = self.cleanup_tree.focus()
        scroll_position = self.cleanup_tree.yview()[0]
        horizontal_position = self.cleanup_tree.xview()[0]
        self.cleanup_tree.delete(*self.cleanup_tree.get_children())
        self._duplicate_highlighted = []
        self._duplicate_keepers = {
            item.duplicate_of for item in self._recommendations.values()
            if item.duplicate_of is not None
        }
        self._visible_result_count = self._insert_cleanup_rows(sorted(self._recommendations.items()))
        visible_ids = set(self.cleanup_tree.get_children())
        restored = [item_id for item_id in selected_ids if item_id in visible_ids]
        if restored:
            self.cleanup_tree.selection_set(restored)
            self._highlight_duplicate_links()
        if focused_id in visible_ids:
            self.cleanup_tree.focus(focused_id)
        self.cleanup_tree.yview_moveto(scroll_position)
        self.cleanup_tree.xview_moveto(horizontal_position)
        self._update_filtered_count()
        self._schedule_gallery()

    def _update_filtered_count(self) -> None:
        count = self._visible_result_count
        filtered = (
            self.category_filter_var.get() != "All"
            or self.visual_filter_var.get() != "All"
            or self.unmarked_only_var.get()
        )
        if filtered and count < len(self._recommendations):
            self._filter_notice_label.configure(
                text=f"Filtered: showing {count:,} of {len(self._recommendations):,} photos",
            )
            self._filter_notice.pack(after=self._filter_row, fill="x", pady=(4, 0))
        else:
            self._filter_notice.pack_forget()
        self._update_more_options()

    def _update_more_options(self) -> None:
        if not self._more_row.winfo_manager():
            return
        visible = self.cleanup_tree.get_children()
        selection = self.cleanup_tree.selection()
        state = (
            "normal" if selection and not self.keep_button.instate(["disabled"])
            else "disabled"
        )
        self._send_review_button.configure(state=state)
        self._clear_decision_button.configure(state=state)
        self._select_all_var.set(bool(visible) and set(visible) <= set(selection))
        self._select_all_check.configure(
            text=f"Select all filtered ({len(visible):,})",
            state="normal" if visible else "disabled",
        )
        # Never offer a filter that would only produce an empty list.
        memes = sum(
            item.category == "review"
            and item.visual_type == "forwarded_graphic"
            and not (self.unmarked_only_var.get() and item.image.path in self._decisions)
            for item in self._recommendations.values()
        )
        showing_memes = (
            self.category_filter_var.get() == "Review"
            and self.visual_filter_var.get() == "Forwarded graphic"
        )
        self._memes_var.set(showing_memes)
        self._memes_check.configure(
            text=f"Show memes and quotes ({memes:,})",
            state="normal" if memes or showing_memes else "disabled",
        )

    def _insert_cleanup_rows(self, rows) -> int:
        selected_filter = {
            "All": "all",
            "Important": "important",
            "Review": "review",
            "Deletion": "suggested_for_deletion",
        }.get(self.category_filter_var.get(), "all")
        selected_visual = {
            "All": "all",
            "Photo-like": "photo_like",
            "Document-like": "document_like",
            "Forwarded graphic": "forwarded_graphic",
            "Uncertain": "uncertain",
        }.get(self.visual_filter_var.get(), "all")
        protected_only = self.visual_filter_var.get() == PROTECTED_FILTER
        wanted_group = REVIEW_GROUP_FILTERS.get(self.visual_filter_var.get())
        inserted = 0
        for path, item in rows:
            if self.cleanup_tree.exists(path):
                continue
            if self.unmarked_only_var.get() and item.image.path in self._decisions:
                continue
            if selected_filter != "all" and item.category != selected_filter:
                continue
            if selected_visual != "all" and item.visual_type != selected_visual:
                continue
            if protected_only and not (item.best_match and item.best_match.is_confident):
                continue
            if wanted_group and (
                item.category != "review" or review_group(item) != wanted_group
            ):
                continue
            values = recommendation_values(item)
            decision = self._decisions.get(item.image.path, "")
            self.cleanup_tree.insert(
                "",
                "end",
                iid=path,
                values=(values[0], DECISION_LABELS.get(decision, ""), *values[1:]),
                tags=self._recommendation_tags(item),
            )
            inserted += 1
        return inserted

    def _select_visible_batch(self) -> None:
        self.cleanup_tree.selection_set(self.cleanup_tree.get_children())

    def _selected_recommendations(self) -> list[ImageRecommendation]:
        return [
            self._recommendations[item_id]
            for item_id in self.cleanup_tree.selection()
            if item_id in self._recommendations
        ]

    def _confirm_batch_decision(self, count: int, action: str) -> bool:
        if count < 2:
            return True
        category = {
            "All": "All photos", "Important": "Important",
            "Review": "Needs a decision", "Deletion": "Suggested removal",
        }[self.category_filter_var.get()]
        filters = [category]
        if self.visual_filter_var.get() != "All":
            filters.append(self.visual_filter_var.get())
        if self.unmarked_only_var.get():
            filters.append("Only undecided")
        return messagebox.askyesno(
            "Confirm batch decision",
            f"{action} for {count:,} selected photos?\n"
            f"Current filters: {', '.join(filters)}.\n\nYour files will stay in place.",
            parent=self.root, default="no",
        )

    def _set_cleanup_decision(self, decision: UserDecision) -> None:
        selected = self._selected_recommendations()
        if not selected:
            messagebox.showwarning("Select images", "Select one or more images first.")
            return
        actions = {"keep": "Set Keep", "review": "Set Send to Review", "delete": "Set Mark for removal"}
        if not self._confirm_batch_decision(len(selected), actions[decision]):
            return
        if decision == "delete":
            important = [
                item for item in selected
                if item.best_match is not None and item.best_match.is_confident
            ]
            if important and not messagebox.askyesno(
                "Protected-person warning",
                f"{len(important)} selected image(s) contain a confident protected-person "
                "match. Mark them for deletion anyway? Nothing will be deleted yet.",
            ):
                return
        try:
            store = DecisionStore(self.database_var.get().strip())
            store.set_many((item.image for item in selected), decision)
        except Exception as error:
            messagebox.showerror("Could not save decision", str(error))
            return
        self._decisions.update({item.image.path: decision for item in selected})
        self._restored.difference_update(item.image.path for item in selected)
        self._refresh_decisions(selected)

    def _clear_cleanup_decision(self) -> None:
        selected = [item for item in self._selected_recommendations() if item.image.path in self._decisions]
        if not selected:
            messagebox.showwarning("Select reviewed images", "Select one or more images with a decision in this scan.")
            return
        if not self._confirm_batch_decision(len(selected), "Clear decisions"):
            return
        try:
            store = DecisionStore(self.database_var.get().strip())
            store.clear_many(item.image for item in selected)
        except Exception as error:
            messagebox.showerror("Could not clear decision", str(error))
            return
        for item in selected:
            self._decisions.pop(item.image.path, None)
            self._restored.discard(item.image.path)
        self._refresh_decisions(selected)

    def _refresh_decisions(self, selected: list[ImageRecommendation]) -> None:
        # The undecided filter changes membership. Other filters depend only on
        # the analysis, so keep the existing rows, focus and scroll position.
        if self.unmarked_only_var.get():
            self._render_cleanup()
        else:
            for item in selected:
                path = item.image.path
                iid = str(path)
                if not self.cleanup_tree.exists(iid):
                    continue
                decision = self._decisions.get(path)
                self.cleanup_tree.set(iid, "decision", DECISION_LABELS[decision] if decision else "")
                self.cleanup_tree.item(iid, tags=self._recommendation_tags(item))
            self._highlight_duplicate_links()
            self._update_gallery_selection()
            self._show_cleanup_preview()
        self._update_decision_summary()

    def _restore_saved_decisions(self) -> None:
        if self._busy:
            return
        try:
            saved = DecisionStore(self.database_var.get().strip()).load(
                item.image for item in self._recommendations.values()
                if item.image.path not in self._decisions
            )
        except Exception as error:
            messagebox.showerror("Could not restore decisions", str(error), parent=self.root)
            return
        if not saved:
            messagebox.showinfo(
                "Saved decisions", "There are no other saved decisions for these photos.",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "Restore saved decisions",
            f"Restore {len(saved):,} saved decisions, including any previous marks for removal?",
            parent=self.root, default="no",
        ):
            return
        self._decisions.update(saved)
        self._restored.update(saved)
        self._render_cleanup()
        self._update_decision_summary()

    def _clear_restored_decisions(self) -> None:
        items = [
            item for item in self._recommendations.values()
            if item.image.path in self._restored and item.image.path in self._decisions
        ]
        if not items or self._busy or not messagebox.askyesno(
            "Clear saved decisions",
            f"Clear {len(items):,} decision(s) saved in earlier scans? Your files stay in place.",
            parent=self.root, default="no",
        ):
            return
        try:
            DecisionStore(self.database_var.get().strip()).clear_many(item.image for item in items)
        except Exception as error:
            messagebox.showerror("Could not clear decisions", str(error))
            return
        for item in items:
            self._decisions.pop(item.image.path, None)
        self._restored.clear()
        self._render_cleanup()
        self._update_decision_summary()

    def _update_restored_notice(self) -> None:
        count = len(self._restored.intersection(self._decisions))
        if count:
            self._restored_label.configure(
                text=f"{count:,} decision(s) restored from earlier scans",
            )
            self._restored_notice.pack(after=self._filter_row, fill="x", pady=(4, 0))
        else:
            self._restored_notice.pack_forget()

    def _update_decision_summary(self, *, recount: bool = True) -> None:
        if recount:
            self._update_restored_notice()
            marked = [
                self._recommendations[str(path)].image.size_bytes
                for path, decision in self._decisions.items()
                if decision == "delete" and str(path) in self._recommendations
            ]
            self._marked_count = len(marked)
            self._marked_bytes = sum(marked)
        self._update_result_actions()
        highlighted = len(self._selected_recommendations())
        self.cleanup_status_var.set(
            f"{self._cleanup_base_status} | {highlighted} selected | "
            f"{self._marked_count} marked for removal ({format_bytes(self._marked_bytes)})"
        )

    def _show_segregation_dialog(self) -> None:
        if not self._recommendations:
            messagebox.showwarning("Analyse first", "Analyse a cleanup folder first.")
            return
        dialog = tk.Toplevel(self.root)
        style_toplevel(dialog)
        dialog.title("Organize photos")
        self._size_dialog(dialog, 640, 600)
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        recommendations = tuple(self._recommendations.values())
        decisions = dict(self._decisions)
        organize_roots = sorted(
            {item.image.root.resolve() for item in recommendations},
            key=str,
        )
        multiple_sources = len(organize_roots) > 1

        # Pack the button row first so it always keeps its space at the bottom,
        # even when the content above is taller than the window.
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", side="bottom", pady=(8, 0))
        frame = self._scrollable_dialog_body(frame)
        ttk.Label(
            frame, text=f"Organize {len(self._recommendations):,} photos",
            font=("TkDefaultFont", 13, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            frame,
            text=(
                "Files go into safe, review, or delete folders. Your choices override "
                "PhotoSift's classifications. Files already at the destination are preserved."
            ),
            wraplength=520,
            justify="left",
        ).pack(fill="x", pady=(10, 14))
        counts = {bucket: [0, 0] for bucket in BUCKET_NAMES}
        for item in recommendations:
            decision = decisions.get(item.image.path)
            counts[bucket_for(item, decision)][0 if decision is not None else 1] += 1
        breakdown = ttk.Frame(frame)
        breakdown.pack(anchor="w", pady=(0, 12))
        for column, label in enumerate(("Folder", "Your decisions", "PhotoSift recommendations")):
            ttk.Label(breakdown, text=label).grid(row=0, column=column, sticky="w", padx=(0, 14))
        for row, (bucket, (explicit, suggested)) in enumerate(counts.items(), 1):
            for column, label in enumerate((bucket, f"{explicit:,}", f"{suggested:,}")):
                ttk.Label(breakdown, text=label).grid(row=row, column=column, sticky="w")

        review_subfolders_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            frame, variable=review_subfolders_var,
            text="Split review into likely-remove, unsure and likely-keep folders",
        ).pack(anchor="w", pady=(0, 12))

        ttk.Label(
            frame,
            text="Where should the folders go?",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor="w")
        layout_var = tk.StringVar(value="external" if multiple_sources else "root")
        if multiple_sources:
            ttk.Label(
                frame,
                text=(
                    "A separate destination is required for a multi-folder queue "
                    "so every source remains distinct."
                ),
                style="Status.TLabel",
                wraplength=520,
                justify="left",
            ).pack(anchor="w", padx=(24, 0), pady=(3, 0))
        destination_var = tk.StringVar()
        destination_row = ttk.Frame(frame)
        if multiple_sources:
            destination_row.pack(fill="x", pady=(4, 0))
        ttk.Entry(
            destination_row, textvariable=destination_var, state="readonly"
        ).pack(side="left", fill="x", expand=True)

        def choose_destination() -> None:
            selected = choose_folder(
                title="Choose organized-photo destination",
                initialdir=destination_var.get().strip() or None,
                parent=dialog,
            )
            if selected:
                destination_var.set(selected)
                layout_var.set("external")

        ttk.Button(
            destination_row, text="Choose folder...", command=choose_destination
        ).pack(side="left", padx=(8, 0))

        summary_line = ttk.Frame(frame)
        summary_line.pack(fill="x", pady=(4, 8))
        change_line = ttk.Frame(summary_line)
        change_line.pack(side="right", anchor="n", padx=(8, 0))
        ttk.Button(change_line, text="Change...", command=choose_destination).pack(fill="x")
        use_source = ttk.Button(
            change_line, text="Use source folder", command=lambda: layout_var.set("root"),
        )
        destination_summary = ttk.Label(summary_line, wraplength=400, justify="left")
        destination_summary.pack(side="left", anchor="w", fill="x", expand=True)
        impact_summary = ttk.Label(frame, wraplength=520, justify="left")
        impact_summary.pack(anchor="w", fill="x")
        advanced = ttk.Frame(frame)
        show_advanced = tk.BooleanVar(value=False)

        def toggle_advanced() -> None:
            if show_advanced.get():
                advanced.pack(fill="x")
            else:
                advanced.pack_forget()

        _text_toggle(
            frame, show_advanced, "Show advanced options", "Hide advanced options",
            toggle_advanced,
        ).pack(anchor="w", pady=(8, 0))
        if not multiple_sources:
            for label, layout in (
                ("At the top of the chosen folder", "root"),
                ("Inside every subfolder, beside the originals", "nested"),
                ("Separate destination folder", "external"),
            ):
                ttk.Radiobutton(
                    advanced, text=label, variable=layout_var, value=layout,
                ).pack(anchor="w")
            destination_row.pack(in_=advanced, fill="x", pady=(4, 0))
        mode_var = tk.StringVar(value="copy")
        ttk.Radiobutton(
            advanced,
            text="Copy files (recommended; originals remain where they are)",
            variable=mode_var,
            value="copy",
        ).pack(anchor="w")
        ttk.Radiobutton(
            advanced,
            text="Move files (removes them from their current locations)",
            variable=mode_var,
            value="move",
        ).pack(anchor="w", pady=(6, 0))

        visual_subfolders_var = tk.BooleanVar(value=False)
        _text_toggle(
            advanced, visual_subfolders_var,
            "Add visual-type subfolders", "Remove visual-type subfolders",
        ).pack(anchor="w", pady=(14, 0))

        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")

        def begin() -> None:
            mode = mode_var.get()
            layout = layout_var.get()
            destination = destination_var.get().strip()
            roots = organize_roots
            if len(roots) > 1 and layout != "external":
                messagebox.showwarning(
                    "Separate destination required",
                    "Queued folders must be organized into a separate destination "
                    "so their source structures remain distinct.",
                    parent=dialog,
                )
                return
            if layout == "external" and not destination:
                messagebox.showwarning(
                    "Destination required",
                    "Choose a separate destination folder first.",
                    parent=dialog,
                )
                return
            if layout == "external":
                target = Path(destination).resolve()
                if external_destination_overlaps_source(target, tuple(roots)):
                    messagebox.showwarning(
                        "Choose a separate destination",
                        "Choose a destination where PhotoSift's output folders do not overlap "
                        "any source folders.",
                        parent=dialog,
                    )
                    return
            visual_subfolders = visual_subfolders_var.get()
            review_subfolders = review_subfolders_var.get()
            if mode == "move":
                unreviewed = sum(item.image.path not in decisions for item in recommendations)
                sources = "\n".join(str(root) for root in roots)
                target = destination if layout == "external" else "The source folders listed above"
                if not messagebox.askyesno(
                    "Confirm moving files",
                    f"Move {len(recommendations):,} files? {unreviewed:,} have no saved "
                    "decision and will use PhotoSift's classifications.\n\n"
                    f"Sources:\n{sources}\n\nDestination:\n{target}\n\n"
                    "Moved files will leave their current locations.",
                    parent=dialog, default="no",
                ):
                    return
            dialog.destroy()

            def organize_all(progress, cancel_event, pause_controller):
                grouped = {
                    root: tuple(
                        item for item in recommendations if item.image.root.resolve() == root
                    )
                    for root in roots
                }
                completed = []
                skipped = []
                failed = []
                cancelled = False
                used_labels: set[str] = set()
                for root in roots:
                    label = root.name or "source"
                    base_label = label
                    suffix = 2
                    while label.casefold() in used_labels:
                        label = f"{base_label}-{suffix}"
                        suffix += 1
                    used_labels.add(label.casefold())
                    try:
                        result = segregate_recommendations(
                            root,
                            grouped[root],
                            decisions,
                            mode=mode,  # type: ignore[arg-type]
                            layout=layout,  # type: ignore[arg-type]
                            destination_root=destination or None,
                            source_prefix=label if len(roots) > 1 else None,
                            visual_subfolders=visual_subfolders,
                            review_subfolders=review_subfolders,
                            progress=progress,
                            cancel_event=cancel_event,
                            pause_controller=pause_controller,
                        )
                    except (OSError, ValueError) as error:
                        failed.extend((item.image.path, str(error)) for item in grouped[root])
                        continue
                    completed.extend(result.completed)
                    skipped.extend(result.skipped)
                    failed.extend(result.failed)
                    if result.cancelled:
                        cancelled = True
                        break
                return SegregationResult(
                    mode=mode,  # type: ignore[arg-type]
                    completed=tuple(completed),
                    skipped=tuple(skipped),
                    failed=tuple(failed),
                    cancelled=cancelled,
                )

            self._run_with_progress(
                organize_all,
                self._segregation_finished,
                title="Organizing photos",
                description=(
                    f"PhotoSift is {'copying' if mode == 'copy' else 'moving'} "
                    "reviewed files. Cancellation takes "
                    "effect safely between files."
                ),
            )

        submit = ttk.Button(buttons, text="Copy files", command=begin)
        submit.pack(side="right", padx=8)
        photo_count = len(recommendations)
        copy_label = f"Copy {photo_count:,} {'photo' if photo_count == 1 else 'photos'}"

        def update_plan(*_args: object) -> None:
            external = layout_var.get() == "external"
            moving = mode_var.get() == "move"
            destination = destination_var.get().strip()
            if external:
                location = destination or "Choose a separate destination folder."
            elif layout_var.get() == "root":
                location = f"safe, review and delete folders in {organize_roots[0]}"
            else:
                location = f"Inside every subfolder of {organize_roots[0]}"
            if external and not multiple_sources:
                use_source.pack(fill="x", pady=(4, 0))
            else:
                use_source.pack_forget()
            destination_summary.configure(text=f"Destination: {location}")
            impact_summary.configure(text=(
                "Original files will leave their current locations. Nothing goes to the Recycle Bin."
                if moving else "Originals stay in place, including files copied into the delete folder."
            ))
            submit.configure(
                text="Review move..." if moving else copy_label,
                state="disabled" if external and not destination else "normal",
            )

        for variable in (mode_var, layout_var, destination_var):
            variable.trace_add("write", update_plan)
        update_plan()

    @staticmethod
    def _output_folders(result: SegregationResult) -> list[Path]:
        """The safe/review/delete folders that received files."""
        folders = set()
        for _source, destination in result.completed:
            for parent in destination.parents:
                if is_generated_bucket(parent):
                    folders.add(parent)
                    break
        return sorted(folders)

    def _segregation_finished(self, result: SegregationResult) -> None:
        action = "Copied" if result.mode == "copy" else "Moved"
        details = "\n".join(
            f"{path.name}: {reason}" for path, reason in result.failed[:5]
        )
        message = (
            f"{action} {len(result.completed)} file(s).\n"
            f"Skipped {len(result.skipped)} file(s).\n"
            f"Failed {len(result.failed)} file(s)."
        )
        if result.cancelled:
            message = "Organization was cancelled safely.\n\n" + message
        if details:
            message += f"\n\nFirst failures:\n{details}"
        folders = self._output_folders(result)
        if folders:
            listed = "\n".join(str(folder) for folder in folders[:6])
            if len(folders) > 6:
                listed += f"\n...and {len(folders) - 6} more"
            message += f"\n\nFiles are in:\n{listed}"
        if result.skipped:
            message += f"\n\nSkipped because: {result.skipped[0][1]}."
        title = (
            "Organization partially completed" if result.failed or result.cancelled
            else "Organization completed"
        )
        if folders:
            if messagebox.askyesno(title, f"{message}\n\nOpen the folder now?", parent=self.root):
                common = os.path.commonpath([str(folder.parent) for folder in folders])
                self._open_selected_folder(tk.StringVar(value=common), "output folder")
        else:
            messagebox.showinfo(title, message, parent=self.root)
        if result.mode == "move":
            self._completed_cleanup_folders.clear()
            self._refresh_cleanup_queue()
            self._recommendations.clear()
            self._decisions.clear()
            self.deletion_source.configure(values=())
            self.deletion_source.set("")
            self._set_result_counts(0, 0, 0)
            self._update_result_actions()
            self._render_cleanup()
            self.cleanup_status_var.set(
                "Files moved into safe/review/delete. Analyse again to refresh results."
            )

    @staticmethod
    def _bind_preview_resize(container: ttk.Frame, render: Callable[[], None]) -> None:
        pending = None

        def repaint() -> None:
            nonlocal pending
            pending = None
            if container.winfo_viewable():
                render()

        def schedule(_event: tk.Event) -> None:
            nonlocal pending
            if pending is not None:
                container.after_cancel(pending)
            pending = container.after(110, repaint)

        container.bind("<Configure>", schedule)

    @staticmethod
    def _preview_bounds(container: ttk.Frame, *, halves: bool = False) -> tuple[int, int]:
        height = container.winfo_height() // (2 if halves else 1)
        return max(1, container.winfo_width() - 12), max(1, height - 26)

    def _thumbnail(
        self,
        path: Path,
        size: tuple[int, int],
        face_boxes: tuple[tuple[float, float, float, float, float], ...] = (),
        *,
        enlarge: bool = False,
    ) -> ImageTk.PhotoImage:
        return ImageTk.PhotoImage(self._preview_image(path, size, face_boxes, enlarge=enlarge))

    @staticmethod
    def _preview_image(
        path: Path,
        size: tuple[int, int],
        face_boxes: tuple[tuple[float, float, float, float, float], ...] = (),
        *,
        enlarge: bool = False,
    ) -> Image.Image:
        with Image.open(path) as source:
            if not face_boxes:
                # Decode large JPEGs at reduced size; draft keeps at least this size.
                source.draft("RGB", (max(size), max(size)))
            image = ImageOps.exif_transpose(source).convert("RGB")
            if face_boxes:
                draw = ImageDraw.Draw(image)
                line_width = max(2, round(min(image.size) / 300))
                for index, (x, y, width, height, confidence) in enumerate(face_boxes, 1):
                    draw.rectangle(
                        (x, y, x + width, y + height),
                        outline="#00ff66",
                        width=line_width,
                    )
                    draw.text(
                        (x + line_width, max(0, y - 14)),
                        f"{index}: {confidence:.2f}",
                        fill="#00ff66",
                        stroke_width=2,
                        stroke_fill="black",
                    )
            if enlarge:
                image = ImageOps.contain(image, size, Image.Resampling.LANCZOS)
            else:
                image.thumbnail(size, Image.Resampling.LANCZOS)
            return image

    def _on_cleanup_select(self, _event: object | None = None) -> None:
        self._update_gallery_selection()
        self._highlight_duplicate_links()
        self._show_cleanup_preview()
        self._update_decision_summary()
        self._update_more_options()

    def _recommendation_tags(self, item: ImageRecommendation) -> tuple[str, ...]:
        path = item.image.path
        bucket = bucket_for(item, self._decisions.get(path))
        if item.duplicate_of is not None and bucket == "delete":
            return (DUPLICATE_EXTRA_TAG,)
        if path in self._duplicate_keepers and bucket != "delete":
            return (DUPLICATE_LINK_TAG,)
        return (item.category,)

    def _highlight_duplicate_links(self) -> None:
        tree = self.cleanup_tree
        for iid in self._duplicate_highlighted:
            item = self._recommendations.get(iid)
            if item is not None and tree.exists(iid):
                tree.item(iid, tags=self._recommendation_tags(item))
                tree.set(iid, "file", item.image.path.name)
        self._duplicate_highlighted.clear()

        groups = {
            item.duplicate_of or item.image.path
            for item in self._selected_recommendations()
            if item.duplicate_of is not None or item.image.path in self._duplicate_keepers
        }
        if not groups:
            return
        for iid, item in self._recommendations.items():
            if (item.duplicate_of or item.image.path) in groups and tree.exists(iid):
                tree.item(iid, tags=(DUPLICATE_GROUP_TAG, *self._recommendation_tags(item)))
                tree.set(iid, "file", f"> {item.image.path.name}")
                self._duplicate_highlighted.append(iid)

    @staticmethod
    def _matched_ids(item: ImageRecommendation) -> tuple[int, ...]:
        keys = item.matched_people
        if not keys and item.best_match is not None and item.best_match.is_confident:
            keys = (item.best_match.cluster_id,)
        found = (re.search(r"person-(\d+)\]?$", key) for key in keys)
        return tuple(int(match.group(1)) for match in found if match)

    def _update_matched_button(self, item: ImageRecommendation | None) -> None:
        ids = () if item is None else self._matched_ids(item)
        if not ids:
            self._matched_button.pack_forget()
            return
        names = ", ".join(f"person-{person_id:03d}" for person_id in ids)
        self._matched_button.configure(text=f"Show {names}")
        self._matched_button.pack(anchor="w", pady=(4, 0))

    def _show_matched_people(self) -> None:
        selected = self._selected_recommendations()
        if selected:
            self._show_protected_people(only=self._matched_ids(selected[0]))

    def _show_cleanup_details(self) -> None:
        if self._cleanup_detail_text:
            messagebox.showinfo("Photo details", self._cleanup_detail_text, parent=self.root)

    def _cancel_preview_request(self) -> None:
        if self._preview_poll_job is not None:
            self.root.after_cancel(self._preview_poll_job)
            self._preview_poll_job = None
        if self._preview_future is not None:
            self._preview_future.cancel()
            self._preview_future = None

    def _close_preview_executor(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self._cancel_preview_request()
            self._preview_executor.shutdown(wait=False, cancel_futures=True)

    def _queue_cleanup_preview(
        self, item: ImageRecommendation, bounds: tuple[int, int],
    ) -> None:
        paths = [(item.image.path, item.face_boxes)]
        labels = [self.cleanup_primary_preview]
        captions = [f"Selected: {item.image.path.name}"]
        if item.duplicate_of is not None:
            paths.append((item.duplicate_of, ()))
            labels.append(self.cleanup_duplicate_preview)
            captions.append(f"Retained copy: {item.duplicate_of.name}")

        def load() -> list[Image.Image | str]:
            results: list[Image.Image | str] = []
            for path, boxes in paths:
                try:
                    results.append(self._preview_image(path, bounds, boxes, enlarge=True))
                except (OSError, ValueError, Image.DecompressionBombError) as error:
                    results.append(str(error))
            return results

        future = self._preview_executor.submit(load)
        self._preview_future = future
        for label in labels:
            label.configure(image="", text="Loading preview...")

        def resolve() -> None:
            self._preview_poll_job = None
            if self._preview_future is not future:
                return
            if not future.done():
                self._preview_poll_job = self.root.after(30, resolve)
                return
            self._preview_future = None
            try:
                images = future.result()
            except Exception as error:
                images = [str(error)] * len(labels)
            for label, caption, image in zip(labels, captions, images):
                if isinstance(image, str):
                    label.configure(image="", text=f"Preview unavailable:\n{image}")
                else:
                    preview = ImageTk.PhotoImage(image, master=self.root)
                    self._cleanup_preview_photos.append(preview)
                    label.configure(image=preview, text=caption, compound="top")

        self._preview_poll_job = self.root.after(30, resolve)

    def _show_cleanup_preview(self, _event: object | None = None) -> None:
        self._cancel_preview_request()
        selected = self._selected_recommendations()
        if not selected:
            self._cleanup_preview_photos.clear()
            self.cleanup_primary_preview.place_configure(relheight=1)
            self.cleanup_primary_preview.configure(image="", text="Select an image to preview it.")
            self.cleanup_duplicate_preview.place_forget()
            self._cleanup_detail_text = ""
            self.cleanup_details_button.configure(state="disabled")
            self.cleanup_detail_label.configure(text="")
            self.cleanup_reason_label.configure(text="")
            self._update_matched_button(None)
            return
        item = selected[0]
        self._update_matched_button(item)
        has_duplicate = item.duplicate_of is not None
        self.cleanup_primary_preview.place_configure(relheight=0.5 if has_duplicate else 1)
        bounds = self._preview_bounds(self._cleanup_preview_slot, halves=has_duplicate)
        self._cleanup_preview_photos.clear()
        if has_duplicate:
            self.cleanup_duplicate_preview.place(rely=0.5, relwidth=1, relheight=0.5)
        else:
            self.cleanup_duplicate_preview.place_forget()
        self._queue_cleanup_preview(item, bounds)
        decision = self._decisions.get(item.image.path, "none")
        self._cleanup_detail_text = (
            f"Recommendation: {recommendation_values(item)[0]}\n"
            f"Visual type: {item.visual_type.replace('_', ' ').title()}\n"
            f"Your decision: {DECISION_LABELS.get(decision, 'None')}\n"
            f"Sorted folder: {bucket_for(item, self._decisions.get(item.image.path))}\n"
            f"Size: {format_bytes(item.image.size_bytes)}\n"
            f"Detected faces: {item.face_count}\n"
            f"Reasons: {'; '.join(item.reasons)}"
        )
        self.cleanup_detail_label.configure(
            text=f"{recommendation_values(item)[0]}  |  Sorted folder: "
            f"{bucket_for(item, self._decisions.get(item.image.path))}"
        )
        reason = item.reasons[0] if item.reasons else ""
        self.cleanup_reason_label.configure(text=reason)
        self.cleanup_details_button.configure(state="normal")

    def _marked_for_removal(self, folder: str) -> set[tuple[Path, str]]:
        return {
            (item.image.path, item.image.content_hash)
            for item in self._recommendations.values()
            if str(item.image.root) == folder and self._decisions.get(item.image.path) == "delete"
        }

    def _start_deletion_plan(self) -> None:
        folder = self.deletion_source.get()
        if not folder or folder not in self.deletion_source["values"]:
            messagebox.showwarning(
                "Source folder required", "Analyze photos, then choose a source folder in Organize."
            )
            return
        expected = self._marked_for_removal(folder)
        if not expected:
            messagebox.showinfo(
                "No files marked for removal", "Mark photos from the selected source folder first.",
                parent=self.root,
            )
            return
        database = self.database_var.get().strip()

        def create_plan() -> tuple[DeletionPlan, int]:
            plan = build_deletion_plan(folder, database, scope=frozenset(expected))
            found = {(item.image.path, item.image.content_hash) for item in plan.items}
            if found != expected:
                raise ValueError("Marked files changed on disk or in another session. Rescan the folder.")
            operation_id = record_dry_run(plan, database)
            return plan, operation_id

        self._run_background(create_plan, self._show_deletion_plan)

    def _show_deletion_plan(self, result: tuple[DeletionPlan, int]) -> None:
        plan, _operation_id = result
        window = tk.Toplevel(self.root)
        style_toplevel(window)
        window.title("Review files before moving to Recycle Bin")
        self._size_dialog(window, 960, 540)
        window.transient(self.root)

        summary = ttk.Frame(window, padding=10)
        summary.pack(fill="x")
        eligibility = "Ready" if plan.can_execute else "Needs attention"
        ttk.Label(
            summary,
            text=(
                f"{len(plan.items)} selected | {format_bytes(plan.total_bytes)} | "
                f"{plan.warning_count} warnings | {plan.blocker_count} blockers | "
                f"Safety audit: {eligibility}"
            ),
        ).pack(side="left")

        footer = ttk.Frame(window, padding=10)
        footer.pack(side="bottom", fill="x")
        ttk.Label(
            footer,
            text="Files are moved to the OS recycle bin after a fresh safety audit.",
            style="Warning.TLabel",
        ).pack(fill="x", pady=(0, 6))
        ttk.Button(footer, text="Close", command=window.destroy).pack(side="right")
        trash_button = ttk.Button(
            footer,
            text="Continue to confirmation...",
            command=lambda: self._refresh_plan_for_trash(plan, window),
        )
        trash_button.pack(side="right", padx=8)
        if not plan.can_execute:
            trash_button.configure(state="disabled")

        table = ttk.Frame(window)
        table.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        columns = ("category", "size", "issues", "path")
        tree = ttk.Treeview(table, columns=columns, show="tree headings")
        tree.heading("#0", text="Status")
        tree.heading("category", text="Classification")
        tree.heading("size", text="Size")
        tree.heading("issues", text="Safety findings")
        tree.heading("path", text="Path")
        tree.column("#0", width=85, stretch=False)
        tree.column("category", width=155, stretch=False)
        tree.column("size", width=80, stretch=False)
        tree.column("issues", width=360, minwidth=280)
        tree.column("path", width=400, minwidth=300)
        for tag, colours in audit_colours().items():
            tree.tag_configure(tag, **colours)
        for index, item in enumerate(plan.items):
            if item.has_blocker:
                status = "Blocker"
                tag = "blocker"
            elif item.issues:
                status = "Warning"
                tag = "warning"
            else:
                status = "Pass"
                tag = "pass"
            tree.insert(
                "",
                "end",
                iid=str(index),
                text=status,
                values=(
                    (item.recommendation_category or "unknown").replace("_", " ").title(),
                    format_bytes(item.image.size_bytes),
                    "; ".join(issue.message for issue in item.issues) or "No issues",
                    str(item.image.path),
                ),
                tags=(tag,),
            )
        vertical = ttk.Scrollbar(table, orient="vertical", command=tree.yview)
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)

    def _refresh_plan_for_trash(
        self, displayed_plan: DeletionPlan, plan_window: tk.Toplevel
    ) -> None:
        database = self.database_var.get().strip()
        expected = {
            (item.image.path, item.image.content_hash) for item in displayed_plan.items
        }
        folder = str(displayed_plan.cleanup_root)

        def scope_matches() -> bool:
            if not plan_window.winfo_exists():
                return False
            if (
                folder in self.deletion_source["values"]
                and self._marked_for_removal(folder) == expected
            ):
                return True
            messagebox.showwarning(
                "Review a new Recycle Bin plan",
                "The source folder or its marked files changed. Close this plan and review a new one.",
                parent=plan_window,
            )
            return False

        if not scope_matches():
            return

        def refresh() -> DeletionPlan:
            fresh = build_deletion_plan(displayed_plan.cleanup_root, database, scope=displayed_plan.scope)
            current = {(item.image.path, item.image.content_hash) for item in fresh.items}
            if current != expected:
                raise ValueError(
                    "The selected files changed after this plan was displayed. "
                    "Close it and preview a new plan."
                )
            if not fresh.can_execute:
                raise ValueError("The refreshed safety audit contains blockers.")
            displayed_issues = {item.image.path: item.issues for item in displayed_plan.items}
            if any(item.issues != displayed_issues[item.image.path] for item in fresh.items):
                raise ValueError("Safety findings changed. Close this window and review a new plan.")
            return fresh

        def move_fresh_plan(fresh: DeletionPlan) -> None:
            if not scope_matches():
                return
            count = len(fresh.items)
            if fresh.warning_count and not messagebox.askyesno(
                "Acknowledge safety warnings",
                f"The fresh audit found {fresh.warning_count} warning(s). "
                "Have you reviewed and accepted these warnings?",
                parent=plan_window, default="no",
            ):
                return
            value = simpledialog.askstring(
                "Confirm Recycle Bin",
                f"Move {count:,} files ({format_bytes(fresh.total_bytes)}) to the Recycle Bin?\n\n"
                f"Source: {fresh.cleanup_root}\n\nType {confirmation_phrase(count)} to confirm.",
                parent=plan_window,
            )
            if value is None:
                return
            if not confirmation_matches(value, count):
                messagebox.showwarning("Confirmation did not match", "Check the phrase and try again.", parent=plan_window)
                return
            if not scope_matches():
                return
            self._run_background(
                lambda: move_plan_to_trash(fresh, database, allow_warnings=bool(fresh.warning_count)),
                lambda result: self._trash_finished(result, plan_window),
            )

        self._run_background(refresh, move_fresh_plan)

    def _trash_finished(
        self, result: TrashResult, plan_window: tk.Toplevel
    ) -> None:
        if plan_window.winfo_exists():
            plan_window.destroy()
        if result.failed:
            details = "\n".join(f"{path.name}: {reason}" for path, reason in result.failed)
            messagebox.showwarning(
                "Recycle-bin operation partially completed",
                f"Moved {len(result.trashed)} file(s).\n"
                f"Failed {len(result.failed)} file(s):\n{details}",
            )
        else:
            messagebox.showinfo(
                "Files moved to recycle bin",
                f"Moved {len(result.trashed)} file(s). Audit #{result.operation_id} was saved.",
            )
        self._start_cleanup()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in (
            self.enroll_button,
            self.cleanup_button,
            self.add_cleanup_button,
            self.remove_cleanup_button,
            *self._scan_rule_buttons,
            self._restore_decisions_button,
            self.protect_button,
            self.merge_button,
            self.ignore_button,
            self.keep_button,
            self.delete_select_button,
            self.plan_button,
            self.segregate_button,
        ):
            button.configure(state=state)
        self._update_result_actions()
        self._update_people_actions()
        self._update_setup_navigation()

    def _update_result_actions(self) -> None:
        ready = bool(self.deletion_source.cget("values")) and not self._busy
        self.organize_results_button.configure(state="normal" if ready else "disabled")
        folder = self.deletion_source.get()
        has_marks = bool(folder and self._marked_for_removal(folder)) if ready else False
        self.plan_button.configure(state="normal" if has_marks else "disabled")
        self.notebook.tab(2, state="normal" if self.deletion_source.cget("values") else "disabled")

    @staticmethod
    def _scrollable_dialog_body(parent: tk.Misc) -> ttk.Frame:
        canvas = tk.Canvas(
            parent, highlightthickness=0,
            background=ttk.Style(parent).lookup("TFrame", "background") or "#f0f0f0",
        )
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        body = ttk.Frame(canvas, padding=8)
        item = canvas.create_window(0, 0, window=body, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(item, width=event.width))
        body.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        body.bind(
            "<<ThemeChanged>>",
            lambda _: canvas.configure(
                background=ttk.Style(parent).lookup("TFrame", "background") or "#f0f0f0"
            ),
            add="+",
        )
        return body

    @staticmethod
    def _size_dialog(dialog: tk.Toplevel, width: int, height: int) -> None:
        width = min(width, int(dialog.winfo_screenwidth() * 0.9))
        height = min(height, int(dialog.winfo_screenheight() * 0.9))
        dialog.geometry(f"{width}x{height}")

    def _open_progress_dialog(
        self, title: str, description: str, *, inline: bool = False,
    ) -> None:
        if inline:
            self._scan_progress_slot.pack(after=self._scan_controls, fill="x")
            self._fit_scan_header()
            frame = ttk.Frame(self._scan_progress_slot, padding=(0, 5))
            frame.pack(fill="x")
            dialog = frame
            for action in (self.keep_button, self.delete_select_button):
                action.configure(state="normal")
        else:
            dialog = tk.Toplevel(self.root)
            style_toplevel(dialog)
            dialog.title(title)
            self._size_dialog(dialog, 620, 360)
            dialog.transient(self.root)
            dialog.grab_set()
            dialog.protocol("WM_DELETE_WINDOW", self._request_progress_cancel)
            frame = ttk.Frame(dialog, padding=18)
            frame.pack(fill="both", expand=True)

        # Reserve the action row before packing variable-height status content.
        # This keeps Pause and Cancel visible on small screens and with large
        # display scaling.
        button_row = ttk.Frame(frame)
        button_row.pack(side="right" if inline else "bottom", fill="x", pady=(0 if inline else 16, 0))
        cancel_button = ttk.Button(
            button_row, text="Cancel safely", command=self._request_progress_cancel
        )
        cancel_button.pack(side="right")
        pause_button = ttk.Button(
            button_row, text="Pause", command=self._toggle_progress_pause
        )
        pause_button.pack(side="right", padx=(0, 8))
        if not inline:
            ttk.Label(frame, text=title, font=("TkDefaultFont", 14, "bold")).pack(
                anchor="w"
            )
            description_label = ttk.Label(
                frame, text=description, style="Status.TLabel", justify="left",
            )
            description_label.pack(fill="x", anchor="w", pady=(5, 18))
            self._wrap_to(description_label, frame)
        ttk.Label(frame, textvariable=self._progress_stage_var).pack(anchor="w")
        progress_bar = ttk.Progressbar(frame, mode="indeterminate")
        progress_bar.pack(fill="x", pady=(3, 3) if inline else (10, 10))
        progress_bar.start(12)
        self._progress_indeterminate = True
        ttk.Label(frame, textvariable=self._progress_count_var).pack(anchor="w")
        ttk.Label(frame, textvariable=self._progress_eta_var, style="Status.TLabel").pack(anchor="w")
        if not inline:
            ttk.Label(frame, textvariable=self._progress_detail_var, style="Status.TLabel").pack(anchor="w")
            ttk.Label(frame, textvariable=self._progress_backend_var, style="Status.TLabel").pack(anchor="w")

        self._progress_dialog = dialog
        self._progress_bar = progress_bar
        self._progress_cancel_button = cancel_button
        self._progress_pause_button = pause_button
        self._progress_estimator = ProgressEstimator()
        self._progress_stage_var.set("Starting...")
        self._progress_count_var.set("Preparing local processing")
        self._progress_detail_var.set("")
        self._progress_eta_var.set("Estimated time remaining: Calculating...")

    def _request_progress_cancel(self) -> None:
        if self._progress_cancel_event is None:
            return
        self._progress_cancel_event.set()
        if self._progress_pause_controller is not None:
            self._progress_pause_controller.resume()
        self._progress_stage_var.set("Cancelling safely...")
        self._progress_detail_var.set(
            "The current file will finish before PhotoSift stops."
        )
        if self._progress_cancel_button is not None:
            self._progress_cancel_button.configure(state="disabled")
        if self._progress_pause_button is not None:
            self._progress_pause_button.configure(state="disabled")

    def _toggle_progress_pause(self) -> None:
        controller = self._progress_pause_controller
        if controller is None:
            return
        if controller.paused:
            controller.resume()
            self._progress_estimator = ProgressEstimator()
            self._progress_stage_var.set("Resuming...")
            if self._progress_pause_button is not None:
                self._progress_pause_button.configure(text="Pause")
        else:
            controller.pause()
            self._progress_stage_var.set("Paused")
            self._progress_detail_var.set(
                "Current work will pause at the next safe file boundary."
            )
            if self._progress_pause_button is not None:
                self._progress_pause_button.configure(text="Resume")

    def _close_progress_dialog(self) -> None:
        if self._progress_bar is not None and self._progress_indeterminate:
            self._progress_bar.stop()
        if self._progress_dialog is not None:
            self._progress_dialog.destroy()
        self._scan_progress_slot.pack_forget()
        self._fit_scan_header()
        self._progress_dialog = None
        self._progress_bar = None
        self._progress_cancel_button = None
        self._progress_pause_button = None
        self._progress_cancel_event = None
        self._progress_pause_controller = None
        self._progress_estimator = None
        self._progress_indeterminate = False

    def _display_progress(self, update: ProgressUpdate) -> None:
        if self._progress_dialog is None or self._progress_bar is None:
            return
        if self._progress_estimator is not None:
            update = self._progress_estimator.add_eta(update)
        if (
            self._progress_pause_controller is None
            or not self._progress_pause_controller.paused
        ):
            self._progress_stage_var.set(update.stage)
        if update.total is not None and update.total > 0:
            if self._progress_indeterminate:
                self._progress_bar.stop()
                self._progress_indeterminate = False
            self._progress_bar.configure(
                mode="determinate", maximum=update.total, value=update.completed
            )
            count = f"{update.completed:,} of {update.total:,} files"
        else:
            if not self._progress_indeterminate:
                self._progress_bar.configure(mode="indeterminate")
                self._progress_bar.start(12)
                self._progress_indeterminate = True
            count = f"{update.completed:,} files" if update.completed else "Counting files..."
        if update.total_bytes:
            count += (
                f" | {format_bytes(update.processed_bytes)} of "
                f"{format_bytes(update.total_bytes)}"
            )
        if (
            update.eta_seconds is not None
            and update.eta_seconds > 0
            and update.total is not None
        ):
            if update.total_bytes and update.total_bytes > update.processed_bytes:
                byte_rate = (
                    update.total_bytes - update.processed_bytes
                ) / update.eta_seconds
                count += f" | {format_bytes(round(byte_rate))}/sec"
            else:
                rate = (update.total - update.completed) / update.eta_seconds
                count += f" | {rate:.1f} files/sec"
        if update.succeeded or update.skipped or update.failed:
            count += (
                f" | Completed {update.succeeded:,}"
                f" | Skipped {update.skipped:,} | Failed {update.failed:,}"
            )
        self._progress_count_var.set(count)
        self._progress_detail_var.set(
            f"Current item: {update.detail}" if update.detail else ""
        )
        self._progress_eta_var.set(
            f"Estimated time remaining: {format_duration(update.eta_seconds)}"
        )

    def _run_with_progress(
        self,
        operation: Callable[
            [ProgressCallback, threading.Event, PauseController], Any
        ],
        on_success: Callable[[Any], None],
        *,
        title: str,
        description: str,
        inline: bool = False,
    ) -> None:
        if self._busy:
            messagebox.showinfo(
                "Operation running", "Wait for the current operation to finish."
            )
            return
        self._set_busy(True)
        cancel_event = threading.Event()
        pause_controller = PauseController()
        self._progress_cancel_event = cancel_event
        self._progress_pause_controller = pause_controller
        self._open_progress_dialog(title, description, inline=inline)

        def report(update: ProgressUpdate) -> None:
            self._progress_queue.put(update)

        def worker() -> None:
            try:
                value = operation(report, cancel_event, pause_controller)
            except Exception as error:
                self._work_queue.put((False, error, on_success))
            else:
                self._work_queue.put((True, value, on_success))

        threading.Thread(target=worker, daemon=True).start()

    def _run_background(
        self, operation: Callable[[], Any], on_success: Callable[[Any], None]
    ) -> None:
        if self._busy:
            messagebox.showinfo("Analysis running", "Wait for the current analysis to finish.")
            return
        self._set_busy(True)

        def worker() -> None:
            try:
                value = operation()
            except Exception as error:
                self._work_queue.put((False, error, on_success))
            else:
                self._work_queue.put((True, value, on_success))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_workers(self) -> None:
        # Even a failed progress display must leave a listener for completion.
        try:
            self._drain_worker_updates()
        finally:
            self.root.after(100, self._poll_workers)

    def _drain_worker_updates(self) -> None:
        latest_progress = None
        try:
            for _ in range(256):
                latest_progress = self._progress_queue.get_nowait()
        except queue.Empty:
            pass
        if latest_progress is not None:
            self._display_progress(latest_progress)
        partial: list[ImageRecommendation] = []
        try:
            for _ in range(256):
                partial.append(self._partial_recommendation_queue.get_nowait())
        except queue.Empty:
            pass
        try:
            if partial:
                self._append_partial_recommendations(tuple(partial))
            if not self._partial_recommendation_queue.empty():
                return
            while True:
                succeeded, value, callback = self._work_queue.get_nowait()
                while not self._progress_queue.empty():
                    self._progress_queue.get_nowait()
                self._set_busy(False)
                self._close_progress_dialog()
                if not succeeded and callback == self._enrollment_finished:
                    self.cluster_status_var.set(
                        "Finding people cancelled." if isinstance(value, OperationCancelled)
                        else "Could not finish finding people."
                    )
                try:
                    if succeeded:
                        callback(value)
                    else:
                        cancelled = isinstance(value, OperationCancelled)
                        if callback == self._cleanup_queue_finished and self._recommendations:
                            self._cleanup_base_status = (
                                "Partial results - scan cancelled" if cancelled
                                else "Partial results - scan did not finish"
                            )
                            self._update_decision_summary()
                        if cancelled:
                            messagebox.showinfo("Operation cancelled", str(value))
                        else:
                            messagebox.showerror("Operation failed", str(value))
                except Exception as error:
                    messagebox.showerror("Could not display result", str(error))
        except queue.Empty:
            pass


def main() -> int:
    if sys.platform == "win32":
        # Gives packaged Windows builds their own taskbar identity and icon.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
            "PhotoSift.PhotoSift"
        )
    root = tk.Tk()
    try:
        PhotoSiftApp(root)
    except (OSError, sqlite3.Error) as error:
        root.withdraw()
        messagebox.showerror("Could not open PhotoSift data", str(error), parent=root)
        root.destroy()
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

