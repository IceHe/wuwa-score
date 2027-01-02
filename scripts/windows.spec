from pathlib import Path
from PyInstaller.utils.hooks import collect_all, copy_metadata

root = Path(SPECPATH).parent
assets = root / "wuwa_score"
datas = [(str(root / name), ".") for name in (".release-version", "LICENSE.txt", "NOTICE.md")]
datas += [(str(assets / ext), "wuwa_score") for ext in ("*.ico", "*.png", "*.npz", "templates.json")]
datas += [(str(assets / "wwuid" / pattern), "wuwa_score/wwuid") for pattern in ("*.json", "LICENSE.txt")]
datas += [(str(assets / "wwuid/utils/*.json"), "wuwa_score/wwuid/utils")]
binaries = []
hiddenimports = []
for package in ("onnxocr", "openvino", "onnxruntime"):
    data, libs, modules = collect_all(package)
    datas += data
    binaries += libs
    hiddenimports += modules
datas += copy_metadata("onnxocr-ppocrv6")
a = Analysis([str(root / "main.py")], pathex=[str(root)], datas=datas,
             binaries=binaries, hiddenimports=hiddenimports)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="wuwa-score",
          console=False, icon=str(assets / "wuwa-score.ico"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="wuwa-score", upx=False)
