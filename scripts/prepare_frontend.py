"""Prepare the static UI directory consumed by Tauri."""

import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend-dist"
FRONTEND.mkdir(exist_ok=True)

for asset in ("index.html", "favicon.svg"):
    shutil.copy2(ROOT / asset, FRONTEND / asset)

# IDLR Sans / IDLR Mono are bundled with the app; the UI references them
# relative to index.html, so they must travel with it everywhere
# (desktop shell, browser view, portable zip).
fonts_src = ROOT / "assets" / "fonts"
fonts_dst = FRONTEND / "assets" / "fonts"
fonts_dst.mkdir(parents=True, exist_ok=True)
for font in sorted(fonts_src.glob("*.woff2")):
    shutil.copy2(font, fonts_dst / font.name)
shutil.copy2(fonts_src / "LICENSE.txt", fonts_dst / "LICENSE.txt")
