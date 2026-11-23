import re
from pathlib import Path
from typing import Optional


class BinaryFieldScanner:
    """Извлекает возможные JSON/controller поля из бинарника ScrapMechanic.exe."""

    KNOWN_HINTS = {
        "thruster": ("thruster", "thrust", "force", "level", "power", "fuel", "flame", "impulse"),
        "container": ("container", "slot", "size", "stack", "chest", "filter", "capacity"),
        "interactive": (
            "level", "speed", "power", "mode", "active", "range", "angle", "delay",
            "timer", "pitch", "volume", "frequency", "color", "light", "cone", "luminance",
        ),
        "part": ("level", "active", "mode", "speed", "power", "force", "range", "angle"),
        "block": ("color", "bounds", "density", "durability", "friction"),
    }

    def __init__(self, game_dir: Path):
        self.game_dir = game_dir
        self.exe_path: Optional[Path] = self._find_exe()
        self.all_strings: list = []

    def _find_exe(self) -> Optional[Path]:
        for rel in ("Release/ScrapMechanic.exe", "ScrapMechanic.exe"):
            p = self.game_dir / rel
            if p.exists():
                return p
        return None

    def scan(self, custom_path: Optional[Path] = None) -> int:
        if custom_path:
            self.exe_path = custom_path
        if not self.exe_path or not self.exe_path.exists():
            return 0

        raw = self.exe_path.read_bytes()
        matches = re.findall(rb"\x00([a-z][a-zA-Z0-9_]{2,31})\x00", raw)
        self.all_strings = sorted({m.decode("ascii") for m in matches})
        return len(self.all_strings)

    def get_fields_for_item(self, item: dict, extra_filter: str = "") -> list:
        if not self.all_strings:
            return []

        cat = item.get("category", "part")
        hints = list(self.KNOWN_HINTS.get(cat, ()))
        for token in re.findall(r"[a-zA-Z]{4,}", f"{item.get('name', '')} {item.get('raw_name', '')}".lower()):
            if token not in hints:
                hints.append(token)

        ef = extra_filter.strip().lower()
        result = []
        for s in self.all_strings:
            sl = s.lower()
            if ef:
                if ef in sl:
                    result.append(s)
            elif any(h in sl for h in hints):
                result.append(s)
        return result[:300]


