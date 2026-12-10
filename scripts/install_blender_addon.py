#!/usr/bin/env python3
"""
Installs My_Assistant Live Blender Bridge Add-on into the local Blender user scripts directory.
"""

from __future__ import annotations

import shutil
from pathlib import Path

ADDON_SRC = Path(__file__).resolve().parent.parent / "capabilities" / "blender_addon" / "my_assistant_bridge.py"


def main() -> None:
    cfg_root = Path.home() / ".config" / "blender"
    versions = sorted([p for p in cfg_root.iterdir() if p.is_dir()], reverse=True) if cfg_root.exists() else []
    target_ver = versions[0] if versions else (cfg_root / "5.3")
    addons_dir = target_ver / "scripts" / "addons"
    addons_dir.mkdir(parents=True, exist_ok=True)
    dst = addons_dir / "my_assistant_bridge.py"
    shutil.copy2(ADDON_SRC, dst)
    print(f"✅ Blender Add-on kopyalandı: {dst}")
    print("👉 Blender'da: Edit → Preferences → Add-ons → 'My_Assistant Live Bridge' kutucuğunu işaretleyin.")
    print("   (Veya tek komutla açmak için: blender --python-expr \"import my_assistant_bridge; my_assistant_bridge.register()\")")


if __name__ == "__main__":
    main()
