import math
import tkinter as tk
from pathlib import Path


class Simple3DViewer(tk.Canvas):
    """Интерактивное 3D-окно на tkinter.Canvas (вращение ЛКМ, зум колёсиком)."""

    def __init__(self, parent, width=280, height=230, **kwargs):
        super().__init__(
            parent,
            width=width,
            height=height,
            bg="#1e1e24",
            highlightthickness=1,
            highlightbackground="#444",
            **kwargs,
        )
        self.vertices = []
        self.faces = []
        self.base_color = "#DF7F01"
        self.yaw = 0.65
        self.pitch = 0.45
        self.zoom = 1.0
        self._last_x = 0
        self._last_y = 0
        self.title_text = "3D View"

        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Button-4>", lambda e: self._zoom_step(1.1))
        self.bind("<Button-5>", lambda e: self._zoom_step(0.9))
        self.bind("<Configure>", lambda e: self.render())

    def _on_press(self, event):
        self._last_x, self._last_y = event.x, event.y

    def _on_drag(self, event):
        dx = event.x - self._last_x
        dy = event.y - self._last_y
        self._last_x, self._last_y = event.x, event.y
        self.yaw += dx * 0.015
        self.pitch = max(-1.45, min(1.45, self.pitch + dy * 0.015))
        self.render()

    def _on_wheel(self, event):
        self._zoom_step(1.1 if event.delta > 0 else 0.9)

    def _zoom_step(self, factor):
        self.zoom = max(0.3, min(4.0, self.zoom * factor))
        self.render()

    def set_box(self, sx=1.0, sy=1.0, sz=1.0, color="#DF7F01", label="Box"):
        hx, hy, hz = sx / 2.0, sy / 2.0, sz / 2.0
        self.vertices = [
            (-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
            (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz),
        ]
        self.faces = [
            (0, 1, 2, 3), (4, 5, 6, 7),
            (0, 1, 5, 4), (2, 3, 7, 6),
            (1, 2, 6, 5), (0, 3, 7, 4),
        ]
        self.base_color = color
        self.title_text = f"{label} ({sx:g}x{sy:g}x{sz:g})"
        self.zoom = 1.0
        self.render()

    def set_cylinder(self, radius=0.5, height=1.0, segments=14, color="#DF7F01", label="Cylinder"):
        verts = []
        faces = []
        hh = height / 2.0
        for i in range(segments):
            a = 2 * math.pi * i / segments
            verts.append((radius * math.cos(a), -hh, radius * math.sin(a)))
        for i in range(segments):
            a = 2 * math.pi * i / segments
            verts.append((radius * math.cos(a), hh, radius * math.sin(a)))
        for i in range(segments):
            ni = (i + 1) % segments
            faces.append((i, ni, ni + segments, i + segments))
        faces.append(tuple(range(segments)))
        faces.append(tuple(range(segments, 2 * segments)))
        self.vertices = verts
        self.faces = faces
        self.base_color = color
        self.title_text = label
        self.zoom = 1.0
        self.render()

    def set_obj_mesh(self, obj_path: Path, color="#DF7F01", label="OBJ Mesh"):
        verts, faces = _parse_obj_geometry(obj_path)

        if not verts or not faces:
            return False

        xs = [v[0] for v in verts]
        ys = [v[1] for v in verts]
        zs = [v[2] for v in verts]
        cx, cy, cz = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2
        scale = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 0.001)
        self.vertices = [((x - cx) / scale * 2.0, (y - cy) / scale * 2.0, (z - cz) / scale * 2.0) for x, y, z in verts]
        self.faces = faces[:600]
        self.base_color = color
        self.title_text = f"{label} (3D .obj)"
        self.zoom = 1.0
        self.render()
        return True

    def _shade_color(self, hex_color: str, intensity: float) -> str:
        c = hex_color.lstrip("#")
        if len(c) != 6:
            c = "DF7F01"
        r = max(0, min(255, int(int(c[0:2], 16) * intensity)))
        g = max(0, min(255, int(int(c[2:4], 16) * intensity)))
        b = max(0, min(255, int(int(c[4:6], 16) * intensity)))
        return f"#{r:02x}{g:02x}{b:02x}"

    def render(self):
        self.delete("all")
        w = self.winfo_width() or 280
        h = self.winfo_height() or 230
        if not self.vertices:
            self.create_text(w / 2, h / 2, text="Выберите деталь\nдля 3D-превью", fill="#888", justify="center")
            return

        cy, sy = math.cos(self.yaw), math.sin(self.yaw)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)

        max_r = max((math.sqrt(x * x + y * y + z * z) for x, y, z in self.vertices), default=1.0) or 1.0
        scale = min(w, h) * 0.36 * self.zoom / max_r

        projected = []
        transformed = []
        for x, y, z in self.vertices:
            x1 = x * cy - z * sy
            z1 = x * sy + z * cy
            y2 = y * cp - z1 * sp
            z2 = y * sp + z1 * cp
            transformed.append((x1, y2, z2))
            persp = 4.0 / (4.0 + z2 / max_r)
            px = w / 2 + x1 * scale * persp
            py = h / 2 - y2 * scale * persp
            projected.append((px, py))

        draw_list = []
        for face in self.faces:
            if any(i >= len(transformed) or i < 0 for i in face):
                continue
            avg_z = sum(transformed[i][2] for i in face) / len(face)
            p0, p1, p2 = transformed[face[0]], transformed[face[1]], transformed[face[2]]
            ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            nlen = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            light = abs((nx * 0.4 + ny * 0.7 - nz * 0.6) / nlen)
            intensity = 0.35 + 0.65 * light
            draw_list.append((avg_z, face, intensity))

        draw_list.sort(key=lambda item: item[0], reverse=True)
        for _, face, intensity in draw_list:
            pts = []
            for i in face:
                pts.extend(projected[i])
            fill = self._shade_color(self.base_color, intensity)
            self.create_polygon(pts, fill=fill, outline="#111111", width=1)

        self.create_text(8, 8, anchor="nw", text=f"[CPU] {self.title_text}", fill="#cccccc", font=("TkDefaultFont", 8))
        self.create_text(8, h - 8, anchor="sw", text="ЛКМ: вращать | Колесо: зум", fill="#777777", font=("TkDefaultFont", 8))


