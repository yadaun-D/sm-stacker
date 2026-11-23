import os
import re
import sys
from pathlib import Path


def find_steam_paths():
    """Ищет папку Scrap Mechanic и папку Blueprints (Windows, Linux Steam/Flatpak/Proton)."""
    home = Path.home()
    game_dir = None
    blueprints_dir = None

    if sys.platform.startswith("win"):
        steam_roots = []
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam_roots.append(Path(winreg.QueryValueEx(key, "SteamPath")[0]))
        except (ImportError, OSError):
            pass
        steam_roots.extend([
            Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam",
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Steam",
        ])

        appdata = os.environ.get("APPDATA")
        if appdata:
            user_root = Path(appdata) / "Axolot Games/Scrap Mechanic/User"
            if user_root.exists():
                user_dirs = sorted(user_root.glob("User_*"))
                if user_dirs:
                    bp = user_dirs[0] / "Blueprints"
                    bp.mkdir(parents=True, exist_ok=True)
                    blueprints_dir = bp
    else:
        steam_roots = [
            home / ".local/share/Steam",
            home / ".steam/steam",
            home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        ]

    for root in steam_roots:
        if not root.exists():
            continue

        candidate_game = root / "steamapps/common/Scrap Mechanic"
        if candidate_game.exists() and not game_dir:
            game_dir = candidate_game

        vdf = root / "steamapps/libraryfolders.vdf"
        if vdf.exists() and not game_dir:
            try:
                content = vdf.read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r'"path"\s+"([^"]+)"', content):
                    lib_game = Path(m.group(1)) / "steamapps/common/Scrap Mechanic"
                    if lib_game.exists():
                        game_dir = lib_game
                        break
            except OSError:
                pass

        if sys.platform.startswith("win"):
            continue

        compat_user = (
            root
            / "steamapps/compatdata/387990/pfx/drive_c/users/steamuser"
            / "AppData/Roaming/Axolot Games/Scrap Mechanic/User"
        )
        if compat_user.exists() and not blueprints_dir:
            user_dirs = sorted(compat_user.glob("User_*"))
            if user_dirs:
                bp = user_dirs[0] / "Blueprints"
                bp.mkdir(parents=True, exist_ok=True)
                blueprints_dir = bp

    return game_dir, blueprints_dir


