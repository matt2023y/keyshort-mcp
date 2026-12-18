#!/usr/bin/env python3
"""Verify checksums, archive contents, target binaries and extracted native startup."""
import hashlib
import json
import os
import runpy
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
import zipfile
from build_tools import resolve_tool

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / "dist/packages"
GO = os.environ.get("GO", "go")
UPX = os.environ.get("UPX_BIN", "upx")


def run(args, **kwargs):
    return subprocess.run([resolve_tool(args[0]), *args[1:]], check=True, text=True, capture_output=True, **kwargs).stdout.strip()


def main():
    version = json.loads((ROOT / ".codex-plugin/plugin.json").read_text())["version"]
    checksums = {}
    for line in (RELEASES / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        checksums[name] = digest
    host = run([GO, "env", "GOOS"]) + "/" + run([GO, "env", "GOARCH"])
    native = None
    with tempfile.TemporaryDirectory(prefix="keyshot-release-test-") as temp:
        extraction = Path(temp)
        for archive in sorted(RELEASES.glob(f"keyshort-mcp-go-{version}-*.zip")):
            assert hashlib.sha256(archive.read_bytes()).hexdigest() == checksums[archive.name], archive.name
            with zipfile.ZipFile(archive) as zipped:
                assert zipped.testzip() is None
                names = zipped.namelist()
                assert all(not PurePosixPath(n).is_absolute() and ".." not in PurePosixPath(n).parts for n in names)
                roots = {PurePosixPath(n).parts[0] for n in names}
                assert len(roots) == 1
                root = roots.pop()
                info = json.loads(zipped.read(root + "/build-info.json"))
                assert json.loads(zipped.read(root + "/.codex-plugin/plugin.json"))["name"] == root
                notices = zipped.read(root + "/THIRD_PARTY_LICENSES.txt")
                assert b"Module: github.com/modelcontextprotocol/go-sdk" in notices
                assert b"--- LICENSE" in notices
                assert not any(v in n for n in names for v in ["/node_modules/", "/.local/", "/.env", "/__pycache__/", "/config.json"])
                assert "/Users/" not in zipped.read(root + "/.mcp.json").decode()
                assert "KEYSHOT_BRIDGE_TOKEN" not in zipped.read(root + "/.mcp.json").decode()
                assert info["version"] == version
                assert not any(Path(n).name.lower() in {"readme.md", "readme_first.md", "lan_release_notes.md", "release_notes.md"} for n in names)
                assert not any(Path(n).name in ("lan.json","pair.json") for n in names)
                for file in ("skills/keyshot-mcp/SKILL.md", "scripts/lan-http.py", "scripts/windows/keyshot.ps1",
                             "bridge/keyshot_bridge.py"):
                    assert root + "/" + file in names
                assert not any(n.endswith("/keyshot_lan.py") for n in names)
                assert zipped.read(root + "/bridge/keyshot_bridge.py") == runpy.run_path(str(ROOT / "scripts/lan-http.py"))["bridge_script"]()
                folder = extraction / archive.stem
                zipped.extractall(folder)
                for entry in zipped.infolist():
                    if not entry.is_dir():
                        (folder / entry.filename).chmod((entry.external_attr >> 16) & 0o777)
                package = folder / root
                assert info["variant"] == "go"
                goos, goarch = info["target"].split("/")
                expected_files = {".codex-plugin/plugin.json", ".mcp.json", "build-info.json", "THIRD_PARTY_LICENSES.txt",
                                  "skills/keyshot-mcp/SKILL.md", "scripts/lan-http.py",
                                  "scripts/windows/keyshot.ps1", "bridge/keyshot_bridge.py",
                                  "scripts/setup.cmd" if goos == "windows" else "scripts/setup.sh",
                                  "bin/keyshot-mcp-go.exe" if goos == "windows" else "bin/keyshot-mcp-go"}
                assert {n.removeprefix(root + "/") for n in names} == expected_files
                binary = package / "bin" / ("keyshot-mcp-go.exe" if goos == "windows" else "keyshot-mcp-go")
                assert info["trimpath"] and binary.stat().st_size == info["binaryBytes"]
                metadata_binary = binary
                if goos in ("linux", "windows"):
                    assert info["compression"] == "upx" and info["binaryBytes"] < info["originalBytes"]
                    run([UPX, "-t", str(binary)])
                    metadata_binary = folder / ("unpacked-" + binary.name)
                    run([UPX, "-d", "-o", str(metadata_binary), str(binary)])
                else:
                    assert info["compression"] == "none"
                metadata = run([GO, "version", "-m", str(metadata_binary)])
                for expected in ["GOOS=" + goos, "GOARCH=" + goarch, "CGO_ENABLED=0", "-trimpath=true"]:
                    assert expected in metadata, expected
                if info["target"] == host:
                    native = package
                    assert f"keyshort-mcp-go {version}" in run([str(binary), "--version"])
                print("PASS archive", archive.name, flush=True)
        assert native is not None, "Build current-platform Go package before verification"
        config = extraction / "test-config.json"
        config_text = json.dumps({"bridgeUrl": "http://127.0.0.1:47831", "token": "t" * 64,
                                 "mcpToken": "m" * 64, "allowedRoots": [str(extraction)], "requestTimeoutMs": 30000})
        config.write_text(config_text)
        env = {**os.environ, "KEYSHOT_MCP_CONFIG": str(config)}
        package = native
        if os.name == "nt":
            run(["cmd", "/c", str(package / "scripts/setup.cmd")], cwd=extraction, env=env)
        else:
            run(["sh", str(package / "scripts/setup.sh")], cwd=extraction, env=env)
        assert config.read_text() == config_text, "Setup overwrote shared configuration"
        servers = json.loads((package / ".mcp.json").read_text())["mcpServers"]
        for value in servers.values():
            assert Path(value["command"]).is_absolute()
            assert value["env"]["KEYSHOT_MCP_CONFIG"] == str(config)
        executable = native / "bin" / ("keyshot-mcp-go.exe" if os.name == "nt" else "keyshot-mcp-go")
        subprocess.run([resolve_tool(GO), "-C", str(ROOT / "go-server"), "run", "./cmd/verify", "--binary", str(executable), "--fixture", str(ROOT / "tests/fake_keyshot.py")], cwd=ROOT, check=True)
        print("PASS extracted setup launchers and Go runtime package")


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError as error:
        raise SystemExit(str(error)) from error
