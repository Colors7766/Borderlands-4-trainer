"""Install only this overlay's SDK dependency and bridge; retain an exact manifest."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parent
GAME = ROOT.parent
MANIFEST = ROOT / "install_manifest.json"
SDK = ROOT / "vendor/oak2-sdk-v0.3.zip"
SDK_SHA256 = "602675446abed184169fa158be3c8bc81777a71203581e4a248eca8a3d00b5c7"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def contained_path(relative):
    rel = PurePosixPath(relative)
    if rel.is_absolute() or ".." in rel.parts or ":" in relative:
        raise ValueError("Invalid install path: " + relative)
    path = GAME.joinpath(*rel.parts).resolve()
    if not path.is_relative_to(GAME.resolve()):
        raise ValueError("Install path outside game directory")
    return path


def uninstall():
    if not MANIFEST.exists():
        print("No installation manifest found.")
        return
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    remaining = []
    directories = set()
    for entry in reversed(manifest["files"]):
        path = contained_path(entry["path"])
        if path.exists() and digest(path.read_bytes()) != entry["sha256"]:
            print("Preserved modified file:", path)
            remaining.append(entry)
            continue
        if entry.get("backup"):
            backup = (ROOT / entry["backup"]).resolve()
            if not backup.is_relative_to((ROOT / "backup").resolve()):
                raise ValueError("Invalid backup path")
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup, path)
        else:
            path.unlink(missing_ok=True)
        directories.update(p for p in path.parents if p != GAME and p.is_relative_to(GAME))
    for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        if directory == ROOT or directory.is_relative_to(ROOT):
            continue
        try:
            directory.rmdir()
        except OSError:
            pass
    manifest["files"] = list(reversed(remaining))
    if remaining:
        MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    else:
        MANIFEST.replace(ROOT / "uninstalled_manifest.json")
    print("Uninstall complete; changed files, logs and settings were retained.")


def install():
    if MANIFEST.exists():
        raise RuntimeError("An installation manifest already exists; refusing to replace installation history.")
    if not (GAME / "OakGame/Binaries/Win64/Borderlands4.exe").is_file():
        raise RuntimeError("Borderlands4.exe not found at the expected location")
    archive = SDK.read_bytes()
    if digest(archive) != SDK_SHA256:
        raise RuntimeError("SDK archive SHA-256 mismatch")
    manifest = {"version": 1, "sdk": "oak2-sdk v0.3", "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"), "files": []}
    pending = []
    with zipfile.ZipFile(SDK) as z:
        bad = z.testzip()
        if bad:
            raise RuntimeError("Corrupt SDK archive member: " + bad)
        for info in z.infolist():
            if info.is_dir():
                continue
            if info.filename.startswith("sdk_mods/.stubs/"):
                continue
            pending.append((info.filename, z.read(info)))
    pending.append(("sdk_mods/bl4_borderlands_esp/__init__.py",
                    (ROOT / "bridge/__init__.py").read_bytes()))
    pending.append(("sdk_mods/bl4_borderlands_esp/pyproject.toml",
                    (ROOT / "sdk_mods/bl4_borderlands_esp/pyproject.toml").read_bytes()))
    # Validate all destinations before any installation write.
    for relative, _ in pending:
        contained_path(relative)
    for relative, data in pending:
        destination = contained_path(relative)
        installed_hash = digest(data)
        if destination.exists() and digest(destination.read_bytes()) == installed_hash:
            continue
        entry = {"path": relative, "sha256": installed_hash}
        if destination.exists():
            backup = ROOT / "backup" / relative
            backup.parent.mkdir(parents=True, exist_ok=True)
            if backup.exists():
                raise RuntimeError("Backup already exists: " + str(backup))
            shutil.copy2(destination, backup)
            entry["backup"] = backup.relative_to(ROOT).as_posix()
        manifest["files"].append(entry)
        MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    print("Installed", len(manifest["files"]), "files. Manifest:", MANIFEST)


if __name__ == "__main__":
    if sys.argv[1:] == ["--uninstall"]:
        uninstall()
    elif not sys.argv[1:]:
        install()
    else:
        raise SystemExit("Usage: install.py [--uninstall]")
