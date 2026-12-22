"""tiny json settings file (last path, window layout, known field names)"""

from __future__ import annotations

import json
import os
from pathlib import Path

DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "s0vie" / "RetroReEdit0r"
FILE = DIR / "settings.json"

DEFAULTS = {
    "last_path": "",
    "boot_sequence": True,
    "known_fields": {},       # prefix -> full property name seen on the last scan
    "known_engine": "",
    "geometry": "",
    "split_main": "",
    "split_body": "",
}


class Settings:
    def __init__(self):
        self.data = dict(DEFAULTS)
        try:
            loaded = json.loads(FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except (OSError, ValueError):
            pass

    def get(self, key, default=None):
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key, value, save=True):
        self.data[key] = value
        if save:
            self.save()

    def save(self):
        try:
            DIR.mkdir(parents=True, exist_ok=True)
            tmp = FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            os.replace(tmp, FILE)
        except OSError:
            pass   # settings are a convenience; never fail over them
