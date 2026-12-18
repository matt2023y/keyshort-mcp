"""Install the local KeyShot MCP skill with working project references."""

import argparse
import os
from pathlib import Path
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, required=True)
    args = parser.parse_args()
    source = ROOT / "skills" / "keyshot-mcp" / "SKILL.md"
    destination = args.dest.expanduser()
    content = source.read_text(encoding="utf-8")
    content = content.replace(
        "使用本技能随附的项目或插件根目录（本文件上两级）。",
        f"使用本机项目根目录 `{ROOT}` 执行相关命令。",
    ).replace(
        "(../../docs/GO_AND_PACKAGING.md)", f"(<{ROOT / 'docs' / 'GO_AND_PACKAGING.md'}>)"
    ).replace(
        "(../../docs/LAN-HTTP.md)", f"(<{ROOT / 'docs' / 'LAN-HTTP.md'}>)"
    )
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=destination, delete=False
    ) as output:
        output.write(content)
        temporary = Path(output.name)
    try:
        os.replace(temporary, destination / "SKILL.md")
    finally:
        temporary.unlink(missing_ok=True)
    print("Installed KeyShot MCP skill:", destination / "SKILL.md")


if __name__ == "__main__":
    main()
