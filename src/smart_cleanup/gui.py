from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from PIL import Image, ImageOps, ImageTk

from smart_cleanup.cleanup import CleanupSummary, ImageRecommendation, analyse_cleanup_folder
from smart_cleanup.enrollment import EnrollmentSummary, enroll_reference_folder
from smart_cleanup.faces import OpenCvFaceEngine
from smart_cleanup.people_store import PeopleStore, SavedCluster
from smart_cleanup.paths import DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL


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


class SmartCleanupApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Smart Image Cleanup Assistant")
        self.root.geometry("1120x720")
        self.root.minsize(900, 600)

        self.database_var = tk.StringVar(value=str(Path("smart_cleanup.sqlite3").resolve()))
        self.reference_var = tk.StringVar()
        self.cleanup_var = tk.StringVar()
        self.person_label_var = tk.StringVar()
        self.cluster_status_var = tk.StringVar(value="Enrol a reference folder to begin.")
        self.cleanup_status_var = tk.StringVar(value="No cleanup analysis has run.")
        self.category_filter_var = tk.StringVar(value="All")
        self._work_queue: queue.Queue[tuple[bool, Any, Callable[[Any], None]]] = queue.Queue()
        self._busy = False
        self._cluster_items: dict[str, SavedCluster] = {}
        self._recommendations: dict[str, ImageRecommendation] = {}
        self._preview_photo: ImageTk.PhotoImage | None = None

        self._build_ui()
        self.root.after(100, self._poll_workers)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)

        configuration = ttk.LabelFrame(outer, text="Local project data", padding=8)
        configuration.pack(fill="x")
        ttk.Label(configuration, text="Database").grid(row=0, column=0, sticky="w")
        ttk.Entry(configuration, textvariable=self.database_var).grid(
            row=0, column=1, sticky="ew", padx=8
        )
        ttk.Button(configuration, text="Browse…", command=self._choose_database).grid(
            row=0, column=2
        )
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
            text="Read-only preview: this version never moves or deletes files.",
            foreground="#8a3d00",
        )
        footer.pack(anchor="w", pady=(8, 0))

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

        columns = ("file", "faces", "match", "size", "reasons", "path")
        self.cleanup_tree = ttk.Treeview(
            tab, columns=columns, show="tree headings", selectmode="browse"
        )
        self.cleanup_tree.heading("#0", text="Category")
        self.cleanup_tree.heading("file", text="File")
        self.cleanup_tree.heading("faces", text="Faces")
        self.cleanup_tree.heading("match", text="Best protected match")
        self.cleanup_tree.heading("size", text="Size")
        self.cleanup_tree.heading("reasons", text="Reasons")
        self.cleanup_tree.heading("path", text="Full path")
        self.cleanup_tree.column("#0", width=145, stretch=False)
        self.cleanup_tree.column("file", width=180)
        self.cleanup_tree.column("faces", width=55, stretch=False, anchor="center")
        self.cleanup_tree.column("match", width=180)
        self.cleanup_tree.column("size", width=80, stretch=False)
        self.cleanup_tree.column("reasons", width=360)
        self.cleanup_tree.column("path", width=360)
        yscroll = ttk.Scrollbar(tab, orient="vertical", command=self.cleanup_tree.yview)
        xscroll = ttk.Scrollbar(tab, orient="horizontal", command=self.cleanup_tree.xview)
        self.cleanup_tree.configure(
            yscrollcommand=yscroll.set, xscrollcommand=xscroll.set
        )
        self.cleanup_tree.pack(fill="both", expand=True)
        yscroll.place(in_=self.cleanup_tree, relx=1.0, rely=0, relheight=1.0, anchor="ne")
        xscroll.pack(fill="x")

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
        return OpenCvFaceEngine(DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL)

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
            lambda: analyse_cleanup_folder(folder, database, self._face_engine()),
            self._cleanup_finished,
        )

    def _cleanup_finished(self, summary: CleanupSummary) -> None:
        self._recommendations = {
            str(item.image.path): item for item in summary.recommendations
        }
        self.cleanup_status_var.set(
            f"Important {summary.count('important')} · Review {summary.count('review')} · "
            f"Suggested {summary.count('suggested_for_deletion')} "
            f"({format_bytes(summary.suggested_deletion_bytes)}) · "
            f"Cached {summary.cached_images}"
        )
        self._render_cleanup()

    def _render_cleanup(self) -> None:
        self.cleanup_tree.delete(*self.cleanup_tree.get_children())
        selected_filter = self.category_filter_var.get().lower().replace(" ", "_")
        for path, item in sorted(self._recommendations.items()):
            if selected_filter != "all" and item.category != selected_filter:
                continue
            values = recommendation_values(item)
            self.cleanup_tree.insert(
                "", "end", iid=path, text=values[0], values=values[1:]
            )

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in (
            self.enroll_button,
            self.cleanup_button,
            self.protect_button,
            self.ignore_button,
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
    SmartCleanupApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

