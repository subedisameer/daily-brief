"""Saving the app's small files so that a crash, a quit or a virus scan halfway never leaves a broken one."""
from __future__ import annotations

import time
from pathlib import Path


def write_text(path: Path, text: str) -> None:
    """Write next to the file, then swap it in. Windows refuses the swap while another program
    (often the virus scanner) has the file open, so try for about a second."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    for attempt in range(6):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.2)
