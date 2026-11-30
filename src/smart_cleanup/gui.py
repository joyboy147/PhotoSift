from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from PIL import Image, ImageDraw, ImageOps, ImageTk

from smart_cleanup.cleanup import CleanupSummary, ImageRecommendation, analyse_cleanup_folder
from smart_cleanup.enrollment import EnrollmentSummary, enroll_reference_folder
from smart_cleanup.faces import OpenCvFaceEngine
from smart_cleanup.people_store import PeopleStore, SavedCluster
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


def format_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{amount:.1f} {unit}"
        amount /= 1024
    raise AssertionError("unreachable")


def recommendation_values(item: ImageRecommendation) -> tuple[str, ...]:
    match = ""
    if item.best_match is not None:
        match = f"{item.best_match.cluster_id} ({item.best_match.similarity:.3f})"
    return (
        item.category.replace("_", " ").title(),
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
        self.root.geometry("1120x720")
        self.root.minsize(900, 600)

        self._app_icon = self._load_brand_image(128)
        self._brand_logo = self._load_brand_image(56)
        if self._app_icon is not None:
            self.root.iconphoto(True, self._app_icon)

        self.database_var = tk.StringVar(value=str(Path("photosift.sqlite3").resolve()))
        self.reference_var = tk.StringVar()
        self.cleanup_var = tk.StringVar()
        self.person_label_var = tk.StringVar()
        self.cluster_status_var = tk.StringVar(value="Enrol a reference folder to begin.")
        self.cleanup_status_var = tk.StringVar(value="No cleanup analysis has run.")
        self.category_filter_var = tk.StringVar(value="All")
        self.face_threshold_var = tk.DoubleVar(value=0.92)
        self.min_face_size_var = tk.IntVar(value=16)
        self._work_queue: queue.Queue[tuple[bool, Any, Callable[[Any], None]]] = queue.Queue()
        self._busy = False
        self._cluster_items: dict[str, SavedCluster] = {}
        self._recommendations: dict[str, ImageRecommendation] = {}
        self._decisions: dict[Path, UserDecision] = {}
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._cleanup_preview_photos: list[ImageTk.PhotoImage] = []

        self._build_ui()
        self.root.after(100, self._poll_workers)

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

        configuration = ttk.LabelFrame(outer, text="Local project data", padding=8)
        configuration.pack(fill="x")
        ttk.Label(configuration, text="Database").grid(row=0, column=0, sticky="w")
        ttk.Entry(configuration, textvariable=self.database_var).grid(
            row=0, column=1, columnspan=3, sticky="ew", padx=8
        )
        ttk.Button(configuration, text="Browse…", command=self._choose_database).grid(
            row=0, column=4
        )
        ttk.Label(configuration, text="Face confidence").grid(
            row=1, column=0, sticky="w", pady=(8, 0)
        )
        ttk.Spinbox(
            configuration,
            from_=0.80,
            to=0.99,
            increment=0.01,
            textvariable=self.face_threshold_var,
            width=8,
        ).grid(row=1, column=1, sticky="w", padx=8, pady=(8, 0))
        ttk.Label(configuration, text="Minimum face size (pixels)").grid(
            row=1, column=2, sticky="e", padx=(12, 0), pady=(8, 0)
        )
        ttk.Spinbox(
            configuration,
            from_=10,
            to=80,
            increment=2,
            textvariable=self.min_face_size_var,
            width=8,
        ).grid(row=1, column=3, sticky="w", padx=8, pady=(8, 0))
        ttk.Label(
            configuration,
            text="Balanced defaults: lower confidence/size finds more faces but may add false detections.",
        ).grid(row=1, column=4, sticky="w", padx=(8, 0), pady=(8, 0))
        configuration.columnconfigure(1, weight=1)

        notebook = ttk.Notebook(outer)
        notebook.pack(fill="both", expand=True, pady=(12, 0))
        people_tab = ttk.Frame(notebook, padding=10)
        cleanup_tab = ttk.Frame(notebook, padding=10)
        notebook.add(people_tab, text="1. Protected people")
        notebook.add(cleanup_tab, text="2. Cleanup review")
        self._build_people_tab(people_tab)
        self._build_cleanup_tab(cleanup_tab)

        footer = ttk.Label(
            outer,
            text=(
                "Local-only: review decisions first. Segregation never overwrites files; "
                "deletion uses the recycle bin after a separate safety audit."
            ),
            foreground="#8a3d00",
        )
        footer.pack(anchor="w", pady=(8, 0))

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
        controls = ttk.Frame(tab)
        controls.pack(fill="x")
        ttk.Label(controls, text="Reference folder").grid(row=0, column=0, sticky="w")
        ttk.Entry(controls, textvariable=self.reference_var).grid(
            row=0, column=1, sticky="ew", padx=8
        )
        ttk.Button(controls, text="Browse…", command=self._choose_reference).grid(
            row=0, column=2
        )
        self.enroll_button = ttk.Button(
            controls, text="Enrol faces", command=self._start_enrollment
        )
        self.enroll_button.grid(row=0, column=3, padx=(8, 0))
        controls.columnconfigure(1, weight=1)

        ttk.Label(tab, textvariable=self.cluster_status_var).pack(
            fill="x", pady=(8, 6)
        )

        body = ttk.Panedwindow(tab, orient="horizontal")
        body.pack(fill="both", expand=True)
        table_frame = ttk.Frame(body)
        preview_frame = ttk.LabelFrame(body, text="Representative image", padding=8)
        body.add(table_frame, weight=4)
        body.add(preview_frame, weight=2)

        columns = ("faces", "decision", "label", "path")
        self.cluster_tree = ttk.Treeview(
            table_frame, columns=columns, show="tree headings", selectmode="extended"
        )
        self.cluster_tree.heading("#0", text="Cluster")
        self.cluster_tree.heading("faces", text="Faces")
        self.cluster_tree.heading("decision", text="Decision")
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

        decisions = ttk.Frame(tab)
        decisions.pack(fill="x", pady=(8, 0))
        ttk.Label(decisions, text="Optional label").pack(side="left")
        ttk.Entry(decisions, textvariable=self.person_label_var, width=28).pack(
            side="left", padx=8
        )
        self.protect_button = ttk.Button(
            decisions, text="Protect / merge selected", command=self._protect_selected
        )
        self.protect_button.pack(side="left")
        self.ignore_button = ttk.Button(
            decisions, text="Ignore selected", command=self._ignore_selected
        )
        self.ignore_button.pack(side="left", padx=8)
        ttk.Button(decisions, text="Refresh", command=self._refresh_clusters).pack(
            side="right"
        )

    def _build_cleanup_tab(self, tab: ttk.Frame) -> None:
        controls = ttk.Frame(tab)
        controls.pack(fill="x")
        ttk.Label(controls, text="Cleanup folder").grid(row=0, column=0, sticky="w")
        ttk.Entry(controls, textvariable=self.cleanup_var).grid(
            row=0, column=1, sticky="ew", padx=8
        )
        ttk.Button(controls, text="Browse…", command=self._choose_cleanup).grid(
            row=0, column=2
        )
        self.cleanup_button = ttk.Button(
            controls, text="Analyse safely", command=self._start_cleanup
        )
        self.cleanup_button.grid(row=0, column=3, padx=(8, 0))
        controls.columnconfigure(1, weight=1)

        summary_row = ttk.Frame(tab)
        summary_row.pack(fill="x", pady=(8, 6))
        ttk.Label(summary_row, textvariable=self.cleanup_status_var).pack(side="left")
        ttk.Label(summary_row, text="Category").pack(side="right")
        category_filter = ttk.Combobox(
            summary_row,
            textvariable=self.category_filter_var,
            values=("All", "Important", "Review", "Suggested For Deletion"),
            state="readonly",
            width=24,
        )
        category_filter.pack(side="right", padx=8)
        category_filter.bind("<<ComboboxSelected>>", lambda _event: self._render_cleanup())

        body = ttk.Panedwindow(tab, orient="horizontal")
        body.pack(fill="both", expand=True)
        table_frame = ttk.Frame(body)
        preview_frame = ttk.LabelFrame(body, text="Image review", padding=8)
        body.add(table_frame, weight=5)
        body.add(preview_frame, weight=2)

        columns = ("decision", "file", "faces", "match", "size", "reasons", "path")
        self.cleanup_tree = ttk.Treeview(
            table_frame, columns=columns, show="tree headings", selectmode="extended"
        )
        self.cleanup_tree.heading("#0", text="Category")
        self.cleanup_tree.heading("decision", text="Your decision")
        self.cleanup_tree.heading("file", text="File")
        self.cleanup_tree.heading("faces", text="Faces")
        self.cleanup_tree.heading("match", text="Best protected match")
        self.cleanup_tree.heading("size", text="Size")
        self.cleanup_tree.heading("reasons", text="Reasons")
        self.cleanup_tree.heading("path", text="Full path")
        self.cleanup_tree.column("#0", width=145, stretch=False)
        self.cleanup_tree.column("decision", width=105, stretch=False)
        self.cleanup_tree.column("file", width=180)
        self.cleanup_tree.column("faces", width=55, stretch=False, anchor="center")
        self.cleanup_tree.column("match", width=180)
        self.cleanup_tree.column("size", width=80, stretch=False)
        self.cleanup_tree.column("reasons", width=360)
        self.cleanup_tree.column("path", width=360)
        yscroll = ttk.Scrollbar(
            table_frame, orient="vertical", command=self.cleanup_tree.yview
        )
        xscroll = ttk.Scrollbar(
            table_frame, orient="horizontal", command=self.cleanup_tree.xview
        )
        self.cleanup_tree.configure(
            yscrollcommand=yscroll.set, xscrollcommand=xscroll.set
        )
        self.cleanup_tree.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.cleanup_tree.bind("<<TreeviewSelect>>", self._show_cleanup_preview)
        self.cleanup_tree.tag_configure("important", background="#e7f6e7")
        self.cleanup_tree.tag_configure("review", background="#fff8dd")
        self.cleanup_tree.tag_configure(
            "suggested_for_deletion", background="#fde9e7"
        )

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
            preview_frame, text="", wraplength=300, justify="left"
        )
        self.cleanup_detail_label.pack(fill="x", pady=(8, 0))

        actions = ttk.Frame(tab)
        actions.pack(fill="x", pady=(8, 0))
        ttk.Label(actions, text="Selections are saved locally; nothing is deleted.").pack(
            side="left"
        )
        self.keep_button = ttk.Button(
            actions, text="Mark Keep", command=lambda: self._set_cleanup_decision("keep")
        )
        self.keep_button.pack(side="right")
        self.review_button = ttk.Button(
            actions,
            text="Mark Review",
            command=lambda: self._set_cleanup_decision("review"),
        )
        self.review_button.pack(side="right", padx=8)
        self.delete_select_button = ttk.Button(
            actions,
            text="Select for deletion",
            command=lambda: self._set_cleanup_decision("delete"),
        )
        self.delete_select_button.pack(side="right")
        self.clear_decision_button = ttk.Button(
            actions, text="Clear decision", command=self._clear_cleanup_decision
        )
        self.clear_decision_button.pack(side="right", padx=8)
        self.plan_button = ttk.Button(
            actions, text="Preview deletion plan", command=self._start_deletion_plan
        )
        self.plan_button.pack(side="right", padx=8)
        self.segregate_button = ttk.Button(
            actions, text="Segregate into folders…", command=self._show_segregation_dialog
        )
        self.segregate_button.pack(side="right", padx=8)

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
        selected = filedialog.askdirectory(title="Select reference photo folder")
        if selected:
            self.reference_var.set(selected)

    def _choose_cleanup(self) -> None:
        selected = filedialog.askdirectory(title="Select folder to review")
        if selected:
            self.cleanup_var.set(selected)

    def _face_engine(self) -> OpenCvFaceEngine:
        threshold = float(self.face_threshold_var.get())
        min_size = int(self.min_face_size_var.get())
        if not 0.5 <= threshold <= 0.99:
            raise ValueError("face confidence must be between 0.50 and 0.99")
        if not 10 <= min_size <= 200:
            raise ValueError("minimum face size must be between 10 and 200 pixels")
        return OpenCvFaceEngine(
            DEFAULT_DETECTOR_MODEL,
            DEFAULT_RECOGNIZER_MODEL,
            detection_threshold=threshold,
            min_face_size=min_size,
        )

    def _start_enrollment(self) -> None:
        folder = self.reference_var.get().strip()
        if not folder:
            messagebox.showwarning("Reference folder required", "Select a reference folder.")
            return
        database = self.database_var.get().strip()
        self.cluster_status_var.set("Analysing reference faces…")
        self._run_background(
            lambda: enroll_reference_folder(folder, database, self._face_engine()),
            self._enrollment_finished,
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
            messagebox.showwarning("Select clusters", "Select one or more clusters.")
            return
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
            "Protected person saved",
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

    def _start_cleanup(self) -> None:
        folder = self.cleanup_var.get().strip()
        if not folder:
            messagebox.showwarning("Cleanup folder required", "Select a cleanup folder.")
            return
        database = self.database_var.get().strip()
        self.cleanup_status_var.set("Matching cleanup images against protected people…")
        self._run_background(
            lambda: analyse_cleanup_folder(
                folder,
                database,
                self._face_engine(),
                content_engine=OpenCvTextGraphicEngine(DEFAULT_TEXT_MODEL),
            ),
            self._cleanup_finished,
        )

    def _cleanup_finished(self, summary: CleanupSummary) -> None:
        self._recommendations = {
            str(item.image.path): item for item in summary.recommendations
        }
        self._decisions = DecisionStore(self.database_var.get().strip()).load(
            item.image for item in summary.recommendations
        )
        self.cleanup_status_var.set(
            f"Important {summary.count('important')} · Review {summary.count('review')} · "
            f"Suggested {summary.count('suggested_for_deletion')} "
            f"({format_bytes(summary.suggested_deletion_bytes)}) · "
            f"Cached {summary.cached_images}"
        )
        self._render_cleanup()
        self._update_decision_summary()

    def _render_cleanup(self) -> None:
        self.cleanup_tree.delete(*self.cleanup_tree.get_children())
        selected_filter = self.category_filter_var.get().lower().replace(" ", "_")
        for path, item in sorted(self._recommendations.items()):
            if selected_filter != "all" and item.category != selected_filter:
                continue
            values = recommendation_values(item)
            decision = self._decisions.get(item.image.path, "")
            self.cleanup_tree.insert(
                "",
                "end",
                iid=path,
                text=values[0],
                values=(decision.title(), *values[1:]),
                tags=(item.category,),
            )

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
            important = [item for item in selected if item.category == "important"]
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
        selected = [
            item
            for item in self._recommendations.values()
            if self._decisions.get(item.image.path) == "delete"
        ]
        total = sum(item.image.size_bytes for item in selected)
        current = self.cleanup_status_var.get().split(" · Selected", maxsplit=1)[0]
        self.cleanup_status_var.set(
            f"{current} · Selected {len(selected)} ({format_bytes(total)})"
        )

    def _show_segregation_dialog(self) -> None:
        if not self._recommendations:
            messagebox.showwarning("Analyse first", "Analyse a cleanup folder first.")
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Segregate reviewed images")
        dialog.geometry("560x330")
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame, text="Create safe, review, and delete subfolders",
            font=("TkDefaultFont", 13, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            frame,
            text=(
                "Your Keep/Review/Delete decisions override the app's recommendation. "
                "Unmarked Important images go to safe; uncertain images go to review; "
                "deletion suggestions go to delete. Existing folders are reused and "
                "existing files are never overwritten. The delete folder is only a review "
                "bucket—it does not permanently delete anything."
            ),
            wraplength=520,
            justify="left",
        ).pack(fill="x", pady=(10, 14))
        mode_var = tk.StringVar(value="copy")
        ttk.Radiobutton(
            frame,
            text="Copy files (recommended; originals remain where they are)",
            variable=mode_var,
            value="copy",
        ).pack(anchor="w")
        ttk.Radiobutton(
            frame,
            text="Move files (removes them from their current locations)",
            variable=mode_var,
            value="move",
        ).pack(anchor="w", pady=(6, 0))

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", side="bottom", pady=(18, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")

        def begin() -> None:
            mode = mode_var.get()
            if mode == "move" and not messagebox.askyesno(
                "Confirm moving files",
                "Move every analysed image into safe, review, or delete subfolders? "
                "Files will no longer remain at their current paths.",
                parent=dialog,
            ):
                return
            root = self.cleanup_var.get().strip()
            recommendations = tuple(self._recommendations.values())
            decisions = dict(self._decisions)
            dialog.destroy()
            self._run_background(
                lambda: segregate_recommendations(
                    root, recommendations, decisions, mode=mode  # type: ignore[arg-type]
                ),
                self._segregation_finished,
            )

        ttk.Button(buttons, text="Segregate", command=begin).pack(side="right", padx=8)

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
        if details:
            message += f"\n\nFirst failures:\n{details}"
        if result.failed:
            messagebox.showwarning("Segregation partially completed", message)
        else:
            messagebox.showinfo("Segregation completed", message)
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
                image="", text="This recommendation is not an exact duplicate."
            )
        decision = self._decisions.get(item.image.path, "none")
        self.cleanup_detail_label.configure(
            text=(
                f"Recommendation: {item.category.replace('_', ' ').title()}\n"
                f"Your decision: {decision.title()}\n"
                f"Size: {format_bytes(item.image.size_bytes)}\n"
                f"Detected faces: {item.face_count} (shown with green boxes)\n"
                f"Reasons: {'; '.join(item.reasons)}"
            )
        )

    def _start_deletion_plan(self) -> None:
        folder = self.cleanup_var.get().strip()
        if not folder:
            messagebox.showwarning("Cleanup folder required", "Select a cleanup folder.")
            return
        database = self.database_var.get().strip()

        def create_plan() -> tuple[DeletionPlan, int]:
            plan = build_deletion_plan(folder, database)
            operation_id = record_dry_run(plan, database)
            return plan, operation_id

        self._run_background(create_plan, self._show_deletion_plan)

    def _show_deletion_plan(self, result: tuple[DeletionPlan, int]) -> None:
        plan, operation_id = result
        window = tk.Toplevel(self.root)
        window.title(f"Deletion plan — dry run #{operation_id}")
        window.geometry("960x540")
        window.transient(self.root)

        summary = ttk.Frame(window, padding=10)
        summary.pack(fill="x")
        eligibility = "PASS" if plan.can_execute else "BLOCKED"
        ttk.Label(
            summary,
            text=(
                f"{len(plan.items)} selected · {format_bytes(plan.total_bytes)} · "
                f"{plan.warning_count} warnings · {plan.blocker_count} blockers · "
                f"Safety audit: {eligibility}"
            ),
        ).pack(side="left")

        footer = ttk.Frame(window, padding=10)
        footer.pack(side="bottom", fill="x")
        ttk.Label(
            footer,
            text="Files can only be moved to the OS recycle bin after a fresh audit and typed confirmation.",
            foreground="#8a3d00",
        ).pack(side="left")
        ttk.Button(footer, text="Close", command=window.destroy).pack(side="right")
        trash_button = ttk.Button(
            footer,
            text="Move to Recycle Bin…",
            command=lambda: self._refresh_plan_for_trash(plan, window),
        )
        trash_button.pack(side="right", padx=8)
        if not plan.can_execute:
            trash_button.configure(state="disabled")

        columns = ("category", "size", "issues", "path")
        tree = ttk.Treeview(window, columns=columns, show="tree headings")
        tree.heading("#0", text="Status")
        tree.heading("category", text="Recommendation")
        tree.heading("size", text="Size")
        tree.heading("issues", text="Safety findings")
        tree.heading("path", text="Path")
        tree.column("#0", width=85, stretch=False)
        tree.column("category", width=155, stretch=False)
        tree.column("size", width=80, stretch=False)
        tree.column("issues", width=360)
        tree.column("path", width=400)
        tree.tag_configure("pass", background="#e7f6e7")
        tree.tag_configure("warning", background="#fff8dd")
        tree.tag_configure("blocker", background="#fde9e7")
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
            return fresh

        self._run_background(
            refresh, lambda fresh: self._show_trash_confirmation(fresh, plan_window)
        )

    def _show_trash_confirmation(
        self, plan: DeletionPlan, plan_window: tk.Toplevel
    ) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Confirm recycle-bin operation")
        dialog.geometry("560x360")
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)

        phrase = confirmation_phrase(len(plan.items))
        ttk.Label(
            frame,
            text="Final safety confirmation",
            font=("TkDefaultFont", 13, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            frame,
            text=(
                f"{len(plan.items)} file(s), {format_bytes(plan.total_bytes)}, "
                f"{plan.warning_count} warning(s).\n\n"
                "Files will be moved to the operating system recycle bin, not permanently deleted. "
                "The app cannot guarantee that every filesystem supports restoration."
            ),
            wraplength=520,
            justify="left",
        ).pack(fill="x", pady=(10, 14))

        acknowledge_var = tk.BooleanVar(value=plan.warning_count == 0)
        acknowledge = ttk.Checkbutton(
            frame,
            text="I reviewed and accept every warning in this plan.",
            variable=acknowledge_var,
        )
        acknowledge.pack(anchor="w")
        if plan.warning_count == 0:
            acknowledge.configure(state="disabled")

        ttk.Label(frame, text=f"Type exactly: {phrase}").pack(anchor="w", pady=(16, 4))
        typed_var = tk.StringVar()
        entry = ttk.Entry(frame, textvariable=typed_var)
        entry.pack(fill="x")
        entry.focus_set()

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", side="bottom", pady=(18, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
        confirm = ttk.Button(buttons, text="Move to Recycle Bin", state="disabled")
        confirm.pack(side="right", padx=8)

        def update_state(*_args: object) -> None:
            enabled = confirmation_matches(typed_var.get(), len(plan.items)) and bool(
                acknowledge_var.get()
            )
            confirm.configure(state="normal" if enabled else "disabled")

        def execute() -> None:
            allow_warnings = bool(acknowledge_var.get())
            dialog.destroy()
            database = self.database_var.get().strip()
            self._run_background(
                lambda: move_plan_to_trash(
                    plan, database, allow_warnings=allow_warnings
                ),
                lambda result: self._trash_finished(result, plan_window),
            )

        typed_var.trace_add("write", update_state)
        acknowledge_var.trace_add("write", update_state)
        confirm.configure(command=execute)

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
            self.ignore_button,
            self.keep_button,
            self.review_button,
            self.delete_select_button,
            self.clear_decision_button,
            self.plan_button,
            self.segregate_button,
        ):
            button.configure(state=state)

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
        try:
            while True:
                succeeded, value, callback = self._work_queue.get_nowait()
                self._set_busy(False)
                if succeeded:
                    callback(value)
                else:
                    messagebox.showerror("Analysis failed", str(value))
        except queue.Empty:
            pass
        self.root.after(100, self._poll_workers)


def main() -> int:
    root = tk.Tk()
    PhotoSiftApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

