#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Build Leptron's distribution: leptron-VERSION.tar.gz, its .sha256 and
leptron-VERSION.install.sh (the installer, which knows the archive's sha256).

The archive holds leptron-VERSION/ with the program (bin/, lib/) including a static native APK reader, its
documents and MANIFEST.sha256. It is reproducible: entries are sorted,
owned by 0:0 and dated SOURCE_DATE_EPOCH (default 2026-01-01).
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
SHIPPED_DIRS = ("bin", "lib", "docs", "keys", "LICENSES")
SHIPPED_FILES = ("VERSION", "LICENSE", "PROVENANCE.md", "README.md", "INSTALL.md", "CHANGELOG.md")
VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$")
DEFAULT_EPOCH = 1767225600  # 2026-01-01T00:00:00Z


TARGET = "x86_64-unknown-linux-musl"


def licence_files(folder):
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.name.upper().startswith(("LICENCE", "LICENSE", "COPYING", "COPYRIGHT", "NOTICE", "UNLICENSE")):
            yield path


def extractor_files():
    """Build the pinned helper and include the licences of its linked dependencies."""
    manifest = ROOT / "vendor/apk-info-extractor/Cargo.toml"
    target_dir = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "dist/native")).resolve()
    env = dict(os.environ, CARGO_TARGET_DIR=str(target_dir))
    env.setdefault("CC_x86_64_unknown_linux_musl", "musl-gcc")
    env.setdefault("CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER", "cc")
    args = ["--locked", "--manifest-path", str(manifest)]
    try:
        subprocess.run(["cargo", "build", *args, "--release", "--target", TARGET], env=env, check=True)
        meta = json.loads(subprocess.check_output(
            ["cargo", "metadata", *args, "--format-version", "1", "--filter-platform", TARGET], env=env))
        sysroot = Path(subprocess.check_output(["rustc", "--print", "sysroot"], env=env, text=True).strip())
        rust_version = subprocess.check_output(["rustc", "--version"], env=env, text=True).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"build-dist: APK extractor build failed. See INSTALL.md for the build requirements ({exc}).")
    binary = (target_dir / TARGET / "release/apk-info-extractor").read_bytes()
    if binary[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H", binary, 18)[0] != 62:
        raise SystemExit("build-dist: expected a Linux x86_64 ELF APK extractor")
    table = struct.unpack_from("<Q", binary, 32)[0]
    size, count = struct.unpack_from("<HH", binary, 54)
    if any(struct.unpack_from("<I", binary, table + index * size)[0] == 3 for index in range(count)):
        raise SystemExit("build-dist: expected a static APK extractor with no ELF interpreter")
    files = [("lib/leptron/apk-info-extractor", binary, True)]
    prefix = "LICENSES/apk-extractor"
    linked = {node["id"] for node in meta["resolve"]["nodes"]}
    packages = [package for package in meta["packages"] if package["id"] in linked and package["source"]]
    notes = [f"APK extractor target: {TARGET}", rust_version, "Locked Cargo dependencies:"]
    for package in packages:
        name, version = package["name"], package["version"]
        folder = Path(package["manifest_path"]).parent
        notices = list(licence_files(folder))
        # This derive crate from the deku workspace ships without its licence
        # files. Include the matching workspace crate's notices.
        if not notices and name == "deku_derive":
            folder = folder.with_name(f"deku-{version}")
            notices = list(licence_files(folder))
        if not notices and name in {"asc-arsc", "asc-axml"} and package["license"] == "Apache-2.0":
            notes.append(f"{name} {version}: Apache-2.0 (see LICENSES/asc-rs-Apache-2.0.txt)")
            continue
        if not notices:
            raise SystemExit(f"build-dist: review missing licence notices for {name} {version}")
        notes.append(f"{name} {version}: {package['license']}")
        for path in notices:
            files.append((f"{prefix}/{name}-{version}/{path.relative_to(folder).as_posix()}", path.read_bytes(), False))
    rust_docs = sysroot / "share/doc/rust"
    for path in [rust_docs / "COPYRIGHT-library.html", *sorted((rust_docs / "licenses").glob("*.txt"))]:
        if not path.is_file():
            raise SystemExit("build-dist: the Rust toolchain must include standard-library copyright notices")
        files.append((f"{prefix}/rust/{path.relative_to(rust_docs).as_posix()}", path.read_bytes(), False))
    files.append((f"{prefix}/BUILD.txt", ("\n".join(notes) + "\n").encode(), False))
    return files


def shipped(version):
    """(path in the archive, bytes, executable) for every shipped file."""
    found = []
    for name in SHIPPED_FILES:
        path = ROOT / name
        if path.is_file():
            data = version.encode() + b"\n" if name == "VERSION" else path.read_bytes()
            found.append((name, data, False))
    for folder in SHIPPED_DIRS:
        base = ROOT / folder
        if not base.is_dir():
            continue
        for parent, dirs, files in os.walk(str(base)):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in sorted(files):
                if name.endswith(".pyc"):
                    continue
                path = Path(parent) / name
                if path.is_symlink():
                    raise SystemExit("build-dist: links are not shipped: {}".format(path))
                found.append((path.relative_to(ROOT).as_posix(), path.read_bytes(), os.access(str(path), os.X_OK)))
    return sorted(found)


def tar_bytes(version, files, epoch):
    top = "leptron-" + version
    manifest = "".join("{}  {}\n".format(hashlib.sha256(data).hexdigest(), name) for name, data, _ in files)
    entries = files + [("MANIFEST.sha256", manifest.encode(), False)]
    folders = sorted({"/".join(name.split("/")[:i]) for name, _, _ in entries for i in range(1, name.count("/") + 1)})
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as archive:
        def add(name, data=None, mode=0o755):
            info = tarfile.TarInfo(top + ("/" + name if name else ""))
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = epoch
            if data is None:
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                archive.addfile(info)
            else:
                info.size = len(data)
                info.mode = mode
                archive.addfile(info, io.BytesIO(data))
        add("")
        for folder in folders:
            add(folder)
        for name, data, executable in sorted(entries):
            add(name, data, 0o755 if executable else 0o644)
    compressed = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=compressed, mtime=0, compresslevel=9) as stream:
        stream.write(raw.getvalue())
    return compressed.getvalue()


