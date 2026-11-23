import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from PIL import Image

from .utils import LANCZOS_FILTER, strip_json_comments


class SMDataLoader:
    """Загружает .shapeset/.json, названия, иконки из IconMap и .lua скрипты."""

    def __init__(self, game_dir: Path):
        self.game_dir = game_dir
        self.items = {}
        self.titles = {}
        self.icon_coords = {}
        self.atlas_cache = {}
        self.lua_files = []

    def load_all(self):
        self.items.clear()
        self.titles.clear()
        self.icon_coords.clear()
        self.atlas_cache.clear()
        self.lua_files.clear()

        if not self.game_dir or not self.game_dir.exists():
            return

        self._load_descriptions()
        self._load_icon_maps()
        self._load_shapesets()
        self._scan_lua_files()

    def _load_descriptions(self):
        candidates = [
            self.game_dir / "Data/Gui/Language/English/InventoryItemDescriptions.json",
            self.game_dir / "Survival/Gui/Language/English/InventoryItemDescriptions.json",
            self.game_dir / "ChallengeData/Gui/Language/English/InventoryItemDescriptions.json",
        ]
        for path in candidates:
            if not path.exists():
                continue
            try:
                data = json.loads(strip_json_comments(path.read_text(encoding="utf-8", errors="ignore")))
                for uid, info in data.items():
                    if isinstance(info, dict) and info.get("title"):
                        self.titles[uid.lower()] = info["title"]
            except Exception:
                continue

    def _load_icon_maps(self):
        for xml_path in self.game_dir.rglob("IconMap*.xml"):
            try:
                tree = ET.parse(xml_path)
                root = tree.getroot()
                for group in root.findall(".//Group"):
                    tex_name = group.attrib.get("texture", "")
                    size_str = group.attrib.get("size", "96 96").split()
                    w, h = int(size_str[0]), int(size_str[1])
                    png_path = xml_path.parent / tex_name
                    if not png_path.exists():
                        continue
                    for index in group.findall("Index"):
                        item_uuid = index.attrib.get("name", "").lower()
                        frame = index.find("Frame")
                        if item_uuid and frame is not None:
                            pts = frame.attrib.get("point", "0 0").split()
                            x, y = int(pts[0]), int(pts[1])
                            self.icon_coords[item_uuid] = (png_path, x, y, w, h)
            except Exception:
                continue

    MODE_MANIFESTS = (
        ("survival", "Survival"),
        ("creative", "Data"),
        ("challenge", "ChallengeData"),
    )

    def _manifest_shape_files(self, mode: str, sub: str) -> list:
        """Файлы шейпов, которые реально грузит движок: список из shapesets.json."""
        db_dir = self.game_dir / sub / "Objects/Database"
        manifest = db_dir / "shapesets.json"
        files = []
        if manifest.exists():
            try:
                data = json.loads(strip_json_comments(manifest.read_text(encoding="utf-8", errors="ignore")))
                for entry in data.get("shapeSetList", []):
                    p = self.resolve_sm_path(entry)
                    if p:
                        files.append(p)
            except Exception:
                files = []
        if not files:
            sdir = db_dir / "ShapeSets"
            if sdir.exists():
                files.extend(sorted(sdir.rglob("*.shapeset")))
                files.extend(sorted(sdir.rglob("*.json")))
        return files

    def _load_shapesets(self):
        manifest_files = {
            mode: self._manifest_shape_files(mode, sub)
            for mode, sub in self.MODE_MANIFESTS
        }

        for mode, files in manifest_files.items():
            for json_file in sorted(set(files)):
                try:
                    raw = json_file.read_text(encoding="utf-8", errors="ignore")
                    data = json.loads(strip_json_comments(raw))
                except Exception:
                    continue

                if not isinstance(data, dict):
                    continue

                for list_key in ("partList", "blockList"):
                    entries = data.get(list_key, [])
                    if not isinstance(entries, list):
                        continue
                    for entry in entries:
                        if not isinstance(entry, dict):
                            continue
                        uid = str(entry.get("uuid", "")).lower()
                        if not uid:
                            continue
                        if uid in self.items:
                            self.items[uid]["modes"].add(mode)
                            continue

                        raw_name = entry.get("name", uid)
                        display_name = self.titles.get(uid) or raw_name
                        category = "block" if list_key == "blockList" else "part"
                        check_str = f"{raw_name} {display_name}".lower()
                        if "thruster" in entry or "thruster" in check_str:
                            category = "thruster"
                        elif "container" in entry or "chest" in check_str or "container" in check_str:
                            category = "container"
                        elif any(k in entry for k in ("scripted", "steering", "engine", "gasEngine", "electricEngine", "logic")):
                            category = "interactive"

                        restrictions = entry.get("restrictions")
                        liftable = restrictions.get("liftable") if isinstance(restrictions, dict) else None
                        if liftable is None:
                            liftable = True

                        self.items[uid] = {
                            "uuid": uid,
                            "name": display_name,
                            "raw_name": raw_name,
                            "category": category,
                            "source_file": json_file,
                            "list_key": list_key,
                            "liftable": bool(liftable),
                            "modes": {mode},
                            "data": entry,
                        }

    def _scan_lua_files(self):
        for ldir in (
            self.game_dir / "Survival/Scripts/game/interactables",
            self.game_dir / "Data/Scripts/game/interactables",
        ):
            if ldir.exists():
                self.lua_files.extend(sorted(ldir.glob("*.lua")))

    def resolve_sm_path(self, sm_path: str) -> Optional[Path]:
        if not isinstance(sm_path, str):
            return None
        p = sm_path.replace("$GAME_DATA", str(self.game_dir / "Data"))
        p = p.replace("$SURVIVAL_DATA", str(self.game_dir / "Survival"))
        p = p.replace("$CHALLENGE_DATA", str(self.game_dir / "ChallengeData"))
        path = Path(p)
        return path if path.exists() else None

    def find_lua_for_item(self, item: dict) -> Optional[Path]:
        entry = item["data"]
        scripted = entry.get("scripted")
        if isinstance(scripted, dict) and scripted.get("filename"):
            p = self.resolve_sm_path(scripted["filename"])
            if p:
                return p
        if item["category"] == "thruster":
            p = self.game_dir / "Survival/Scripts/game/interactables/Thruster.lua"
            if p.exists():
                return p
        elif item["category"] == "container":
            p = self.game_dir / "Survival/Scripts/game/interactables/Container.lua"
            if p.exists():
                return p
        return None

    def extract_lua_fields(self, lua_path: Path) -> list:
        """Возвращает список (имя_поля, значение, номер_строки) из .lua файла."""
        fields = []
        if not lua_path or not lua_path.exists():
            return fields
        lines = lua_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        pattern = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?\d+(?:\.\d+)?|true|false)\b")
        for idx, line in enumerate(lines, start=1):
            if line.strip().startswith("--"):
                continue
            m = pattern.match(line)
            if m:
                fields.append((m.group(1), m.group(2), idx))
        return fields

    def _first_diffuse(self, sub_mesh_map) -> Optional[Path]:
        if not isinstance(sub_mesh_map, dict):
            return None
        candidates = []
        for sub in sub_mesh_map.values():
            if not isinstance(sub, dict):
                continue
            texs = sub.get("textures")
            if isinstance(texs, dict):
                d = texs.get("diffuse")
                if isinstance(d, str) and d:
                    candidates.append(d)
            tl = sub.get("textureList")
            if isinstance(tl, list):
                for t in tl:
                    if isinstance(t, str) and t:
                        candidates.append(t)
        for pref in ("_dif", ".dif"):
            for c in candidates:
                if pref in c.lower():
                    p = self.resolve_sm_path(c)
                    if p:
                        return p
        for c in candidates:
            low = c.lower()
            if "_asg" in low or "_nor" in low:
                continue
            p = self.resolve_sm_path(c)
            if p:
                return p
        return None

    def _diffuse_from_sub(self, sub) -> Optional[Path]:
        """dif-текстура из описания сабмеша (textures.diffuse или textureList)."""
        candidates = []
        if isinstance(sub.get("textures"), dict):
            d = sub["textures"].get("diffuse")
            if isinstance(d, str) and d:
                candidates.append(d)
        tl = sub.get("textureList")
        if isinstance(tl, list):
            for t in tl:
                if isinstance(t, str) and t:
                    candidates.append(t)
        for pref in ("_dif", ".dif"):
            for c in candidates:
                if pref in c.lower():
                    p = self.resolve_sm_path(c)
                    if p:
                        return p
        for c in candidates:
            low = c.lower()
            if "_asg" in low or "_nor" in low:
                continue
            p = self.resolve_sm_path(c)
            if p:
                return p
        return None

    def find_visual_mesh(self, entry: dict):
        """Визуальный меш из .rend: (mesh_path, texs).

        texs = {"first": Path|None, "by_name": {имя: Path}, "list": [Path|None, ...]}
        """
        rend = entry.get("renderable")
        if isinstance(rend, dict):
            rdata = rend
        elif isinstance(rend, str):
            rend_path = self.resolve_sm_path(rend)
            if not rend_path or rend_path.suffix.lower() != ".rend":
                return None
            try:
                rdata = json.loads(strip_json_comments(rend_path.read_text(encoding="utf-8", errors="ignore")))
            except Exception:
                return None
        else:
            return None
        for lod in rdata.get("lodList", []):
            mesh = lod.get("mesh", "")
            if not isinstance(mesh, str) or not mesh:
                continue
            mp = self.resolve_sm_path(mesh)
            if not mp:
                continue
            if mp.suffix.lower() in (".fbx", ".mesh"):
                texs = {"first": None, "by_name": {}, "list": [], "subs": []}
                smap = lod.get("subMeshMap")
                if isinstance(smap, dict):
                    for key, sub in smap.items():
                        if not isinstance(sub, dict):
                            continue
                        t = self._diffuse_from_sub(sub)
                        texs["by_name"][str(key).lower()] = t
                        texs["list"].append(t)
                        texs["subs"].append({
                            "key": str(key).lower(),
                            "tex": t,
                            "material": str(sub.get("material") or ""),
                            "custom": sub.get("custom") or {},
                        })
                        if t and texs["first"] is None:
                            texs["first"] = t
                slist = lod.get("subMeshList")
                if isinstance(slist, list):
                    for sub in slist:
                        if not isinstance(sub, dict):
                            continue
                        t = self._diffuse_from_sub(sub)
                        texs["list"].append(t)
                        texs["subs"].append({
                            "key": None,
                            "tex": t,
                            "material": str(sub.get("material") or ""),
                            "custom": sub.get("custom") or {},
                        })
                        if t and texs["first"] is None:
                            texs["first"] = t
                return mp, texs
            if mp.suffix.lower() == ".obj":
                return mp, {"first": None, "by_name": {}, "list": []}
            if mp.suffix.lower() == ".mesh":
                texs = {"first": None, "by_name": {}, "list": []}
                for key in ("subMeshMap", "subMeshList"):
                    block = lod.get(key)
                    if not block:
                        continue
                    items = block.items() if isinstance(block, dict) else enumerate(block)
                    for k, sub in items:
                        if not isinstance(sub, dict):
                            continue
                        t = self._diffuse_from_sub(sub)
                        if isinstance(block, dict):
                            texs["by_name"][str(k).lower()] = t
                        texs["list"].append(t)
                        if t and texs["first"] is None:
                            texs["first"] = t
                return mp, texs
        return None

    def find_obj_for_item(self, entry: dict) -> Optional[Path]:
        rend = entry.get("renderable")
        if isinstance(rend, str):
            rend_path = self.resolve_sm_path(rend)
            if rend_path and rend_path.suffix.lower() == ".rend":
                try:
                    rdata = json.loads(strip_json_comments(rend_path.read_text(encoding="utf-8", errors="ignore")))
                    for lod in rdata.get("lodList", []):
                        mesh = lod.get("mesh", "")
                        if mesh.lower().endswith(".obj"):
                            mpath = self.resolve_sm_path(mesh)
                            if mpath:
                                return mpath
                except Exception:
                    pass
        hull = entry.get("hull")
        if isinstance(hull, dict):
            col = hull.get("col", "")
            if isinstance(col, str) and col.lower().endswith(".obj"):
                cpath = self.resolve_sm_path(col)
                if cpath:
                    return cpath
        return None

    def get_icon_image(self, item_uuid: str, size=(96, 96)):
        info = self.icon_coords.get(item_uuid.lower())
        if not info:
            return None
        png_path, x, y, w, h = info
        if png_path not in self.atlas_cache:
            try:
                self.atlas_cache[png_path] = Image.open(png_path).convert("RGBA")
            except Exception:
                return None
        atlas = self.atlas_cache[png_path]
        crop = atlas.crop((x, y, x + w, y + h))
        if size and crop.size != size:
            crop = crop.resize(size, LANCZOS_FILTER)
        return crop


