"""Exercise the desktop with generated files and a disposable database."""
import tempfile
import time
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from PIL import Image

from photosift import gui
from photosift.cleanup import analyse_cleanup_folder
from photosift.enrollment import enroll_reference_folder
from photosift.faces import FaceObservation
from photosift.people_store import PeopleStore


class FixtureEngine:
    model_key = "desktop-test"

    def analyse(self, path):
        return (FaceObservation((1., 1., 16., 16.), .99, (1., 0.)),)


def children(parent):
    for widget in parent.winfo_children():
        yield widget
        yield from children(widget)


def button(parent, text):
    return next(w for w in children(parent) if isinstance(w, ttk.Button) and w.cget("text") == text)


def check(directory):
    db = directory / "qa.sqlite3"
    reference = directory / "People"
    album = directory / "Test album"
    reference.mkdir()
    album.mkdir()
    Image.new("RGB", (64, 64), "red").save(reference / "face.png")
    for i in range(12):
        Image.new("RGB", (80, 64), (0, i % 6, 210)).save(album / f"{i}.png")
    engine = FixtureEngine()
    run = enroll_reference_folder(reference, db, engine)
    person = PeopleStore(db).protect_clusters(["person-001"], run_id=run.enrollment_run_id)
    summary = analyse_cleanup_folder(album, db, engine)
    root = tk.Tk()
    errors = []
    root.report_callback_exception = lambda *args: errors.append(traceback.format_exception(*args))

    def tick():
        for _ in range(4):
            root.update()
            time.sleep(.01)
        assert not errors, errors

    try:
        with patch.object(gui, "desktop_database_path", return_value=db):
            app = gui.PhotoSiftApp(root)
        tick()
        assert app._brand_logo is not None
        assert app.notebook.tab(1, "state") == "disabled"
        app._choose_people_button.invoke()
        tick()
        picker = root.grab_current()
        next(w for w in children(picker) if isinstance(w, ttk.Checkbutton)).invoke()
        button(picker, "Close").invoke()
        assert app._session_person_ids == {person}
        app._refresh_clusters(run.enrollment_run_id)
        app._cleanup_folders = [album]
        app._cleanup_queue_finished((summary,))
        app._set_busy(False)
        for theme in ("Light", "Dark", "System default"):
            app.theme_var.set(theme)
            app._change_theme()
            for size in ("760x520", "1024x640", "1366x768", "1900x980"):
                root.geometry(size + "+0+0")
                for step, controls in enumerate((
                    [app.protect_button, app.continue_to_scan, app.merge_button, app.ignore_button, app._attach_examples_button],
                    [app.keep_button, app.delete_select_button, app.cleanup_button, *app._scan_rule_buttons],
                    [app.segregate_button, app.plan_button],
                )):
                    app.notebook.select(step)
                    tick()
                    for w in controls:
                        assert (
                            w.winfo_ismapped()
                            and w.winfo_height() >= w.winfo_reqheight() - 2
                            and w.winfo_width() >= w.winfo_reqwidth() - 2
                        ), (theme, size, w.cget("text"), w.winfo_geometry())
        app.notebook.select(1)
        tick()
        for iid in app.cleanup_tree.get_children():
            app.cleanup_tree.selection_set(iid)
            root.update()
        app.keep_button.invoke()
        tick()
        assert app.cleanup_tree.set(iid, "decision") == "Keep"
        app._clear_cleanup_decision()
        for label in ("Hide preview", "Show preview", "Show photos", "Show list", "More options", "Fewer options"):
            button(root, label).invoke()
            tick()
        app.organize_results_button.invoke()
        tick()
        app.segregate_button.invoke()
        tick()
        dialog = root.grab_current()
        button(dialog, "Show advanced options").invoke()
        tick()
        button(dialog, "Cancel").invoke()
        tick()
        assert len(list(album.iterdir())) == 12
    finally:
        root.destroy()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp).resolve())
    print("Desktop checks passed")
