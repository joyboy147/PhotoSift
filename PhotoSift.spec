from pathlib import Path
import sys


project_root = Path(SPECPATH)
model_files = [
    (str(path), "models") for path in (project_root / "models").glob("*.onnx")
]
tcl_binaries = []
if sys.platform.startswith("linux"):
    for library_name in ("libtcl9.0.so", "libtcl9tk9.0.so"):
        library = Path(sys.base_prefix) / "lib" / library_name
        if library.is_file():
            tcl_binaries.append((str(library), "."))

analysis = Analysis(
    [str(project_root / "src" / "smart_cleanup" / "gui.py")],
    pathex=[str(project_root / "src")],
    binaries=tcl_binaries,
    datas=[
        (str(project_root / "src" / "smart_cleanup" / "assets"), "smart_cleanup/assets"),
        (str(project_root / "THIRD_PARTY_NOTICES.md"), "."),
        (str(project_root / "licenses"), "licenses"),
        *model_files,
    ],
    hiddenimports=["PIL._tkinter_finder"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
python_archive = PYZ(analysis.pure)

executable = EXE(
    python_archive,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="PhotoSift",
    icon=str(project_root / "assets" / "photosift-icon.ico"),
    console=False,
    disable_windowed_traceback=False,
)
