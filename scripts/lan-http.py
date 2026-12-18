"""Pair a private Windows bridge. Public release packages never contain pairing data."""
import argparse
import http.client
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import textwrap
from urllib.parse import urlsplit
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def private_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in net for net in NETWORKS):
        raise ValueError("Expected a private LAN IPv4 address")
    return str(ip)


def source_ip(host, port):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((host, port))
        return route.getsockname()[0]


def package(path, settings):
    # Never overwrite an existing pairing, or include the separate MCP HTTP token.
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        temp = Path(work) / "pair.zip"
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as out:
            out.writestr("keyshot_bridge.py", bridge_script())
            out.write(ROOT / "docs/LAN-HTTP.md", "README.md")
            out.write(ROOT / "scripts/windows/keyshot.ps1", "keyshot.ps1")
            out.writestr("pair.json", json.dumps(settings, indent=2))
        temp.chmod(0o600)
        os.link(temp, path)


def bridge_script():
    """Build the same isolated script for local and LAN installations."""
    source = (ROOT / "bridge/keyshot_bridge.py").read_text(encoding="utf-8")
    header = '"""KeyShot MCP single-file bridge. Run in the KeyShot Scripting Console."""\n'
    if source.startswith(header):
        return source.encode("utf-8")  # Already generated in a release package.
    # Keep imports and classes private even if KeyShot reuses the console's
    # globals. A private __name__ skips the regular local-config entry point.
    script = (header
              + 'from types import FunctionType\n\n'
              'def start_keyshot_bridge():\n'
              + textwrap.indent(source, "    ")
              + '\n    main()\n\n'
              'FunctionType(start_keyshot_bridge.__code__, {\n'
              '    "__name__": "_keyshot_bridge", "__builtins__": __builtins__\n'
              '})()\n')
    compile(script, "keyshot_bridge.py", "exec")
    return script.encode("utf-8")


def background_script(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bridge_script())
    print("Local/LAN bridge (no credentials):", path)


def check(host, port, token):
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", "/health", headers={"Authorization": "Bearer " + token})
        response = conn.getresponse()
        if response.status == 401:
            raise ValueError("HTTP 401: pairing token mismatch. Check lan.json and the client config.")
        if response.status != 200:
            raise ValueError("Bridge HTTP %d. Verify port and allowedClient." % response.status)
        data = json.loads(response.read(1024 * 1024))
        if not isinstance(data, dict) or not data.get("bridgeVersion") or data.get("stopping"):
            raise ValueError("Endpoint is not a running KeyShot bridge")
        print("KeyShot bridge", data["bridgeVersion"], "idleSeconds", data.get("idleSeconds", "unknown"),
              "dispatchMode", data.get("dispatchMode", "unknown"), "timerTicks", data.get("timerTicks", "-"))
    except TimeoutError as exc:
        raise ValueError("Timeout. Run keyshot.ps1 diagnose on Windows and check listener, profile and rules.") from exc
    except ConnectionRefusedError as exc:
        raise ValueError("Connection refused. Run keyshot_bridge.py inside KeyShot and check the port.") from exc
    except (http.client.RemoteDisconnected, ConnectionResetError) as exc:
        raise ValueError("Connection closed. Check the client IP against allowedClient.") from exc
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pack", "check", "connect", "background"))
    parser.add_argument("--host", default=os.getenv("KS_HOST"))
    parser.add_argument("--client", default=os.getenv("KS_CLIENT"))
    parser.add_argument("--port", type=int, default=os.getenv("KS_PORT"))
    parser.add_argument("--idle", type=int, default=os.getenv("KS_IDLE", "0"))
    parser.add_argument("--output", type=Path, default=os.getenv("KS_OUTPUT", str(ROOT / ".local/KeyShot-LAN.zip")))
    args = parser.parse_args()
    if args.action == "background":
        background_script(ROOT / "dist/keyshot_bridge.py")
        return
    path = Path(os.environ.get("KEYSHOT_MCP_CONFIG", Path.home() / ".config/keyshot-mcp/config.json"))
    if not path.is_file():
        parser.error("Run setup first. Missing " + str(path))
    original = path.read_bytes()
    config = json.loads(original)
    if not isinstance(config, dict):
        parser.error("Expected JSON object")
    token = config.get("token")
    if not isinstance(token, str) or len(token) < 32:
        parser.error("Invalid token. Check client configuration.")
    url = urlsplit(config.get("bridgeUrl", "http://127.0.0.1:47831"))
    if not args.host and url.scheme != "http":
        parser.error("Specify --host explicitly for HTTP LAN pairing.")
    host = private_ip(args.host or url.hostname)
    port = args.port if args.port is not None else url.port or 47831
    if not 1 <= port <= 65535 or args.idle < 0:
        parser.error("Invalid port or idle seconds")
    client = private_ip(args.client or source_ip(host, port))
    if host == client:
        parser.error("Use local setup for the same machine.")
    endpoint = f"http://{host}:{port}"
    print(f"{client} -> {endpoint} (trusted LAN only, unencrypted HTTP)")
    if args.action == "pack":
        package(args.output, dict(bridgeHost=host, bridgePort=port, allowedClient=client,
                                  idleSeconds=args.idle, token=token))
        print("Private package containing credentials:", args.output)
        return
    check(host, port, token)
    if args.action == "connect" and config.get("bridgeUrl") != endpoint:
        if path.is_symlink() or path.read_bytes() != original:
            parser.error("Config changed or is a symbolic link. Update manually.")
        with tempfile.TemporaryDirectory(dir=path.parent) as work:
            new = Path(work) / "config.json"
            config["bridgeUrl"] = endpoint
            new.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
            new.chmod(0o600)
            os.replace(new, path)
        print("Saved bridgeUrl. Restart the MCP client.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, http.client.HTTPException) as error:
        sys.exit(str(error))
