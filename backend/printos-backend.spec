# PyInstaller spec — builds the engine started by the Tauri shell, as a folder (dist/printos-backend/).
# Usage (from backend/):  pyinstaller --noconfirm printos-backend.spec
# `pyinstaller --noconfirm printos-backend.spec -- bridge` builds the Bridge on its own instead (dist/printos-bridge/),
# for a workshop computer without the application: the same engine, started by its command line.
# A folder, not a single file: a single-file build unpacks all of its ~400 MB (FFmpeg, gmsh, numpy…) to a
# temporary folder on every start; measured on Linux: 3.2 s to ready instead of 0.85 s.
import sys as _sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

_bridge = "bridge" in _sys.argv[1:]
_name = "printos-bridge" if _bridge else "printos-backend"

hidden = (collect_submodules("uvicorn") + collect_submodules("printos") +
          ["keyring.backends.Windows", "keyring.backends.macOS", "keyring.backends.SecretService",
           "manifold3d"] + collect_submodules("serial") + collect_submodules("paho"))
datas = [("printos/assistant/skills/*.md", "printos/assistant/skills"),
         ("printos/i18n/*.json", "printos/i18n"),   # translations of the engine messages
         ("printos/slicing/orca_keys.json", "printos/slicing")]   # OrcaSlicer setting -> preset type
datas += collect_data_files("trimesh")
datas += collect_data_files("imageio_ffmpeg", subdir="binaries")   # bundled FFmpeg executable
# gmsh is a single module that loads its native library from its own directory:
# ship the library next to it at the bundle root.
import gmsh as _gmsh
binaries = [(_gmsh.libpath, ".")]

a = Analysis(["run_bridge.py" if _bridge else "run_backend.py"], pathex=["."], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "pytest", "IPython"], noarchive=False)
pyz = PYZ(a.pure)
# console=False only matters on Windows (no console window); elsewhere a plain command-line program. The Bridge asks
# its questions in a console, and leaves it when it starts with the computer.
# Windows: the app logo instead of PyInstaller's default icon (shown in the task manager)
_icon = __import__("os").path.join(SPECPATH, "..", "src-tauri", "icons", "icon.ico") if _sys.platform == "win32" else None
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=_name, console=_bridge or _sys.platform != "win32",
          upx=False, icon=_icon)
coll = COLLECT(exe, a.binaries, a.datas, name=_name, upx=False)
