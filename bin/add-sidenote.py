#!/usr/bin/env python3
"""Save a sidenote from Pixel 8a (via SSH) into personal-db."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

PDB_DIR = Path.home() / "Projects" / "personal-db"


def main() -> int:
    text = " ".join(sys.argv[1:]).strip()
    if not text:
        text = sys.stdin.read().strip()
    if not text:
        print("empty note", file=sys.stderr)
        return 1

    sys.path.insert(0, str(PDB_DIR))
    import database  # type: ignore

    title = text if len(text) <= 90 else text[:87].rstrip() + "..."
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = f"{text}\n\n- **Captured:** {now_str} via `pixel-bridge` (Pixel 8a)"
    item_id = database.create_item(
        title=title,
        content=content,
        item_type="note",
        status="idea",
        tags=["sidenote", "pixel"],
    )
    print(f"saved #{item_id}: {title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
