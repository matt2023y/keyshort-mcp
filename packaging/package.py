#!/usr/bin/env python3
"""Build distributable archives from an explicit file allowlist; never include secrets."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / "dist" / "packages"
DEFAULT_TARGETS = ["darwin/arm64", "darwin/amd64", "windows/amd64", "linux/amd64", "linux/arm64"]
GO = os.environ.get("GO", "go")


def run(args, cwd=ROOT, env=None):
    return subprocess.run(args, cwd=cwd, env=env, check=True, text=True, capture_output=True).stdout.strip()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def copy(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)


def json_stream(text):
    decoder = json.JSONDecoder()
    while text.strip():
        text = text.lstrip()
        value, end = decoder.raw_decode(text)
        yield value
        text = text[end:]


def licenses(stage):
    """Include notices from installed Go production modules."""
    modules = []
    for module in json_stream(run([GO, "list", "-m", "-json", "all"], cwd=ROOT / "go-server")):
        if not module.get("Main") and module.get("Dir"):
            modules.append((module["Path"], module.get("Version", ""), Path(module["Dir"])))
    notices = []
    for name, version, folder in sorted(set(modules)):
        key = re.sub(r"[^a-zA-Z0-9._-]", "_", name + "-" + version)
        files = []
        for source in sorted(folder.iterdir()):
            if source.is_file() and source.name.lower().startswith(("license", "licence", "copying", "notice")):
                dest = stage / "third-party" / key / source.name
                copy(source, dest)
                files.append(str(dest.relative_to(stage)))
        notices.append({"module": name, "version": version, "licenseFiles": files})
    write_json(stage / "third-party" / "modules.json", notices)


def manifest():
    return json.loads((ROOT / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))


def add_setup(stage, windows):
    executable = "keyshot-mcp-go.exe" if windows else "keyshot-mcp-go"
    config = {"mcpServers": {"keyshot-go": {"command": "./bin/" + executable, "args": []}}}
    sh_command = 'exec "$package_dir/bin/keyshot-mcp-go" setup --output "$package_dir/.mcp.json"\n'
    cmd_command = '"%~dp0bin\\keyshot-mcp-go.exe" setup --output "%~dp0.mcp.json"\r\n'
    # Portable templates deliberately contain no build-machine paths. Setup
    # resolves absolute paths after extraction and creates a private local token.
    write_json(stage / ".mcp.json", config)
    if not windows:
        script = '#!/bin/sh\nset -eu\npackage_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"\n' + sh_command
        (stage / "setup.sh").write_text(script, encoding="utf-8")
        (stage / "setup.sh").chmod(0o755)
    if windows:
        (stage / "setup.cmd").write_bytes(("@echo off\r\n" + cmd_command + "exit /b %errorlevel%\r\n").encode("utf-8"))


def archive(stage, destination):
    # Stable file ordering/timestamps make identical inputs produce identical ZIPs.
    temporary = destination.with_suffix(".zip.tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
        for path in sorted(stage.rglob("*")):
            if not path.is_file():
                continue
            info = zipfile.ZipInfo(stage.name + "/" + path.relative_to(stage).as_posix(), (2020, 1, 1, 0, 0, 0))
            info.create_system = 3
            mode = 0o755 if path.stat().st_mode & stat.S_IXUSR else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            output.writestr(info, path.read_bytes(), compresslevel=9)
    os.replace(temporary, destination)


def package(target, version):
    name = "keyshort-mcp-go"
    windows = target.startswith("windows/")
    suffix = target.replace("/", "-")
    destination = RELEASES / f"{name}-{version}-{suffix}.zip"
    print(f"Packaging Go {target} …", flush=True)
    with tempfile.TemporaryDirectory(prefix="keyshot-package-") as temp:
        stage = Path(temp) / name
        stage.mkdir()
        for file in ("skills/keyshot-mcp/SKILL.md", "docs/LAN-HTTP.md",
                     "scripts/lan-http.py", "scripts/windows/keyshot.ps1", "CHANGELOG.md", "docs/ARCHITECTURE.md", "docs/GO_AND_PACKAGING.md"):
            copy(ROOT / file, stage / file)
        bridge = stage / "bridge/keyshot_bridge.py"
        bridge.parent.mkdir()
        bridge.write_bytes(runpy.run_path(str(ROOT / "scripts/lan-http.py"))["bridge_script"]())
        readme = (ROOT / "README.md").read_text(encoding="utf-8").replace("packaging/README_FIRST.md", "README_FIRST.md")
        (stage / "README.md").write_text(readme, encoding="utf-8")
        copy(ROOT / "packaging/README_FIRST.md", stage / "README_FIRST.md")
        write_json(stage / ".codex-plugin/plugin.json", manifest())
        add_setup(stage, windows)
        info = {"version": version, "variant": "go", "target": target, "setupRequired": True}
        goos, goarch = target.split("/")
        binary = stage / "bin" / ("keyshot-mcp-go.exe" if windows else "keyshot-mcp-go")
        binary.parent.mkdir()
        env = {**os.environ, "GOOS": goos, "GOARCH": goarch, "CGO_ENABLED": "0"}
        run([GO, "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w -buildid=", "-o", str(binary), "./cmd/keyshot-mcp"], ROOT / "go-server", env)
        binary.chmod(0o755)
        info["goVersion"] = run([GO, "version"])
        copy(ROOT / "go-server/go.mod", stage / "build-info/go.mod")
        copy(ROOT / "go-server/go.sum", stage / "build-info/go.sum")
        licenses(stage)
        write_json(stage / "build-info.json", info)
        archive(stage, destination)
    print(f"Created {destination.relative_to(ROOT)} ({destination.stat().st_size:,} bytes)", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-platforms", action="store_true")
    parser.add_argument("--targets", help="Comma-separated GOOS/GOARCH targets, e.g. darwin/arm64,windows/amd64")
    args = parser.parse_args()
    version = json.loads((ROOT / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
    targets = args.targets.split(",") if args.targets else DEFAULT_TARGETS if args.all_platforms else [run([GO, "env", "GOOS"]) + "/" + run([GO, "env", "GOARCH"])]
    supported = set(run([GO, "tool", "dist", "list"]).splitlines())
    for target in targets:
        if target not in supported:
            raise ValueError("Unsupported Go target: " + target)
    RELEASES.mkdir(parents=True, exist_ok=True)
    for target in dict.fromkeys(targets):
        package(target, version)
    checksums = [hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.name
                 for path in sorted(RELEASES.glob(f"keyshort-mcp-go-{version}-*.zip"))]
    (RELEASES / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="utf-8")
    print("SHA-256 checksums: dist/packages/SHA256SUMS")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr.strip() or str(error)) from error
