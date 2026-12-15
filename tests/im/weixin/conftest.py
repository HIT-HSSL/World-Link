from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
for path in (
    ROOT / "src",
    ROOT / "deploy" / "mhs-sdk",
    Path(__file__).parent,
    Path(__file__).parents[2],
):
    sys.path.insert(0, str(path))
