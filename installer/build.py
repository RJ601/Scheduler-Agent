"""Build the Windows x64 installer from local, installed dependencies."""
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from importlib.metadata import distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "installer"
PYTHON = Path(sys.base_prefix)
COMPILER = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")


def compile_app(out, setup=False):
    command = [str(COMPILER), "/nologo", "/target:winexe", "/platform:x64",
               "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
               "/reference:System.IO.Compression.dll", "/reference:System.IO.Compression.FileSystem.dll",
               "/win32icon:" + str(ROOT / "frontend/public/pause.ico"), "/out:" + str(out)]
    if setup:
        command += ["/define:SETUP"]
    subprocess.run([*command, str(HERE / "Pause.cs")], check=True)


def add_python(archive):
    skip = {"site-packages", "__pycache__", "test", "tests", "ensurepip", "idlelib"}
    for directory in ("DLLs", "Lib"):
        for file in (PYTHON / directory).rglob("*"):
            relative = file.relative_to(PYTHON)
            if file.is_file() and not skip.intersection(relative.parts):
                archive.write(file, "runtime/python/" + relative.as_posix())
    for file in PYTHON.iterdir():
        if file.suffix == ".dll" or file.name in ("python.exe", "LICENSE.txt"):
            archive.write(file, "runtime/python/" + file.name)
    dependencies = [Requirement(line.split("#", 1)[0].strip())
                    for line in (ROOT / "backend/requirements.txt").read_text().splitlines()
                    if line.split("#", 1)[0].strip()]
    seen = set()
    while dependencies:
        requirement = dependencies.pop()
        key = canonicalize_name(requirement.name)
        if key in seen or (requirement.marker and not requirement.marker.evaluate({"extra": ""})):
            continue
        seen.add(key)
        package = distribution(requirement.name)
        dependencies.extend(map(Requirement, package.requires or ()))
        for relative in package.files or ():
            file = package.locate_file(relative)
            if file.is_file() and not {"..", "__pycache__"}.intersection(relative.parts):
                archive.write(file, "runtime/python/Lib/site-packages/" + relative.as_posix())


def add_samples(archive):
    labels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    slots = [{"day": day, "start": "16:00", "end": "17:00", "activity": "Study block", "kind": "work"}
             for day in labels]
    dates = ["2026-11-" + str(day).zfill(2) for day in range(9, 16)]
    days = {day: [{"slot_id": day + "@16:00", "start": "16:00", "end": "17:00",
                   "activity": "Study block", "kind": "work", "task": "Review lecture notes",
                   "details": "Write three practice questions.", "generic": False,
                   "project_id": None, "module_id": None}] for day in dates}
    todo = {"id": "T1", "details": "Write three practice questions.", "priority": "medium",
            "time_slot": "16:00-17:00", "completed": False}
    samples = {"schedule/current.json": {"slots": slots, "source": "sample"},
               "weekly_plans/2026-11-09.json": {"week_start": dates[0], "days": days},
               "todos/2026-11-11.json": {"items": [todo]},
               "projects/projects.json": {}}
    for file, data in samples.items():
        archive.writestr("backend/data/" + file, json.dumps(data))


def build(destination):
    with tempfile.TemporaryDirectory(prefix="pause-build-") as temporary:
        folder = Path(temporary)
        launcher = folder / "Pause.exe"
        stub = folder / "Setup.exe"
        payload = folder / "payload.zip"
        compile_app(launcher)
        compile_app(stub, setup=True)
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
            archive.write(launcher, "Pause.exe")
            node = Path(shutil.which("node.exe"))
            archive.write(node, "runtime/node.exe")
            for file in ("LICENSE", "header_logo-removebg.png"):
                archive.write(ROOT / file, file)
            backend = ROOT / "backend"
            for file in [*backend.glob("*.py"), *backend.glob("*.js"), backend / "package.json"]:
                archive.write(file, file.relative_to(ROOT).as_posix())
            folders = ["frontend/dist", *["backend/" + name for name in ("agents", "core", "integrations", "prompts", "node_modules")]]
            for directory in folders:
                for file in (ROOT / directory).rglob("*"):
                    relative = file.relative_to(ROOT)
                    if not file.is_file() or {"__pycache__", ".bin", "obj", ".deps"}.intersection(relative.parts):
                        continue
                    if "node_modules" in relative.parts and file.suffix in (".obj", ".pdb", ".lib", ".exp", ".tlog"):
                        continue
                    archive.write(file, relative.as_posix())
            add_python(archive)
            add_samples(archive)
        with destination.open("wb") as output, stub.open("rb") as first, payload.open("rb") as second:
            shutil.copyfileobj(first, output)
            shutil.copyfileobj(second, output)
            output.write(struct.pack("<Q", payload.stat().st_size))
    print(destination, destination.stat().st_size)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
