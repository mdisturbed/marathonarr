"""Assemble dist/telecastarr-<version>.zip. Nothing is bundled beyond the plugin's own code."""
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "telecastarr"


def main() -> None:
    subprocess.run([sys.executable, str(ROOT / "scripts" / "gen_manifest.py")], check=True)
    version = json.loads((SRC / "plugin.json").read_text())["version"]
    out = ROOT / "dist" / f"telecastarr-{version}.zip"
    out.parent.mkdir(exist_ok=True)
    files = [p for p in sorted(SRC.rglob("*"))
             if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            z.write(p, f"telecastarr/{p.relative_to(SRC).as_posix()}")
        z.write(ROOT / "README.md", "telecastarr/README.md")
        z.write(ROOT / "LICENSE", "telecastarr/LICENSE")
    print("built", out, f"{out.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
