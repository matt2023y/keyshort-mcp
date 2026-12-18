#!/usr/bin/env python3
"""Build distributable archives from an explicit file allowlist; never include secrets."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import tempfile
import zipfile
from build_tools import resolve_tool

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / "dist" / "packages"
DEFAULT_TARGETS = ["darwin/arm64", "darwin/amd64", "windows/amd64", "linux/amd64", "linux/arm64"]
GO = os.environ.get("GO", "go")
UPX = os.environ.get("UPX_BIN", "upx")


def run(args, cwd=ROOT, env=None):
    command = [resolve_tool(args[0]), *args[1:]]
    return subprocess.run(command, cwd=cwd, env=env, check=True, text=True, capture_output=True).stdout.strip()


def build_binary(binary, target):
    goos, goarch = target.split("/")
    binary.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "GOOS": goos, "GOARCH": goarch, "CGO_ENABLED": "0"}
    # Compile into a temporary directory so a failed pack cannot replace a
    # previously working local executable.
    with tempfile.TemporaryDirectory(dir=binary.parent) as work:
        staged = Path(work) / binary.name
        run([GO, "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w -buildid=", "-o", str(staged), "./cmd/keyshot-mcp"], ROOT / "go-server", env)
        original = staged.stat().st_size
        compressed = goos in ("windows", "linux")
        metadata = {"trimpath": True, "compression": "none", "originalBytes": original}
        if compressed:
            run([UPX, "--best", "--lzma", str(staged)])
            run([UPX, "-t", str(staged)])
            metadata.update(compression="upx", upxVersion=run([UPX, "--version"]).splitlines()[0])
        elif goos == "darwin":
            metadata["compressionNote"] = "UPX disabled for macOS compatibility"
        metadata["binaryBytes"] = staged.stat().st_size
        staged.chmod(0o755)
        os.replace(staged, binary)
    print(f"{target}: {original:,} -> {metadata['binaryBytes']:,} bytes ({metadata['compression']})", flush=True)
    return metadata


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
    """Combine dependency names, versions and complete notices in one file."""
    modules = []
    for module in json_stream(run([GO, "list", "-m", "-json", "all"], cwd=ROOT / "go-server")):
        if not module.get("Main") and module.get("Dir"):
            modules.append((module["Path"], module.get("Version", ""), Path(module["Dir"])))
    sections = [b"KeyShot MCP - Third-party licenses and notices\n"]
    for name, version, folder in sorted(set(modules)):
        sections.append(f"\n{'=' * 72}\nModule: {name}\nVersion: {version}\n".encode("utf-8"))
        for source in sorted(folder.iterdir()):
            if source.is_file() and source.name.lower().startswith(("license", "licence", "copying", "notice")):
                sections.append(f"\n--- {source.name} ---\n".encode("utf-8"))
                sections.append(source.read_bytes())
                sections.append(b"\n")
    (stage / "THIRD_PARTY_LICENSES.txt").write_bytes(b"".join(sections))


def manifest():
    return json.loads((ROOT / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))


def add_setup(stage, windows):
    executable = "keyshot-mcp-go.exe" if windows else "keyshot-mcp-go"
    config = {"mcpServers": {"keyshot-go": {"command": "./bin/" + executable, "args": []}}}
    sh_command = 'exec "$package_dir/bin/keyshot-mcp-go" setup --output "$package_dir/.mcp.json"\n'
    cmd_command = '"%~dp0..\\bin\\keyshot-mcp-go.exe" setup --output "%~dp0..\\.mcp.json"\r\n'
    # Portable templates deliberately contain no build-machine paths. Setup
    # resolves absolute paths after extraction and creates a private local token.
    write_json(stage / ".mcp.json", config)
    if not windows:
        script = '#!/bin/sh\nset -eu\npackage_dir="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"\n' + sh_command
        (stage / "scripts/setup.sh").write_text(script, encoding="utf-8")
        (stage / "scripts/setup.sh").chmod(0o755)
    if windows:
        (stage / "scripts/setup.cmd").write_bytes(("@echo off\r\n" + cmd_command + "exit /b %errorlevel%\r\n").encode("utf-8"))


def archive(stage, destination):
    # Stable file ordering/timestamps make identical inputs produce identical ZIPs.
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=destination.name + ".", suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
    try:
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
        temporary.chmod(0o644)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def package(target, version):
    name = "keyshort-mcp-go"
    windows = target.startswith("windows/")
    suffix = target.replace("/", "-")
    destination = RELEASES / f"{name}-{version}-{suffix}.zip"
    print(f"Packaging Go {target} …", flush=True)
    with tempfile.TemporaryDirectory(prefix="keyshot-package-") as temp:
        stage = Path(temp) / name
        stage.mkdir()
        for file in ("skills/keyshot-mcp/SKILL.md", "scripts/lan-http.py", "scripts/windows/keyshot.ps1"):
            copy(ROOT / file, stage / file)
        bridge = stage / "bridge/keyshot_bridge.py"
        bridge.parent.mkdir()
        bridge.write_bytes(runpy.run_path(str(ROOT / "scripts/lan-http.py"))["bridge_script"]())
        write_json(stage / ".codex-plugin/plugin.json", manifest())
        add_setup(stage, windows)
        info = {"version": version, "variant": "go", "target": target, "setupRequired": True}
        binary = stage / "bin" / ("keyshot-mcp-go.exe" if windows else "keyshot-mcp-go")
        info.update(build_binary(binary, target))
        info["goVersion"] = run([GO, "version"])
        licenses(stage)
        write_json(stage / "build-info.json", info)
        archive(stage, destination)
    print(f"Created {destination.relative_to(ROOT)} ({destination.stat().st_size:,} bytes)", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-platforms", action="store_true")
    parser.add_argument("--targets", help="Comma-separated GOOS/GOARCH targets, e.g. darwin/arm64,windows/amd64")
    parser.add_argument("--binary", type=Path, help="Build one executable for the current Go target")
    args = parser.parse_args()
    if args.binary:
        target = run([GO, "env", "GOOS"]) + "/" + run([GO, "env", "GOARCH"])
        build_binary(args.binary.resolve(), target)
        return
    version = json.loads((ROOT / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
    targets = args.targets.split(",") if args.targets else DEFAULT_TARGETS if args.all_platforms else [run([GO, "env", "GOOS"]) + "/" + run([GO, "env", "GOARCH"])]
    supported = set(run([GO, "tool", "dist", "list"]).splitlines())
    for target in targets:
        if target not in supported:
            raise ValueError("Unsupported Go target: " + target)
    RELEASES.mkdir(parents=True, exist_ok=True)
    for target in dict.fromkeys(targets):
        package(target, version)
    archives = sorted(RELEASES.glob(f"keyshort-mcp-go-{version}-*.zip"))
    checksums = [hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.name for path in archives]
    (RELEASES / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="utf-8")
    print("SHA-256 checksums: dist/packages/SHA256SUMS")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr.strip() or str(error)) from error
    except FileNotFoundError as error:
        raise SystemExit(str(error)) from error