def installer(version, digest):
    preamble = (ROOT / "scripts/install-preamble.sh").read_text(encoding="utf-8")
    program = (ROOT / "lib/leptron/installer.py").read_text(encoding="utf-8")
    for placeholder in ('VERSION = "__LEPTRON_VERSION__"', 'ARCHIVE_SHA256 = "__LEPTRON_ARCHIVE_SHA256__"'):
        if program.count(placeholder) != 1:
            raise SystemExit("build-dist: installer.py lacks " + placeholder)
    program = program.replace('VERSION = "__LEPTRON_VERSION__"', 'VERSION = "{}"'.format(version))
    program = program.replace('ARCHIVE_SHA256 = "__LEPTRON_ARCHIVE_SHA256__"', 'ARCHIVE_SHA256 = "{}"'.format(digest))
    return preamble.replace("__LEPTRON_VERSION__", version) + program


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(ROOT / "dist"), help="output folder (default: dist/)")
    parser.add_argument("--version", help="build as this version instead of VERSION's (for tests)")
    args = parser.parse_args()
    version = args.version or (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if not VERSION_PATTERN.match(version):
        parser.error("not a version: {}".format(version))
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", DEFAULT_EPOCH))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    data = tar_bytes(version, sorted(shipped(version) + extractor_files()), epoch)
    digest = hashlib.sha256(data).hexdigest()
    name = "leptron-{}.tar.gz".format(version)
    (out / name).write_bytes(data)
    (out / (name + ".sha256")).write_text("{}  {}\n".format(digest, name))
    script = out / "leptron-{}.install.sh".format(version)
    script.write_text(installer(version, digest))
    script.chmod(0o755)
    print("{}\n{}\n{}".format(out / name, out / (name + ".sha256"), script))
    print("sha256 {}".format(digest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
