"""Build a self-extracting x64 desktop app from the tracked runtime and the project venv."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "output" / "win-build"
RUNTIME = Path(sys.base_prefix)
EXTRA = ROOT / "output" / "win-deps"
DEST = Path(sys.argv[1]).resolve()
COMPILER = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def add_tree(archive, directory, target, skip=()):
    for file in sorted(directory.rglob("*")):
        local = file.relative_to(directory)
        if (not file.is_file() or "__pycache__" in local.parts or local.parts[0] in skip
                or file.suffix.lower() in {".pyc", ".pyo", ".log", ".env", ".db", ".pth"}
                or file.name in {"direct_url.json", "uv_cache.json"}):
            continue
        archive.write(file, target / local)


def build():
    if sys.version_info[:2] != (3,12) or not (EXTRA / "onnxruntime").is_dir():
        raise RuntimeError("Use the project Python 3.12 venv and prepare output/win-deps first")
    WORK.mkdir(parents=True, exist_ok=True)
    DEST.parent.mkdir(parents=True, exist_ok=True)
    payload = WORK / "runtime.zip"
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as archive:
        for name in ("python.exe","python3.dll","python312.dll","vcruntime140.dll","vcruntime140_1.dll","LICENSE.txt"):
            archive.write(RUNTIME / name, "runtime/" + name)
        add_tree(archive, RUNTIME/"DLLs", Path("runtime/DLLs"))
        add_tree(archive, RUNTIME/"Lib", Path("runtime/Lib"), ("site-packages","ensurepip","test","idlelib","tkinter"))
        packages = Path("runtime/Lib/site-packages")
        add_tree(archive, Path(sys.prefix)/"Lib/site-packages", packages, ("pip","onnxruntime"))
        add_tree(archive, EXTRA, packages, ("Scripts","bin"))
        folders = ("app.py","main.py","config","audit_rules","core","parser","extractors","parsing_engine",
                   "platform_app","reference_data","Reference_documents","templates","frontend/dist")
        paths = subprocess.check_output(["git","ls-files","-z","--",*folders],cwd=ROOT).decode().split("\0")
        for name in filter(None, paths):
            if name.endswith((".env",".db",".log")) or "ground_truth.v1.json" in name:
                continue
            archive.write(ROOT/name, name)
        archive.write(ROOT/"windows/desktop.py","desktop.py")
    with payload.open("rb") as stream:
        version = hashlib.file_digest(stream, "sha256").hexdigest()[:12]
    source = (ROOT/"windows/Launcher.cs").read_text(encoding="utf-8")
    (WORK/"Launcher.cs").write_text(source.replace("__BUILD__",version), encoding="utf-8-sig")
    subprocess.run([COMPILER, "/nologo", "/platform:x64", "/target:exe", "/optimize+",
                    "/r:System.Windows.Forms.dll", "/r:System.IO.Compression.dll", "/r:System.IO.Compression.FileSystem.dll",
                    "/resource:runtime.zip,runtime.zip", "/out:JIHEq.exe", "Launcher.cs"],cwd=WORK,check=True)
    import shutil
    shutil.copyfile(WORK/"JIHEq.exe",DEST)
    with DEST.open("rb") as stream:
        checksum = hashlib.file_digest(stream,"sha256").hexdigest()
    DEST.with_suffix(".sha256").write_text(f"{checksum}  {DEST.name}\n",encoding="ascii")
    print(DEST, DEST.stat().st_size, checksum)


if __name__ == "__main__":
    build()
