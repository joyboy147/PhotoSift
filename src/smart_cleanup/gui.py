from __future__ import annotations

import queue
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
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
    DEFAULT_APP_ICON,
    DEFAULT_DETECTOR_MODEL,
    DEFAULT_RECOGNIZER_MODEL,
    DEFAULT_TEXT_MODEL,
)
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
from smart_cleanup.segregation import SegregationResult, segregate_recommendations
from smart_cleanup.theme import (
    audit_colours,
    DARK,
    THEME_LABELS,
    apply_theme as apply_app_theme,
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

    def _hide(self, _event: object | None = None) -> None:
        if self.window is not None:
            self.window.destroy()
            self.window = None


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


def move_queue_selection(
    folders: list[Path], selected_indices: tuple[int, ...], direction: int
) -> tuple[list[Path], tuple[int, ...]]:
    """Move selected queue rows by one position while preserving their order."""
    if direction not in {-1, 1}:
        raise ValueError("direction must be -1 or 1")
    moved = list(folders)
    selected = set(selected_indices)
    order = range(len(moved)) if direction < 0 else range(len(moved) - 1, -1, -1)
    for index in order:
        target = index + direction
        if index not in selected or target < 0 or target >= len(moved):
            continue
        if target in selected:
            continue
        moved[index], moved[target] = moved[target], moved[index]
        selected.remove(index)
        selected.add(target)
    return moved, tuple(sorted(selected))


DUPLICATE_LINK_TAG = "duplicate_link"


def recommendation_values(item: ImageRecommendation) -> tuple[str, ...]:
    match = ""
    if item.best_match is not None:
        match = f"{item.best_match.cluster_id} ({item.best_match.similarity:.3f})"
    category = {
        "important": "Important",
        "review": "Review",
        "suggested_for_deletion": "Deletion",
    }.get(item.category, item.category.replace("_", " ").title())
    visual_type = {
        "photo_like": "Photo-like",
        "document_like": "Document-like",
        "forwarded_graphic": "Forwarded graphic",
        "uncertain": "Uncertain",
    }[item.visual_type]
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

        self.style = apply_app_theme(self.root, DARK)
        self.dark_mode = True

        self._app_icon = self._load_brand_image(128)
        self._brand_logo = self._load_brand_image(56)
        if self._app_icon is not None:
            self.root.iconphoto(True, self._app_icon)

        self.database_var = tk.StringVar(value=str(Path("photosift.sqlite3").resolve()))
        self.reference_var = tk.StringVar()
        self.cleanup_var = tk.StringVar()
        self._cleanup_folders: list[Path] = []
        self._completed_cleanup_folders: set[Path] = set()
        self._skipped_cleanup_folders: set[Path] = set()
        self.reference_name_var = tk.StringVar(value="No folder selected")
        self.cleanup_name_var = tk.StringVar(value="No folder selected")
        self.auto_organize_var = tk.BooleanVar(value=False)
        self.auto_destination_var = tk.StringVar()
        self.person_label_var = tk.StringVar()
        self.cluster_status_var = tk.StringVar(value="Enrol a reference folder to begin.")
        self.cleanup_status_var = tk.StringVar(value="No cleanup analysis has run.")
        self._cleanup_base_status = "No cleanup analysis has run."
        self.category_filter_var = tk.StringVar(value="All")
        self.visual_filter_var = tk.StringVar(value="All")
        self.keep_photo_like_var = tk.BooleanVar(value=False)
        self.unmarked_only_var = tk.BooleanVar(value=False)
        self.deletion_for_forwards_var = tk.BooleanVar(value=True)
        self.deletion_for_duplicates_var = tk.BooleanVar(value=True)
        self.face_threshold_var = tk.DoubleVar(value=DEFAULT_FACE_CONFIDENCE)
        self.min_face_size_var = tk.IntVar(value=16)
        self.theme_var = tk.StringVar(value=label_for(DARK))
        self.execution_mode_var = tk.StringVar(value="Automatic")
        self._work_queue: queue.Queue[tuple[bool, Any, Callable[[Any], None]]] = queue.Queue()
        self._progress_queue: queue.Queue[ProgressUpdate] = queue.Queue()
        self._partial_recommendation_queue: queue.Queue[ImageRecommendation] = (
            queue.Queue()
        )
        self._busy = False
        self._progress_dialog: tk.Toplevel | None = None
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
        self._progress_hidden_for_review = False
        self._cluster_items: dict[str, SavedCluster] = {}
        self._recommendations: dict[str, ImageRecommendation] = {}
        self._duplicate_highlighted: list[str] = []
        self._decisions: dict[Path, UserDecision] = {}
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._cleanup_preview_photos: list[ImageTk.PhotoImage] = []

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
        self.notebook.select(index)
        return "break"

    def _shortcut_choose_folder(self, event: tk.Event[tk.Misc]) -> str | None:
        if self._shortcut_blocked(event):
            return None
        if self.notebook.index("current") == 0:
            self._choose_reference()
        else:
            self._choose_cleanup()
        return "break"

    def _shortcut_primary_action(self, event: tk.Event[tk.Misc]) -> str | None:
        if self._shortcut_blocked(event):
            return None
        step = self.notebook.index("current")
        if step == 0:
            self._start_enrollment()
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
            tree.focus_set()
        return "break"

    def _shortcut_decision(
        self, event: tk.Event[tk.Misc], decision: UserDecision
    ) -> str | None:
        if self._shortcut_blocked(event):
            return None
        if self.notebook.index("current") == 1:
            self._set_cleanup_decision(decision)
        return "break"

    def _shortcut_escape(self, event: tk.Event[tk.Misc]) -> str | None:
        window = event.widget.winfo_toplevel()
        if window is self._progress_dialog:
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
        ttk.Label(
            brand, text="All analysis stays on this computer", style="Status.TLabel"
        ).pack(side="right", padx=(0, 14))

        self.notebook = ttk.Notebook(outer)
        notebook = self.notebook
        people_tab = ttk.Frame(notebook, padding=10)
        cleanup_tab = ttk.Frame(notebook, padding=10)
        organize_tab = ttk.Frame(notebook, padding=10)
        notebook.add(people_tab, text="1. People")
        notebook.add(cleanup_tab, text="2. Review")
        notebook.add(organize_tab, text="3. Organize")
        self._build_people_tab(people_tab)
        self._build_cleanup_tab(cleanup_tab)
        self._build_organize_tab(organize_tab)

        footer = ttk.Label(
            outer,
            text=(
                "Local-only. Nothing is moved or deleted until you choose an action in Organize."
            ),
            style="Status.TLabel",
        )
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        notebook.pack(fill="both", expand=True, pady=(12, 0))

    def _toggle_theme(self) -> None:
        self.dark_mode = not self.dark_mode
        self._apply_theme()

    def _change_theme(self, _event: object | None = None) -> None:
        theme = theme_for_label(self.theme_var.get())
        self.style = apply_app_theme(self.root, theme)
        default_font = tkfont.nametofont("TkDefaultFont")
        self.style.configure(
            "Treeview", rowheight=max(26, default_font.metrics("linespace") + 10)
        )
        if hasattr(self, "cleanup_tree"):
            for tag, colours in category_colours(theme).items():
                self.cleanup_tree.tag_configure(tag, **colours)
            self.cleanup_tree.tag_configure(
                DUPLICATE_LINK_TAG, **duplicate_colours(theme)
            )
        if hasattr(self, "cleanup_queue_list"):
            self.cleanup_queue_list.configure(**listbox_colours(theme))

    @staticmethod
    def _wrap_to(label: ttk.Label, container: tk.Misc, margin: int = 36) -> None:
        container.bind(
            "<Configure>",
            lambda event: label.configure(wraplength=max(180, event.width - margin)),
            add="+",
        )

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
                "Select a Reference folder containing examples of people whose photos "
                "PhotoSift should protect. You will confirm the detected groups below."
            ),
            style="Status.TLabel",
        ).pack(fill="x", anchor="w", pady=(2, 10))
        controls = ttk.Frame(tab)
        controls.pack(fill="x")
        ttk.Label(controls, text="Reference folder").grid(row=0, column=0, sticky="w")
        ttk.Label(
            controls,
            textvariable=self.reference_name_var,
            font=("TkDefaultFont", 10, "bold"),
        ).grid(row=0, column=1, sticky="w", padx=8)
        self.enroll_button = ttk.Button(
            controls, text="Find people", command=self._start_enrollment
        )
        self.enroll_button.grid(row=0, column=3, padx=(8, 0))
        ttk.Label(controls, text="Location").grid(
            row=1, column=0, sticky="w", pady=(7, 0)
        )
        ttk.Entry(
            controls, textvariable=self.reference_var, state="readonly"
        ).grid(row=1, column=1, sticky="ew", padx=8, pady=(7, 0))
        ttk.Button(
            controls, text="Choose folder...", command=self._choose_reference
        ).grid(row=1, column=2, pady=(7, 0))
        self.reference_open_button = ttk.Button(
            controls,
            text="Open folder",
            command=lambda: self._open_selected_folder(
                self.reference_var, "reference folder"
            ),
            state="disabled",
        )
        self.reference_open_button.grid(
            row=1, column=3, padx=(8, 0), pady=(7, 0)
        )
        controls.columnconfigure(1, weight=1)

        ttk.Label(tab, textvariable=self.cluster_status_var).pack(
            fill="x", pady=(8, 6)
        )

        body = ttk.Panedwindow(tab, orient="horizontal")
        table_frame = ttk.Frame(body)
        preview_frame = ttk.LabelFrame(body, text="Representative image", padding=8)
        body.add(table_frame, weight=4)
        body.add(preview_frame, weight=2)
        self._init_sash(body, 0.66)

        columns = ("faces", "decision", "label", "path")
        self.cluster_tree = ttk.Treeview(
            table_frame, columns=columns, show="tree headings", selectmode="extended"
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
        self.cluster_preview.pack(fill="both", expand=True)
        self._wrap_to(self.cluster_preview, preview_frame)

        decisions = ttk.Frame(tab)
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
        self._ignore_tooltip = ToolTip(
            self.ignore_button,
            "Excludes this detected face group from protected people. It does not delete or ignore any photos during cleanup.",
        )
        body.pack(fill="both", expand=True)

    def _select_all_clusters(self) -> None:
        self.cluster_tree.selection_set(self.cluster_tree.get_children())
        self.cluster_tree.focus_set()

    def _build_cleanup_tab(self, tab: ttk.Frame) -> None:
        ttk.Label(
            tab, text="Review photo folders", font=("TkDefaultFont", 14, "bold")
        ).pack(anchor="w")
        ttk.Label(
            tab,
            text="Add folders to scan, then check the results below.",
            style="Status.TLabel",
        ).pack(fill="x", anchor="w", pady=(2, 10))
        controls = ttk.Frame(tab)
        controls.pack(fill="x")
        ttk.Label(controls, text="Folder queue").grid(row=0, column=0, sticky="w")
        ttk.Label(
            controls,
            textvariable=self.cleanup_name_var,
            font=("TkDefaultFont", 10, "bold"),
        ).grid(row=0, column=1, sticky="w", padx=8)
        self.cleanup_button = ttk.Button(
            controls, text="Analyze photos", command=self._start_cleanup
        )
        self.cleanup_button.grid(row=0, column=3, padx=(8, 0))
        location_label = ttk.Label(controls, text="Selected folder")
        location_label.grid(
            row=1, column=0, sticky="w", pady=(7, 0)
        )
        location_entry = ttk.Entry(
            controls, textvariable=self.cleanup_var, state="readonly"
        )
        location_entry.grid(row=1, column=1, sticky="ew", padx=8, pady=(7, 0))
        ttk.Button(
            controls, text="Add folder...", command=self._choose_cleanup
        ).grid(row=1, column=2, pady=(7, 0))
        self.cleanup_open_button = ttk.Button(
            controls,
            text="Open folder",
            command=lambda: self._open_selected_folder(
                self.cleanup_var, "cleanup folder"
            ),
            state="disabled",
        )
        self.cleanup_open_button.grid(
            row=1, column=3, padx=(8, 0), pady=(7, 0)
        )
        self.cleanup_queue_list = tk.Listbox(
            controls,
            height=3,
            exportselection=False,
            selectmode="extended",
        )
        self.cleanup_queue_list.grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=8, pady=(7, 0)
        )
        queue_actions = ttk.Frame(controls)
        queue_actions.grid(row=2, column=3, sticky="n", padx=(8, 0), pady=(7, 0))
        ttk.Button(
            queue_actions, text="Remove", command=self._remove_cleanup_folders
        ).pack(fill="x")
        queue_advanced = ttk.Frame(queue_actions)
        queue_advanced.pack(fill="x")
        reorder_row = ttk.Frame(queue_advanced)
        reorder_row.pack(fill="x", pady=(5, 0))
        ttk.Button(
            reorder_row, text="Up", command=lambda: self._move_cleanup_folders(-1)
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(
            reorder_row, text="Down", command=lambda: self._move_cleanup_folders(1)
        ).pack(side="left", fill="x", expand=True, padx=(5, 0))
        for label, skip in (("Skip selected", True), ("Include selected", False)):
            ttk.Button(
                queue_advanced, text=label,
                command=lambda skip=skip: self._set_cleanup_skip(skip),
            ).pack(fill="x", pady=(5, 0))
        ttk.Button(
            queue_advanced, text="Clear", command=self._clear_cleanup_folders
        ).pack(fill="x", pady=(5, 0))
        self.cleanup_queue_list.bind(
            "<<ListboxSelect>>", self._select_cleanup_queue_item
        )
        auto_row = ttk.Frame(controls)
        auto_row.grid(row=3, column=1, columnspan=3, sticky="ew", padx=8, pady=(7, 0))
        auto_label = tk.StringVar(value="Auto-copy is off")
        ttk.Button(
            auto_row, text="Set up auto-copy...", command=self._choose_auto_destination,
        ).pack(side="left")

        def update_auto_label(*_: str) -> None:
            destination = self.auto_destination_var.get()
            auto_label.set(f"Auto-copy to: {destination}" if self.auto_organize_var.get() else "Auto-copy is off")

        self.auto_organize_var.trace_add("write", update_auto_label)
        self.auto_destination_var.trace_add("write", update_auto_label)
        ttk.Button(
            auto_row, text="Turn off", command=lambda: self.auto_organize_var.set(False),
        ).pack(side="right")
        auto_status = ttk.Label(auto_row, textvariable=auto_label, justify="left")
        auto_status.pack(side="bottom", fill="x")
        self._wrap_to(auto_status, auto_row)
        controls.columnconfigure(1, weight=1)

        rules_button = ttk.Button(
            controls, text="Classification rules...", command=self._show_classification_rules
        )
        rules_button.grid(row=3, column=0, sticky="w", pady=(7, 0))
        summary_row = ttk.Frame(tab)
        summary_row.pack(fill="x", pady=(8, 6))
        advanced_visible = tk.BooleanVar(value=False)

        def toggle_advanced() -> None:
            if advanced_visible.get():
                for widget in (location_label, location_entry, self.cleanup_open_button, auto_row, rules_button):
                    widget.grid()
                queue_advanced.pack(fill="x")
            else:
                for widget in (location_label, location_entry, self.cleanup_open_button, auto_row, rules_button):
                    widget.grid_remove()
                queue_advanced.pack_forget()

        def switch_advanced() -> None:
            advanced_visible.set(not advanced_visible.get())
            advanced_button.configure(
                text="Hide advanced options" if advanced_visible.get() else "Advanced options..."
            )
            toggle_advanced()

        advanced_button = ttk.Button(
            controls, text="Advanced options...", command=switch_advanced
        )
        advanced_button.grid(row=0, column=2, sticky="e")
        toggle_advanced()
        self.show_progress_button = ttk.Button(
            summary_row,
            text="Show progress",
            command=self._show_active_progress,
            state="disabled",
        )
        self.show_progress_button.pack(side="right", padx=8)
        status_label = ttk.Label(summary_row, textvariable=self.cleanup_status_var, justify="left")
        status_label.pack(side="left", fill="x", expand=True)
        self._wrap_to(status_label, summary_row, margin=160)
        filter_row = ttk.Frame(tab)
        filter_row.pack(fill="x")
        ttk.Label(filter_row, text="Classification").pack(side="left")
        category_filter = ttk.Combobox(
            filter_row,
            textvariable=self.category_filter_var,
            values=("All", "Important", "Review", "Deletion"),
            state="readonly",
            width=12,
        )
        category_filter.pack(side="left", padx=8)
        category_filter.bind("<<ComboboxSelected>>", lambda _event: self._render_cleanup())
        ttk.Label(filter_row, text="Visual type").pack(side="left")
        visual_filter = ttk.Combobox(
            filter_row,
            textvariable=self.visual_filter_var,
            values=(
                "All",
                "Photo-like",
                "Document-like",
                "Forwarded graphic",
                "Uncertain",
            ),
            state="readonly",
            width=19,
        )
        visual_filter.pack(side="left", padx=8)
        visual_filter.bind("<<ComboboxSelected>>", lambda _event: self._render_cleanup())

        body = ttk.Panedwindow(tab, orient="horizontal")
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

        ttk.Checkbutton(
            filter_row, text="Show preview", variable=preview_visible,
            command=toggle_preview,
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
            displaycolumns=("category", "decision", "visual_type", "file", "reasons"),
            show="headings",
            selectmode="extended",
        )
        self.cleanup_tree.heading("category", text="Classification")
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
            "decision", width=cw(14), minwidth=cw(14), stretch=False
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
        self.cleanup_tree.bind("<<TreeviewSelect>>", self._on_cleanup_select)

        preview_images = ttk.Frame(preview_frame)
        preview_images.pack(fill="both", expand=True)
        self.cleanup_primary_preview = ttk.Label(
            preview_images,
            text="Select an image to preview it.",
            anchor="center",
            justify="center",
        )
        self.cleanup_primary_preview.pack(fill="both", expand=True)
        self.cleanup_duplicate_preview = ttk.Label(
            preview_images,
            text="Exact duplicate comparison appears here.",
            anchor="center",
            justify="center",
        )
        self.cleanup_duplicate_preview.pack(fill="both", expand=True, pady=(8, 0))
        self.cleanup_detail_label = ttk.Label(
            preview_frame, text="", wraplength=320, justify="left"
        )
        self.cleanup_detail_label.pack(fill="x", pady=(8, 0))
        preview_frame.bind(
            "<Configure>",
            lambda event: self.cleanup_detail_label.configure(
                wraplength=max(260, event.width - 24)
            ),
        )

        actions = ttk.LabelFrame(tab, text="Review actions", padding=8)
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Label(
            actions,
            text=(
                "These buttons save your choices. Your files stay where they are."
            ),
            style="Status.TLabel",
        ).pack(fill="x", anchor="w", pady=(0, 6))
        decision_row = ttk.Frame(actions)
        decision_row.pack(fill="x")
        self.keep_button = ttk.Button(
            decision_row, text="Keep", command=lambda: self._set_cleanup_decision("keep")
        )
        self.keep_button.pack(side="left")
        self.review_button = ttk.Button(
            decision_row,
            text="Review later",
            command=lambda: self._set_cleanup_decision("review"),
        )
        self.review_button.pack(side="left", padx=8)
        self.delete_select_button = ttk.Button(
            decision_row,
            text="Mark for deletion",
            command=lambda: self._set_cleanup_decision("delete"),
        )
        self.delete_select_button.pack(side="left")
        self.clear_decision_button = ttk.Button(
            decision_row, text="Clear decision", command=self._clear_cleanup_decision
        )
        self.clear_decision_button.pack(side="left", padx=8)
        selection_row = ttk.Frame(actions)
        selection_row.pack(fill="x", pady=(6, 0))
        ttk.Button(
            selection_row, text="Select all visible", command=self._select_visible_batch
        ).pack(side="left")
        ttk.Checkbutton(
            selection_row, text="Needs a decision", variable=self.unmarked_only_var,
            command=self._render_cleanup,
        ).pack(side="left", padx=(8, 0))
        body.pack(fill="both", expand=True)
        self._init_sash(body, 0.68)

    def _build_organize_tab(self, tab: ttk.Frame) -> None:
        ttk.Label(
            tab, text="Organize reviewed photos", font=("TkDefaultFont", 14, "bold")
        ).pack(anchor="w")
        ttk.Label(
            tab,
            text=(
                "Create safe, review, and delete folders from your Important, Review, "
                "and Delete choices. Existing files are never overwritten."
            ),
            style="Status.TLabel",
        ).pack(fill="x", anchor="w", pady=(2, 18))

        organize = ttk.LabelFrame(tab, text="Sort into folders", padding=14)
        organize.pack(fill="x")
        ttk.Label(
            organize,
            text=(
                "Copying is recommended because the original files stay where they are. "
                "You can choose Copy or Move and preview the folder layout in the next dialog."
            ),
            wraplength=820,
            justify="left",
        ).pack(anchor="w", fill="x")
        self.segregate_button = ttk.Button(
            organize,
            text="Review copy options...",
            command=self._show_segregation_dialog,
        )
        self.segregate_button.pack(anchor="w", pady=(12, 0))

        danger = ttk.LabelFrame(tab, text="Delete reviewed files", padding=14)
        danger.pack(fill="x", pady=(18, 0))
        ttk.Label(
            danger,
            text=(
                "Only photos you marked Delete are considered. PhotoSift performs a fresh "
                "safety audit and shows a plan before anything goes to the Recycle Bin."
            ),
            wraplength=820,
            justify="left",
        ).pack(anchor="w", fill="x")
        ttk.Label(danger, text="Source folder").pack(anchor="w", pady=(8, 0))
        self.deletion_source = ttk.Combobox(danger, state="readonly", values=())
        self.deletion_source.pack(fill="x", pady=(4, 0))
        self.plan_button = ttk.Button(
            danger, text="Review deletion plan...", command=self._start_deletion_plan
        )
        self.plan_button.pack(anchor="w", pady=(12, 0))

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

        performance = ttk.LabelFrame(frame, text="Performance", padding=10)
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

        data = ttk.LabelFrame(frame, text="Data and privacy", padding=10)
        data.pack(fill="x", pady=(12, 0))
        ttk.Label(data, text="Local database").grid(row=0, column=0, sticky="w")
        ttk.Entry(data, textvariable=self.database_var, state="readonly").grid(
            row=0, column=1, sticky="ew", padx=10
        )
        ttk.Button(data, text="Change...", command=self._choose_database).grid(row=0, column=2)
        ttk.Label(
            data,
            text="Stores protected faces and review decisions locally; it never contains image files.",
            style="Status.TLabel",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        data.columnconfigure(1, weight=1)

        advanced = ttk.LabelFrame(frame, text="Advanced face detection", padding=10)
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

    @staticmethod
    def _set_review_sash(body: ttk.Panedwindow, tab: ttk.Frame) -> None:
        width = tab.winfo_width()
        if width > 1:
            body.sashpos(0, round(width * 0.68))

    def _choose_database(self) -> None:
        selected = filedialog.asksaveasfilename(
            title="Select local analysis database",
            defaultextension=".sqlite3",
            filetypes=(("SQLite database", "*.sqlite3"), ("All files", "*.*")),
        )
        if selected:
            self.database_var.set(selected)
            self._refresh_clusters()

    def _choose_reference(self) -> None:
        selected = choose_folder(
            title="Choose reference photo folder",
            initialdir=self.reference_var.get().strip() or None,
            parent=self.root,
        )
        if selected:
            self.reference_var.set(selected)
            self.reference_name_var.set(folder_display_name(selected))
            self.reference_open_button.configure(state="normal")

    def _choose_cleanup(self) -> None:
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

    def _refresh_cleanup_queue(self, *, selected: Path | None = None) -> None:
        self.cleanup_queue_list.delete(0, "end")
        for folder in self._cleanup_folders:
            if folder in self._skipped_cleanup_folders:
                state = "Skip"
            elif folder in self._completed_cleanup_folders:
                state = "Done"
            else:
                state = "Ready"
            self.cleanup_queue_list.insert("end", f"[{state}] {folder}")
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
                else f"{count} folders queued"
            )
            self.cleanup_open_button.configure(state="normal")
        else:
            self.cleanup_var.set("")
            self.cleanup_name_var.set("No folder selected")
            self.cleanup_open_button.configure(state="disabled")

    def _select_cleanup_queue_item(self, _event: object | None = None) -> None:
        selection = self.cleanup_queue_list.curselection()
        if not selection:
            return
        folder = self._cleanup_folders[int(selection[0])]
        self.cleanup_var.set(str(folder))
        self.cleanup_open_button.configure(state="normal")

    def _remove_cleanup_folders(self) -> None:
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
        self._skipped_cleanup_folders.difference_update(removed)
        self._refresh_cleanup_queue()

    def _move_cleanup_folders(self, direction: int) -> None:
        selected = tuple(int(index) for index in self.cleanup_queue_list.curselection())
        if not selected:
            return
        self._cleanup_folders, moved_selection = move_queue_selection(
            self._cleanup_folders, selected, direction
        )
        selected_folder = self._cleanup_folders[moved_selection[0]]
        self._refresh_cleanup_queue(selected=selected_folder)
        self.cleanup_queue_list.selection_clear(0, "end")
        for index in moved_selection:
            self.cleanup_queue_list.selection_set(index)

    def _set_cleanup_skip(self, skip: bool) -> None:
        selected = tuple(int(index) for index in self.cleanup_queue_list.curselection())
        if not selected:
            return
        folders = {self._cleanup_folders[index] for index in selected}
        if skip:
            self._skipped_cleanup_folders.update(folders)
        else:
            self._skipped_cleanup_folders.difference_update(folders)
        self._refresh_cleanup_queue(selected=self._cleanup_folders[selected[0]])

    def _clear_cleanup_folders(self) -> None:
        self._cleanup_folders.clear()
        self._completed_cleanup_folders.clear()
        self._skipped_cleanup_folders.clear()
        self._refresh_cleanup_queue()

    def _choose_auto_destination(self) -> None:
        selected = choose_folder(
            title="Choose automatic organization destination",
            initialdir=self.auto_destination_var.get().strip() or None,
            parent=self.root,
        )
        if selected:
            self.auto_destination_var.set(selected)
            self.auto_organize_var.set(True)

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
                except (BackendUnavailableError, RuntimeError) as cpu_error:
                    messagebox.showerror("Processing mode unavailable", str(cpu_error))
                    return
            else:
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
        self.cluster_status_var.set(
            f"Run #{summary.enrollment_run_id}: {len(summary.result.images)} images, "
            f"faces found in {summary.images_with_faces}/{len(summary.result.images)} images, "
            f"{summary.face_count} faces, {len(summary.clusters)} clusters; "
            f"{summary.cached_images} cached."
        )
        self._refresh_clusters(summary.enrollment_run_id)

    def _refresh_clusters(self, run_id: int | None = None) -> None:
        try:
            clusters = PeopleStore(self.database_var.get().strip()).list_clusters(run_id)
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
                    item.decision or "review",
                    item.person_label or "",
                    str(item.representative_path),
                ),
            )
        if clusters and run_id is None:
            self.cluster_status_var.set(
                f"Loaded {len(clusters)} clusters from enrolment run #{clusters[0].run_id}."
            )

    def _selected_clusters(self) -> list[str]:
        return list(self.cluster_tree.selection())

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
        try:
            person_ids = [
                store.protect_clusters([cluster_id], label=label)
                for cluster_id in selected
            ]
        except Exception as error:
            messagebox.showerror("Could not protect people", str(error))
            return
        self.person_label_var.set("")
        self._refresh_clusters()
        messagebox.showinfo(
            "Protected people saved",
            f"Protected {len(person_ids)} separate person group(s).",
        )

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
        selected = self._selected_clusters()
        if not selected:
            return
        item = self._cluster_items.get(selected[0])
        if item is None:
            return
        try:
            with Image.open(item.representative_path) as source:
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((320, 420), Image.Resampling.LANCZOS)
                preview = image.copy()
            self._preview_photo = ImageTk.PhotoImage(preview)
            self.cluster_preview.configure(image=self._preview_photo, text="")
        except Exception as error:
            self._preview_photo = None
            self.cluster_preview.configure(image="", text=f"Preview unavailable:\n{error}")

    def _show_classification_rules(self) -> None:
        dialog = tk.Toplevel(self.root)
        style_toplevel(dialog)
        dialog.title("Classification rules")
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Rules apply on the next scan. Deletion is a classification.").pack(anchor="w")
        for label, variable in (
            ("Mark low-text photos Important", self.keep_photo_like_var),
            ("Classify text-heavy graphics as Deletion", self.deletion_for_forwards_var),
            ("Classify extra exact copies as Deletion", self.deletion_for_duplicates_var),
        ):
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=(8, 0))
            ttk.Label(row, text=label).pack(side="left", padx=(0, 12))
            choice = ttk.Combobox(row, values=("On", "Off"), state="readonly", width=5)
            choice.set("On" if variable.get() else "Off")
            choice.bind("<<ComboboxSelected>>", lambda _, c=choice, v=variable: v.set(c.get() == "On"))
            choice.pack(side="right")
        ttk.Button(frame, text="Done", command=dialog.destroy).pack(anchor="e", pady=(12, 0))

    def _start_cleanup(self) -> None:
        policy = CleanupPolicy(
            keep_photo_like=self.keep_photo_like_var.get(),
            deletion_for_forwards=self.deletion_for_forwards_var.get(),
            deletion_for_duplicates=self.deletion_for_duplicates_var.get(),
        )
        folders = tuple(
            folder
            for folder in self._cleanup_folders
            if folder not in self._skipped_cleanup_folders
        )
        if not folders and not self._cleanup_folders:
            current = self.cleanup_var.get().strip()
            if current:
                folders = (Path(current).expanduser().resolve(),)
        if not folders:
            messagebox.showwarning(
                "No folders to analyze",
                "Add a cleanup folder or include at least one skipped folder.",
            )
            return
        if self.auto_organize_var.get():
            destination = self.auto_destination_var.get().strip()
            if not destination:
                messagebox.showwarning(
                    "Destination required",
                    "Choose a destination for automatic organization first.",
                )
                return
            destination_path = Path(destination).expanduser().resolve()
            if any(
                destination_path == folder or folder in destination_path.parents
                for folder in folders
            ):
                messagebox.showwarning(
                    "Unsafe destination",
                    "The automatic destination must not be inside a queued source folder.",
                )
                return
            if not messagebox.askyesno(
                "Confirm automatic organization",
                "After all queued folders are analysed, automatically copy the "
                "classifications into safe, review, and delete folders at:\n\n"
                f"{destination}\n\nOriginal files will remain in place.",
            ):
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
                except (BackendUnavailableError, RuntimeError) as cpu_error:
                    messagebox.showerror("Processing mode unavailable", str(cpu_error))
                    return
            else:
                if self._execution_mode() != "gpu":
                    messagebox.showerror("Processing mode unavailable", str(error))
                return
        except RuntimeError as error:
            messagebox.showerror("Processing mode unavailable", str(error))
            return
        self._progress_backend_var.set(f"Active backend: {backend.capabilities.label}")
        self._recommendations.clear()
        self._decisions.clear()
        self.deletion_source.configure(values=())
        self.deletion_source.set("")
        self._render_cleanup()
        self._completed_cleanup_folders.difference_update(folders)
        self._refresh_cleanup_queue(selected=folders[0])
        self._cleanup_base_status = f"Analyzing {len(folders)} queued folder(s)..."
        self.cleanup_status_var.set(self._cleanup_base_status)

        def analyse_queue(progress, cancel_event, pause_controller):
            summaries: list[CleanupSummary] = []
            for index, folder in enumerate(folders, 1):
                if cancel_event.is_set():
                    break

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
                        progress=folder_progress,
                        cancel_event=cancel_event,
                        pause_controller=pause_controller,
                        result_callback=self._partial_recommendation_queue.put,
                        policy=policy,
                    )
                )
            return tuple(summaries)

        self._run_with_progress(
            analyse_queue,
            self._cleanup_queue_finished,
            title="Analyzing photos",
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
        sources = tuple(sorted({str(item.image.root.resolve()) for item in recommendations}))
        self.deletion_source.configure(values=sources)
        self.deletion_source.set(sources[0] if len(sources) == 1 else "")
        self._completed_cleanup_folders.update(
            summary.result.root.resolve() for summary in summaries
        )
        self._refresh_cleanup_queue()
        self._decisions = DecisionStore(self.database_var.get().strip()).load(
            item.image for item in recommendations
        )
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
        cached = sum(summary.cached_images for summary in summaries)
        backends = ", ".join(sorted({summary.backend_id for summary in summaries}))
        self._cleanup_base_status = (
            f"Important {important} | Review {review} | Deletion {deletion} "
            f"({format_bytes(deletion_bytes)}) | Cached {cached} | "
            f"Folders {len(summaries)} | Backend {backends or 'unknown'}"
        )
        self.cleanup_status_var.set(self._cleanup_base_status)
        self._render_cleanup()
        self._update_decision_summary()
        if self.auto_organize_var.get() and recommendations:
            self.root.after_idle(self._start_automatic_organization)

    def _start_automatic_organization(self) -> None:
        destination = self.auto_destination_var.get().strip()
        if not destination or not self._recommendations:
            return
        recommendations = tuple(self._recommendations.values())
        decisions = dict(self._decisions)
        roots = sorted(
            {item.image.root.resolve() for item in recommendations}, key=str
        )

        def organize(progress, cancel_event, pause_controller):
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
                group = tuple(
                    item for item in recommendations if item.image.root.resolve() == root
                )
                result = segregate_recommendations(
                    root,
                    group,
                    decisions,
                    mode="copy",
                    layout="external",
                    destination_root=destination,
                    source_prefix=label if len(roots) > 1 else None,
                    visual_subfolders=True,
                    progress=progress,
                    cancel_event=cancel_event,
                    pause_controller=pause_controller,
                )
                completed.extend(result.completed)
                skipped.extend(result.skipped)
                failed.extend(result.failed)
                if result.cancelled:
                    cancelled = True
                    break
            return SegregationResult(
                mode="copy",
                completed=tuple(completed),
                skipped=tuple(skipped),
                failed=tuple(failed),
                cancelled=cancelled,
            )

        self._run_with_progress(
            organize,
            self._segregation_finished,
            title="Organizing photos",
            description=(
                "PhotoSift is copying completed classifications to the chosen "
                "destination. Original files remain in place."
            ),
        )

    def _append_partial_recommendations(
        self, items: tuple[ImageRecommendation, ...]
    ) -> None:
        if not items:
            return
        for item in items:
            self._recommendations[str(item.image.path)] = item
        self._decisions.update(
            DecisionStore(self.database_var.get().strip()).load(
                item.image for item in items
            )
        )
        recommendations = tuple(self._recommendations.values())
        important = sum(item.category == "important" for item in recommendations)
        review = sum(item.category == "review" for item in recommendations)
        deletion = sum(
            item.category == "suggested_for_deletion" for item in recommendations
        )
        self._cleanup_base_status = (
            f"Analysis in progress | Important {important} | Review {review} | "
            f"Deletion {deletion} | Completed {len(recommendations)}"
        )
        self._render_cleanup(items)
        self._update_decision_summary()

    def _render_cleanup(self, added: tuple[ImageRecommendation, ...] | None = None) -> None:
        if added is not None:
            self._insert_cleanup_rows((str(item.image.path), item) for item in added)
            return
        selected_ids = tuple(self.cleanup_tree.selection())
        focused_id = self.cleanup_tree.focus()
        scroll_position = self.cleanup_tree.yview()[0]
        horizontal_position = self.cleanup_tree.xview()[0]
        self.cleanup_tree.delete(*self.cleanup_tree.get_children())
        self._duplicate_highlighted = []
        self._insert_cleanup_rows(sorted(self._recommendations.items()))
        visible_ids = set(self.cleanup_tree.get_children())
        restored = [item_id for item_id in selected_ids if item_id in visible_ids]
        if restored:
            self.cleanup_tree.selection_set(restored)
            self._highlight_duplicate_links()
        if focused_id in visible_ids:
            self.cleanup_tree.focus(focused_id)
        self.cleanup_tree.yview_moveto(scroll_position)
        self.cleanup_tree.xview_moveto(horizontal_position)

    def _insert_cleanup_rows(self, rows) -> None:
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
        for path, item in rows:
            if self.cleanup_tree.exists(path):
                continue
            if self.unmarked_only_var.get() and item.image.path in self._decisions:
                continue
            if selected_filter != "all" and item.category != selected_filter:
                continue
            if selected_visual != "all" and item.visual_type != selected_visual:
                continue
            values = recommendation_values(item)
            decision = self._decisions.get(item.image.path, "")
            self.cleanup_tree.insert(
                "",
                "end",
                iid=path,
                values=(values[0], decision.title(), *values[1:]),
                tags=(item.category,),
            )

    def _select_visible_batch(self) -> None:
        self.cleanup_tree.selection_set(self.cleanup_tree.get_children())

    def _selected_recommendations(self) -> list[ImageRecommendation]:
        return [
            self._recommendations[item_id]
            for item_id in self.cleanup_tree.selection()
            if item_id in self._recommendations
        ]

    def _set_cleanup_decision(self, decision: UserDecision) -> None:
        selected = self._selected_recommendations()
        if not selected:
            messagebox.showwarning("Select images", "Select one or more images first.")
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
        store = DecisionStore(self.database_var.get().strip())
        try:
            for item in selected:
                store.set(item.image, decision)
                self._decisions[item.image.path] = decision
        except Exception as error:
            messagebox.showerror("Could not save decision", str(error))
            return
        self._render_cleanup()
        self._update_decision_summary()

    def _clear_cleanup_decision(self) -> None:
        selected = self._selected_recommendations()
        if not selected:
            messagebox.showwarning("Select images", "Select one or more images first.")
            return
        store = DecisionStore(self.database_var.get().strip())
        try:
            for item in selected:
                store.clear(item.image)
                self._decisions.pop(item.image.path, None)
        except Exception as error:
            messagebox.showerror("Could not clear decision", str(error))
            return
        self._render_cleanup()
        self._update_decision_summary()

    def _update_decision_summary(self) -> None:
        marked_delete = [
            item
            for item in self._recommendations.values()
            if self._decisions.get(item.image.path) == "delete"
        ]
        total = sum(item.image.size_bytes for item in marked_delete)
        highlighted = len(self._selected_recommendations())
        self.cleanup_status_var.set(
            f"{self._cleanup_base_status} | Highlighted {highlighted} | "
            f"Marked Delete {len(marked_delete)} ({format_bytes(total)})"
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
        organize_roots = sorted(
            {item.image.root.resolve() for item in self._recommendations.values()},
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
        ttk.Label(
            frame,
            text="Where should the folders go?",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor="w")
        layout_var = tk.StringVar(value="external" if multiple_sources else "nested")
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

        if not multiple_sources:
            ttk.Label(frame, text="Default destination: inside each source folder").pack(anchor="w")
        ttk.Label(frame, text="Default action: Copy files and keep originals").pack(anchor="w")
        advanced = ttk.Frame(frame)
        show_advanced = tk.BooleanVar(value=False)

        def toggle_advanced() -> None:
            if show_advanced.get():
                advanced.pack(fill="x")
            else:
                advanced.pack_forget()

        ttk.Checkbutton(
            frame, text="Advanced options", variable=show_advanced,
            command=toggle_advanced,
        ).pack(anchor="w", pady=(8, 0))
        if not multiple_sources:
            for label, layout in (
                ("Inside each source folder", "nested"),
                ("One set of folders in the source root", "root"),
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
        ttk.Checkbutton(
            advanced,
            text=(
                "Create Photo-like, Document-like, Forwarded graphics, and "
                "Uncertain subfolders"
            ),
            variable=visual_subfolders_var,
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
            recommendations = tuple(self._recommendations.values())
            decisions = dict(self._decisions)
            visual_subfolders = visual_subfolders_var.get()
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
                    result = segregate_recommendations(
                        root,
                        grouped[root],
                        decisions,
                        mode=mode,  # type: ignore[arg-type]
                        layout=layout,  # type: ignore[arg-type]
                        destination_root=destination or None,
                        source_prefix=label if len(roots) > 1 else None,
                        visual_subfolders=visual_subfolders,
                        progress=progress,
                        cancel_event=cancel_event,
                        pause_controller=pause_controller,
                    )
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
        mode_var.trace_add(
            "write", lambda *_: submit.configure(text="Move files" if mode_var.get() == "move" else "Copy files")
        )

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
        if result.failed or result.cancelled:
            messagebox.showwarning("Organization partially completed", message)
        else:
            messagebox.showinfo("Organization completed", message)
        if result.mode == "move":
            self._recommendations.clear()
            self._decisions.clear()
            self._render_cleanup()
            self.cleanup_status_var.set(
                "Files moved into safe/review/delete. Analyse again to refresh results."
            )

    def _thumbnail(
        self,
        path: Path,
        size: tuple[int, int],
        face_boxes: tuple[tuple[float, float, float, float, float], ...] = (),
    ) -> ImageTk.PhotoImage:
        with Image.open(path) as source:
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
            image.thumbnail(size, Image.Resampling.LANCZOS)
            copy = image.copy()
        return ImageTk.PhotoImage(copy)

    def _on_cleanup_select(self, _event: object | None = None) -> None:
        self._highlight_duplicate_links()
        self._show_cleanup_preview()
        self._update_decision_summary()

    def _highlight_duplicate_links(self) -> None:
        """Tint the rows linked to the selection in the left-hand table.

        Selecting an exact duplicate highlights the copy that is being kept;
        selecting a kept copy highlights every duplicate of it.
        """
        tree = self.cleanup_tree
        for iid in self._duplicate_highlighted:
            item = self._recommendations.get(iid)
            if item is not None and tree.exists(iid):
                tree.item(iid, tags=(item.category,))
        self._duplicate_highlighted = []

        selected = self._selected_recommendations()
        selected_ids = {str(item.image.path) for item in selected}
        linked = {
            str(item.duplicate_of) for item in selected if item.duplicate_of is not None
        }
        linked.update(
            iid
            for iid, other in self._recommendations.items()
            if other.duplicate_of is not None and str(other.duplicate_of) in selected_ids
        )
        for iid in linked - selected_ids:
            if iid in self._recommendations and tree.exists(iid):
                tree.item(iid, tags=(DUPLICATE_LINK_TAG,))
                self._duplicate_highlighted.append(iid)

    def _show_cleanup_preview(self, _event: object | None = None) -> None:
        selected = self._selected_recommendations()
        if not selected:
            return
        item = selected[0]
        self._cleanup_preview_photos.clear()
        try:
            primary = self._thumbnail(
                item.image.path, (300, 250), item.face_boxes
            )
            self._cleanup_preview_photos.append(primary)
            self.cleanup_primary_preview.configure(
                image=primary, text=f"Selected: {item.image.path.name}", compound="top"
            )
        except Exception as error:
            self.cleanup_primary_preview.configure(
                image="", text=f"Preview unavailable:\n{error}"
            )

        if item.duplicate_of is not None:
            try:
                duplicate = self._thumbnail(item.duplicate_of, (300, 250))
                self._cleanup_preview_photos.append(duplicate)
                self.cleanup_duplicate_preview.configure(
                    image=duplicate,
                    text=f"Retained copy: {item.duplicate_of.name}",
                    compound="top",
                )
            except Exception as error:
                self.cleanup_duplicate_preview.configure(
                    image="", text=f"Retained-copy preview unavailable:\n{error}"
                )
        else:
            self.cleanup_duplicate_preview.configure(
                image="", text="This classification is not an exact duplicate."
            )
        decision = self._decisions.get(item.image.path, "none")
        self.cleanup_detail_label.configure(
            text=(
                f"Classification: {recommendation_values(item)[0]}\n"
                f"Visual type: {item.visual_type.replace('_', ' ').title()}\n"
                f"Your decision: {decision.title()}\n"
                f"Size: {format_bytes(item.image.size_bytes)}\n"
                f"Detected faces: {item.face_count} (shown with green boxes)\n"
                f"Reasons: {'; '.join(item.reasons)}"
            )
        )

    def _start_deletion_plan(self) -> None:
        folder = self.deletion_source.get()
        if not folder or folder not in self.deletion_source["values"]:
            messagebox.showwarning(
                "Source folder required", "Analyze photos, then choose a source folder in Organize."
            )
            return
        database = self.database_var.get().strip()

        def create_plan() -> tuple[DeletionPlan, int]:
            plan = build_deletion_plan(folder, database)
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

        columns = ("category", "size", "issues", "path")
        tree = ttk.Treeview(window, columns=columns, show="tree headings")
        tree.heading("#0", text="Status")
        tree.heading("category", text="Classification")
        tree.heading("size", text="Size")
        tree.heading("issues", text="Safety findings")
        tree.heading("path", text="Path")
        tree.column("#0", width=85, stretch=False)
        tree.column("category", width=155, stretch=False)
        tree.column("size", width=80, stretch=False)
        tree.column("issues", width=360)
        tree.column("path", width=400)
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
        scrollbar = ttk.Scrollbar(window, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=(0, 10))
        scrollbar.pack(side="left", fill="y", pady=(0, 10))

    def _refresh_plan_for_trash(
        self, displayed_plan: DeletionPlan, plan_window: tk.Toplevel
    ) -> None:
        database = self.database_var.get().strip()
        expected = {
            (item.image.path, item.image.content_hash) for item in displayed_plan.items
        }

        def refresh() -> DeletionPlan:
            fresh = build_deletion_plan(displayed_plan.cleanup_root, database)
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
            self.protect_button,
            self.merge_button,
            self.ignore_button,
            self.keep_button,
            self.review_button,
            self.delete_select_button,
            self.clear_decision_button,
            self.plan_button,
            self.segregate_button,
        ):
            button.configure(state=state)
        self.show_progress_button.configure(
            state="normal" if busy and self._progress_hidden_for_review else "disabled"
        )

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
        return body

    @staticmethod
    def _size_dialog(dialog: tk.Toplevel, width: int, height: int) -> None:
        width = min(width, int(dialog.winfo_screenwidth() * 0.9))
        height = min(height, int(dialog.winfo_screenheight() * 0.9))
        dialog.geometry(f"{width}x{height}")

    def _open_progress_dialog(self, title: str, description: str) -> None:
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
        button_row.pack(side="bottom", fill="x", pady=(16, 0))
        cancel_button = ttk.Button(
            button_row, text="Cancel safely", command=self._request_progress_cancel
        )
        cancel_button.pack(side="right")
        pause_button = ttk.Button(
            button_row, text="Pause", command=self._toggle_progress_pause
        )
        pause_button.pack(side="right", padx=(0, 8))
        review_button = ttk.Button(
            button_row,
            text="Review available results",
            command=self._review_completed_during_analysis,
            state="normal" if title == "Analyzing photos" else "disabled",
        )
        review_button.pack(side="left")

        ttk.Label(frame, text=title, font=("TkDefaultFont", 14, "bold")).pack(
            anchor="w"
        )
        description_label = ttk.Label(
            frame,
            text=description,
            style="Status.TLabel",
            justify="left",
        )
        description_label.pack(fill="x", anchor="w", pady=(5, 18))
        self._wrap_to(description_label, frame)
        ttk.Label(
            frame,
            textvariable=self._progress_stage_var,
            font=("TkDefaultFont", 11, "bold"),
        ).pack(anchor="w")
        progress_bar = ttk.Progressbar(frame, mode="indeterminate")
        progress_bar.pack(fill="x", pady=(10, 10))
        progress_bar.start(12)
        self._progress_indeterminate = True
        ttk.Label(frame, textvariable=self._progress_count_var).pack(anchor="w")
        ttk.Label(
            frame,
            textvariable=self._progress_detail_var,
            style="Status.TLabel",
        ).pack(anchor="w", pady=(5, 0))
        ttk.Label(
            frame,
            textvariable=self._progress_eta_var,
            style="Status.TLabel",
        ).pack(anchor="w", pady=(5, 0))
        ttk.Label(
            frame,
            textvariable=self._progress_backend_var,
            style="Status.TLabel",
        ).pack(anchor="w", pady=(5, 0))

        self._progress_dialog = dialog
        self._progress_bar = progress_bar
        self._progress_cancel_button = cancel_button
        self._progress_pause_button = pause_button
        self._progress_estimator = ProgressEstimator()
        self._progress_hidden_for_review = False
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

    def _review_completed_during_analysis(self) -> None:
        if not self._recommendations:
            messagebox.showinfo(
                "No completed images yet",
                "PhotoSift has not completed an image classification yet.",
                parent=self._progress_dialog,
            )
            return
        if self._progress_dialog is None:
            return
        try:
            self._progress_dialog.grab_release()
        except tk.TclError:
            pass
        self._progress_dialog.withdraw()
        self._progress_hidden_for_review = True
        for button in (
            self.keep_button,
            self.review_button,
            self.delete_select_button,
            self.clear_decision_button,
        ):
            button.configure(state="normal")
        self.show_progress_button.configure(state="normal")
        self.notebook.select(1)
        self.root.lift()

    def _show_active_progress(self) -> None:
        if self._progress_dialog is None:
            return
        self._progress_dialog.deiconify()
        self._progress_dialog.lift()
        self._progress_dialog.grab_set()
        self._progress_hidden_for_review = False
        self.show_progress_button.configure(state="disabled")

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
        self._progress_dialog = None
        self._progress_bar = None
        self._progress_cancel_button = None
        self._progress_pause_button = None
        self._progress_cancel_event = None
        self._progress_pause_controller = None
        self._progress_estimator = None
        self._progress_indeterminate = False
        self._progress_hidden_for_review = False
        self.show_progress_button.configure(state="disabled")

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
        self._open_progress_dialog(title, description)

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
                    elif isinstance(value, OperationCancelled):
                        if self._recommendations:
                            self._cleanup_base_status = (
                                self._cleanup_base_status.replace(
                                    "Analysis in progress",
                                    "Partial results - analysis cancelled",
                                )
                            )
                            self._update_decision_summary()
                        messagebox.showinfo("Operation cancelled", str(value))
                    else:
                        messagebox.showerror("Operation failed", str(value))
                except Exception as error:
                    messagebox.showerror("Could not display result", str(error))
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self._poll_workers)


def main() -> int:
    if sys.platform == "win32":
        # Gives packaged Windows builds their own taskbar identity and icon.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
            "PhotoSift.PhotoSift"
        )
    root = tk.Tk()
    PhotoSiftApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

