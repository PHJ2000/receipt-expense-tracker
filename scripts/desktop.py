"""Build a local-folder distribution in a new directory with audited OCR inputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIN = sys.platform == "win32"
MODELS = {
    "kor": "6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2",
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}
ASSETS = {
    "templates": "base.html backup.html detail_table.html ledger.html ledger_history.html parts.html print.html problem.html receipt_review.html receipts.html reconciliation.html unlinked.html report.html month_compare.html",
    "static": "receipt.svg icons.svg paper.svg review.css review.js sample-ledger.csv",
    "static/fonts": "PretendardVariable.woff2 OFL.txt",
    "samples": "demo.png",
}


def notices(output, source):
    local = output / "notices"
    local.mkdir()
    runtime = Path(sys.base_prefix) / (
        "LICENSE.txt"
        if WIN
        else f"lib/python{sys.version_info.major}.{sys.version_info.minor}/LICENSE.txt"
    )
    if not runtime.exists():
        runtime = Path(sys.base_prefix) / "LICENSE"
    if not runtime.exists() and not WIN:
        runtime = Path(sys.base_prefix) / "share/doc/python" / "LICENSE"
    shutil.copyfile(runtime, local / "Python-LICENSE.txt")
    shutil.copyfile(
        source / "leptonica-1.87.0/leptonica-license.txt", local / "Leptonica.txt"
    )
    shutil.copyfile(
        source / "tesseract-5.5.4/LICENSE", local / "Tesseract-and-tessdata.txt"
    )
    runtime_docs = local / "system"
    runtime_docs.mkdir()
    if sys.platform == "linux":
        for package in [
            "libc6",
            "libbz2-1.0",
            "libssl3",
            "libffi8",
            "libgcc-s1",
            "liblzma5",
            "libsqlite3-0",
            "libstdc++6",
            "libuuid1",
            "zlib1g",
            "libtinfo6",
        ]:
            notice = Path("/usr/share/doc") / package / "copyright"
            if notice.is_file():
                shutil.copyfile(notice, runtime_docs / (package + "-copyright.txt"))
    # Supply notices of the concrete interpreter build and cross toolchain here.
    extra = source.parent / ("windows" if WIN else "linux") / "notices"
    for notice in sorted(extra.glob("*.txt")):
        if notice.is_file() and not notice.is_symlink():
            shutil.copyfile(notice, runtime_docs / notice.name)
    names = re.findall(
        r"^([a-z0-9-]+)==",
        (ROOT / "requirements-review.lock").read_text(),
        re.MULTILINE,
    )
    included = {}
    for name in sorted((set(names) - {"tesserocr"}) | {"pyinstaller"}):
        dist = metadata.distribution(name)
        paths = []
        for file in dist.files or []:
            path = Path(file)
            if path.is_absolute() or ".." in path.parts:
                continue
            if not re.search("licen[cs]e|notice|copying", str(path), re.IGNORECASE):
                continue
            target = local / name / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dist.locate_file(file), target)
            paths.append(target.relative_to(output).as_posix())
        if not paths:
            raise ValueError(f"Missing notices for {name}")
        included[name] = {"version": dist.version, "notices": paths}
    (local / "dependencies.json").write_text(
        json.dumps(included, indent=2), encoding="utf-8"
    )


def build():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="build_ocr.sh workspace")
    parser.add_argument("destination", type=Path, help="new directory")
    args = parser.parse_args()
    work = args.root.resolve()
    arch = "windows" if WIN else "linux"
    executable = work / arch / ("reader.exe" if WIN else "reader")
    destination = args.destination.resolve()
    destination.mkdir(parents=True, exist_ok=False)
    stages = destination / "stages"
    stages.mkdir()
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--onedir",
        "--console",
        "--noupx",
        "--name",
        "ReceiptNotes",
        "--exclude-module",
        "tesserocr",
        "--exclude-module",
        "readline",
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "PIL.ImageTk",
        "--collect-all",
        "pypdfium2_raw",
        "--collect-data",
        "pypdfium2",
        "--workpath",
        str(stages),
        "--specpath",
        str(stages),
        "--distpath",
        str(destination),
    ]
    for folder, files in ASSETS.items():
        for name in files.split():
            command.extend(
                ["--add-data", str(ROOT / folder / name) + os.pathsep + folder]
            )
    command.append(str(ROOT / "desk.py"))
    subprocess.run(command, check=True, cwd=ROOT)
    folder = destination / "ReceiptNotes"
    native = folder / "_internal" / "ocr"
    models = native / "tessdata"
    models.mkdir(parents=True)
    shutil.copy2(executable, native / executable.name)
    for lang, digest in MODELS.items():
        data = ROOT / ".local-review/tessdata" / (lang + ".traineddata")
        if hashlib.sha256(data.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{lang} OCR model checksum")
        shutil.copyfile(data, models / data.name)
    notices(folder, work / "sources")
    shutil.copyfile(ROOT / "docs" / "desktop.md", folder / "START.txt")
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    if any(
        "tesserocr" in f.name.lower()
        or f.name.endswith((".db", ".sqlite3", ".rsn", ".env", ".log"))
        for f in files
    ):
        raise ValueError("Unexpected file in distribution")
    with (folder / "SHA256SUMS.txt").open(
        "x", encoding="utf8", newline="\n"
    ) as listing:
        for f in files:
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            listing.write(f"{digest}  {f.relative_to(folder).as_posix()}\n")
    print(arch, len(files), folder)


if __name__ == "__main__":
    build()
