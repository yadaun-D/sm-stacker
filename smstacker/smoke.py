"""Headless smoke test: без видимого окна, отчёт и PNG-рендеры для проверки."""
import sys
import tempfile
import time
from pathlib import Path

REFERENCE_ITEMS = (
    "Bathtub",
    "Bearing",
    "Blue Totebot Capsule",
    "Yellow Totebot Capsule",
    "Yellow Tapebot Capsule",
    "Red Tapebot Capsule",
    "Large Rectangular Window",
    "Toilet",
    "Thruster",
    "Gas Engine",
    "Glowbug Capsule",
    "Metal Block Level 1",
    "Glass Block",
    "Beware Farmbots Sign",
    "Large Pipe Corner",
    "Vegetable Box",
)


def run_smoke(out_dir: Path = Path(tempfile.gettempdir()) / "sm-stacker-smoke") -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    from .app import SMStackerApp

    failures = []
    app = SMStackerApp()
    app.withdraw()
    for _ in range(120):
        app.update()
        time.sleep(0.01)

    from . import geometry
    try:
        import sys as _sys
        import numpy as _np
        print(f"python {_sys.version.split()[0]}, numpy {_np.__version__}")
    except Exception:
        pass
    try:
        import pyassimp
        import pyassimp.helper as _ph
        print("pyassimp OK; dirs:", _ph.additional_dirs[:6])
        _gdir = app.loader.game_dir
        _fbx = next((_gdir / "Data/Objects/Mesh/interactive").glob("*.fbx"), None)
        if _fbx:
            with pyassimp.load(str(_fbx), processing=geometry.ASSIMP_GAME_FLAGS) as _sc:
                print(f"assimp direct: {_fbx.name} → meshes={len(_sc.meshes)}")
    except Exception as _e:
        print("assimp direct FAILED:", repr(_e))

    total = len(app.loader.items)
    lift = sum(1 for i in app.loader.items.values() if i["liftable"] and "survival" in i["modes"])
    print(f"предметов: {total}, копипаста в выживании: {lift}")
    if total < 1000:
        failures.append("база не загрузилась")

    app.liftable_var.set(True)
    app._refresh_list()
    shown = len(app.filtered_uuids)
    app.liftable_var.set(False)
    app._refresh_list()
    print(f"фильтр копипасты: {shown} предметов")
    if shown < 500:
        failures.append("фильтр копипасты пуст")

    for name in REFERENCE_ITEMS:
        app.search_var.set(name)
        app._refresh_list()
        target = None
        for i, uid in enumerate(app.filtered_uuids):
            if app.loader.items[uid]["name"].lower() == name.lower():
                target = i
                break
        if target is None:
            failures.append(f"{name}: не найден в списке")
            continue
        app.listbox.selection_clear(0, "end")
        app.listbox.selection_set(target)
        app._on_select_item()
        for _ in range(25):
            app.update()
            time.sleep(0.01)
        viewer = app.viewer3d
        parts = getattr(viewer, "_parts", [])
        tex_parts = sum(1 for p in parts if p.get("tex") is not None)
        tris = getattr(viewer, "_mesh_tris", 0)
        ok = bool(parts) and tris > 0
        print(f"  {name:28s} частей={len(parts):2d} текстурных={tex_parts:2d} трис={tris}")
        if not ok:
            failures.append(f"{name}: не отрендерился")
        if getattr(viewer, "_last_pil", None) is not None:
            safe = "".join(ch if ch.isalnum() else "_" for ch in name)
            viewer._last_pil.save(out_dir / f"{safe}.png")

    app.destroy()

    if failures:
        print("ПРОВАЛ:")
        for f in failures:
            print("  -", f)
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(run_smoke())
