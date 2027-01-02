# -*- mode: python ; coding: utf-8 -*-
from importlib import metadata
from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata


project = Path(SPECPATH)
data = [
    (str(project / "controls"), "controls"),
    (str(project / "shuffle.ico"), "."),
]
# RapidOCR imports its model adapters by name from its package directory.
data += collect_data_files("rapidocr_onnxruntime", include_py_files=True)
data += copy_metadata("rapidocr-onnxruntime", recursive=True)

for package in ("numpy", "opencv-python", "onnxruntime", "pywin32", "pillow", "shapely", "pyclipper", "pyyaml", "cryptography"):
    distribution = metadata.distribution(package)
    for file in distribution.files or ():
        name = file.name.lower()
        if name.startswith(("license", "copying", "thirdpartynotices")):
            data.append((str(distribution.locate_file(file)), f"licenses/{package}/{file.parent}"))
for name in ("LICENSE.txt", "LICENSE_PYTHON.txt", "_tcl_data/license.terms", "_tk_data/license.terms"):
    file = Path(sys.base_prefix) / name
    if file.is_file():
        data.append((str(file), "licenses/python"))

analysis = Analysis(
    [str(project / "shuffle.py")],
    pathex=[str(project)],
    datas=data,
    hiddenimports=["win32ui", *collect_submodules("rapidocr_onnxruntime")],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="ShuffleRelay",
    console=False,
    icon=str(project / "shuffle.ico"),
    upx=False,
)
