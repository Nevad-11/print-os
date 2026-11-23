# PyInstaller spec — builds the single-file engine used as Tauri sidecar.
# Usage (from backend/):  pyinstaller --noconfirm printos-backend.spec
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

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

a = Analysis(["run_backend.py"], pathex=["."], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "pytest", "IPython"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="printos-backend", console=False,
          upx=False, runtime_tmpdir=None)
