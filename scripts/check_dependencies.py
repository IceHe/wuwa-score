"""Offline startup check. Read distribution metadata without importing the OCR stack."""
from importlib import metadata, util
from pathlib import Path
import subprocess
import sys
import sysconfig


MODULES = {
    "pydantic": "pydantic",
    "onnxocr-ppocrv6": "onnxocr",
    "onnxruntime-directml": "onnxruntime",
    "opencv-python-headless": "cv2",
    "pillow": "PIL",
    "numpy": "numpy",
    "mss": "mss",
    "openvino": "openvino",
}


def check(requirements, *, repair=False):
    try:
        from packaging.requirements import Requirement
        from packaging.utils import canonicalize_name
    except ImportError:
        from pip._vendor.packaging.requirements import Requirement
        from pip._vendor.packaging.utils import canonicalize_name

    pending = [(line.strip(), "") for line in requirements.splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    seen = set()
    while pending:
        spec, extra = pending.pop()
        req = Requirement(spec)
        if req.marker and not req.marker.evaluate({"extra": extra}):
            continue
        name = canonicalize_name(req.name)
        dist = metadata.distribution(name)
        if not req.specifier.contains(dist.version, prereleases=True):
            raise RuntimeError(f"{spec} required, found {dist.version}")
        if ((name, "") not in seen and name in MODULES
                and getattr(util.find_spec(MODULES[name]), "origin", None) is None):
            if not repair:
                raise RuntimeError(f"Missing module: {MODULES[name]}")
            subprocess.run([sys.executable, "-I", "-m", "pip", "install", "--disable-pip-version-check",
                            "--force-reinstall", "--no-deps", f"{name}=={dist.version}"], check=True)
        for feature in {""} | req.extras:
            key = (name, feature)
            if key not in seen:
                seen.add(key)
                pending.extend((child, feature) for child in dist.requires or ())


if __name__ == "__main__":
    try:
        if (sys.prefix == sys.base_prefix or sys.version_info[:2] not in ((3, 13), (3, 14))
                or sysconfig.get_platform() != "win-amd64" or sysconfig.get_config_var("Py_GIL_DISABLED")):
            raise RuntimeError("Unsupported local Python environment")
        import tkinter
        tkinter.Tcl()
        check(Path("requirements.txt").read_text(encoding="utf-8-sig"), repair="--repair" in sys.argv)
    except Exception as error:
        print(f"Dependency check: {error}", file=sys.stderr)
        sys.exit(1)
