import array
import math
import struct
import tkinter as tk
from pathlib import Path
from PIL import Image, ImageTk

from .geometry import (_m4_mul, _m4_perspective, _m4_rot_x, _m4_rot_y, _m4_scale,
                      _parse_fbx_submeshes, _parse_obj_geometry, _triangulate)
from .utils import LANCZOS_FILTER
from .viewer_canvas import Simple3DViewer


def _flat_axis(verts):
    """Ось, перпендикулярная плоской стороне (для разворота к камере), или None."""
    if not verts:
        return None
    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    ext = (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
    thin = min(range(3), key=lambda i: ext[i])
    if ext[thin] > 0.55 * max(ext) or ext[thin] <= 1e-6:
        return None
    return thin if thin != 2 else None


def _apply_flat_axis(items, axis):
    if axis is None:
        return items
    if axis == 1:
        return [(v[0], -v[2], v[1]) for v in items]
    return [(v[2], v[1], -v[0]) for v in items]


def _orient_flat_side(verts, corner_normals):
    """Плоские детали (диски, панели) разворачивает лицом к камере, как в иконках."""
    axis = _flat_axis(verts)
    if axis is None:
        return verts, corner_normals
    verts = _apply_flat_axis(verts, axis)
    if corner_normals:
        corner_normals = [
            tuple(_apply_flat_axis(list(face_normals), axis))
            for face_normals in corner_normals
        ]
    return verts, corner_normals


class GL3DViewer(tk.Canvas):
    """3D-превью на GPU (moderngl): перспектива, z-буфер, освещение, сетка пола."""

    MESH_SHADER_SRC = {
        "vertex_shader": """
            #version 330
            in vec3 in_pos;
            in vec3 in_normal;
            in vec2 in_uv;
            uniform mat4 mvp;
            uniform mat4 model;
            out vec3 v_normal;
            out vec3 v_world;
            out vec2 v_uv;
            void main() {
                vec4 w = model * vec4(in_pos, 1.0);
                v_world = w.xyz;
                v_normal = mat3(model) * in_normal;
                v_uv = in_uv;
                gl_Position = mvp * vec4(in_pos, 1.0);
            }
        """,
        "fragment_shader": """
            #version 330
            in vec3 v_normal;
            in vec3 v_world;
            in vec2 v_uv;
            uniform vec3 u_color;
            uniform vec3 u_cam;
            uniform sampler2D u_tex;
            uniform float u_use_tex;
            uniform vec2 u_uv_offset;
            uniform float u_alpha_mode;   // 0 = opaque, 1 = cutout, 2 = blend glass
            uniform float u_alpha_const;
            out vec4 f_color;
            void main() {
                vec2 uv = vec2(v_uv.x, 1.0 - v_uv.y) + u_uv_offset;
                vec4 tc = texture(u_tex, uv);
                if (u_use_tex > 0.5 && u_alpha_mode > 0.5 && u_alpha_mode < 1.5 && tc.a < 0.5) discard;
                vec3 base = mix(u_color, tc.rgb, tc.a * u_use_tex);
                vec3 N = normalize(v_normal);
                vec3 V = normalize(u_cam - v_world);
                vec3 L1 = normalize(vec3(0.45, 0.85, 0.55));
                vec3 L2 = normalize(vec3(-0.6, -0.2, 0.35));
                float d1 = max(dot(N, L1), 0.0);
                float d2 = max(dot(N, L2), 0.0);
                float rim = pow(1.0 - max(dot(N, V), 0.0), 3.0) * 0.20;
                float spec = pow(max(dot(N, normalize(L1 + V)), 0.0), 48.0) * 0.15;
                vec3 col = base * (0.45 + 0.65 * d1 + 0.30 * d2) + rim + spec;
                if (u_alpha_mode > 1.5) {
                    col += rim * 1.1 + spec * 1.2 + base * 0.25;
                }
                float out_a = 1.0;
                if (u_use_tex > 0.5 && u_alpha_mode > 1.5) {
                    out_a = (u_alpha_mode > 2.5) ? clamp(tc.a, 0.0, 1.0) : u_alpha_const;
                }
                f_color = vec4(col, out_a);
            }
        """,
    }

    GRID_SHADER_SRC = {
        "vertex_shader": """
            #version 330
            in vec3 in_pos;
            uniform mat4 mvp;
            out float v_d;
            void main() {
                v_d = length(in_pos.xz);
                gl_Position = mvp * vec4(in_pos, 1.0);
            }
        """,
        "fragment_shader": """
            #version 330
            in float v_d;
            uniform vec4 u_gcol;
            out vec4 f_color;
            void main() {
                float a = u_gcol.a * (1.0 - smoothstep(0.8, 1.9, v_d));
                f_color = vec4(u_gcol.rgb, a);
            }
        """,
    }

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
        self.ctx = None
        self._mgl = None
        self.gl_failed = False
        self.yaw = 0.65
        self.pitch = 0.45
        self.zoom = 1.0
        self._last_x = 0
        self._last_y = 0
        self.title_text = "3D View"
        self._mesh_vao = None
        self._mesh_vbo = None
        self._mesh_tris = 0
        self._parts = []
        self._center = (0.0, 0.0, 0.0)
        self._inv_radius = 1.0
        self._color = (0.875, 0.498, 0.0)
        self._fbo = None
        self._fbw = 0
        self._fbh = 0
        self._photo = None
        self._last_pil = None
        self._use_tex = 0.0
        self._texture = None
        self._fbx_cache = {}
        self._tex_cache = {}

        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Button-4>", lambda e: self._zoom_step(1.1))
        self.bind("<Button-5>", lambda e: self._zoom_step(0.9))
        self.bind("<Configure>", lambda e: self.render())

        self._init_gl()

    def _init_gl(self):
        try:
            import moderngl
        except ImportError:
            self.gl_failed = True
            return
        try:
            self._mgl = moderngl
            try:
                self.ctx = moderngl.create_standalone_context(backend="egl")
            except Exception:
                self.ctx = moderngl.create_standalone_context()
            self._prog_mesh = self.ctx.program(**self.MESH_SHADER_SRC)
            self._prog_grid = self.ctx.program(**self.GRID_SHADER_SRC)
            self._prog_mesh["u_tex"].value = 0
            self._prog_mesh["u_uv_offset"].value = (0.0, 0.0)
            self._prog_mesh["u_alpha_mode"].value = 0.0
            self._prog_mesh["u_alpha_const"].value = 1.0
            grid_lines = []
            gy = -1.06
            for i in range(-6, 7):
                t = i * 0.33
                grid_lines.extend((-2.0, gy, t, 2.0, gy, t))
                grid_lines.extend((t, gy, -2.0, t, gy, 2.0))
            vbo = self.ctx.buffer(struct.pack(f"<{len(grid_lines)}f", *grid_lines))
            self._grid_vao = self.ctx.simple_vertex_array(self._prog_grid, vbo, "in_pos")
        except Exception:
            self.gl_failed = True
            self.ctx = None

    def _on_press(self, event):
        self._last_x, self._last_y = event.x, event.y

    def _on_drag(self, event):
        dx = event.x - self._last_x
        dy = event.y - self._last_y
        self._last_x, self._last_y = event.x, event.y
        self.yaw += dx * 0.012
        self.pitch = max(-1.45, min(1.45, self.pitch + dy * 0.012))
        self.render()

    def _on_wheel(self, event):
        self._zoom_step(1.1 if event.delta > 0 else 0.9)

    def _zoom_step(self, factor):
        self.zoom = max(0.3, min(4.0, self.zoom * factor))
        self.render()

    def set_box(self, sx=1.0, sy=1.0, sz=1.0, color="#DF7F01", label="Box"):
        hx, hy, hz = sx / 2.0, sy / 2.0, sz / 2.0
        v = [
            (-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
            (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz),
        ]
        f = [
            (0, 1, 2, 3), (4, 5, 6, 7),
            (0, 1, 5, 4), (2, 3, 7, 6),
            (1, 2, 6, 5), (0, 3, 7, 4),
        ]
        self._set_mesh(v, f, color, f"{label} ({sx:g}x{sy:g}x{sz:g})")

    def set_cylinder(self, radius=0.5, height=1.0, segments=24, color="#DF7F01", label="Cylinder"):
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
        center_bottom = len(verts)
        verts.append((0.0, -hh, 0.0))
        center_top = len(verts)
        verts.append((0.0, hh, 0.0))
        for i in range(segments):
            ni = (i + 1) % segments
            faces.append((center_bottom, ni, i))
            faces.append((center_top, i + segments, ni + segments))
        self._set_mesh(verts, faces, color, label)

    def set_obj_mesh(self, obj_path: Path, color="#DF7F01", label="OBJ Mesh"):
        verts, faces = _parse_obj_geometry(obj_path)
        if not verts or not faces:
            return False
        self._set_mesh(verts, faces, color, f"{label} (3D .obj)")
        return True

    def set_box_textured(self, tex_path, tiling=1, sx=1.0, sy=1.0, sz=1.0, color="#DF7F01",
                         label="Block", alpha_mode=0):
        """Текстурированный куб (блоки SM: dif+tiling без меша)."""
        if self.ctx is None:
            return False
        tex = self._load_texture(tex_path)
        if tex is None:
            return False
        self._texture = tex
        t = float(tiling) if isinstance(tiling, (int, float)) and tiling else 1.0
        hx, hy, hz = sx / 2.0, sy / 2.0, sz / 2.0
        faces_def = [
            (((-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)), "front"),
            (((hx, -hy, -hz), (-hx, -hy, -hz), (-hx, hy, -hz), (hx, hy, -hz)), "back"),
            (((-hx, hy, hz), (hx, hy, hz), (hx, hy, -hz), (-hx, hy, -hz)), "top"),
            (((-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz), (-hx, -hy, hz)), "bottom"),
            (((hx, -hy, hz), (hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz)), "right"),
            (((-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz), (-hx, hy, -hz)), "left"),
        ]
        verts = []
        faces = []
        corner_uvs = []
        span = 2.0
        for quad, _side in faces_def:
            base = len(verts)
            verts.extend(quad)
            faces.append((base, base + 1, base + 2, base + 3))
            corner_uvs.append(((0.0, 0.0), (span, 0.0), (span, span), (0.0, span)))
        if int(alpha_mode) == 3 and not self._need_per_pixel_alpha(tex_path):
            alpha_mode = 0
        self._set_mesh(verts, faces, color, label, corner_uvs=corner_uvs, textured=True)
        if self._parts:
            self._parts[0]["alpha_mode"] = int(alpha_mode)
            self._parts[0]["alpha_const"] = 0.7 if int(alpha_mode) == 2 else 1.0
        return True

    def set_cylinder_textured(self, tex_path, radius=0.5, height=1.0, tiling=1,
                              segments=24, color="#DF7F01", label="Cylinder"):
        if self.ctx is None:
            return False
        tex = self._load_texture(tex_path)
        if tex is None:
            return False
        self._texture = tex
        t = float(tiling) if isinstance(tiling, (int, float)) and tiling else 1.0
        hh = height / 2.0
        verts, faces, corner_uvs = [], [], []
        for i in range(segments):
            a = 2 * math.pi * i / segments
            verts.append((radius * math.cos(a), -hh, radius * math.sin(a)))
            verts.append((radius * math.cos(a), hh, radius * math.sin(a)))
        span = 2.0
        for i in range(segments):
            ni = (i + 1) % segments
            b = (i * 2, ni * 2, ni * 2 + 1, i * 2 + 1)
            faces.append(b)
            u0, u1 = span * i / segments, span * (i + 1) / segments
            corner_uvs.append(((u0, 0.0), (u1, 0.0), (u1, span), (u0, span)))
        for sign in (-1, 1):
            center = len(verts)
            verts.append((0.0, sign * hh, 0.0))
            base = len(verts)
            for i in range(segments):
                a = 2 * math.pi * i / segments
                verts.append((radius * math.cos(a), sign * hh, radius * math.sin(a)))
            for i in range(segments):
                ni = (i + 1) % segments
                tri = (center, base + i, base + ni) if sign > 0 else (center, base + ni, base + i)
                faces.append(tri)
                corner_uvs.append(((0.5, 0.5),
                                   (0.5 + 0.5 * math.cos(2 * math.pi * i / segments),
                                    0.5 + 0.5 * math.sin(2 * math.pi * i / segments)),
                                   (0.5 + 0.5 * math.cos(2 * math.pi * ni / segments),
                                    0.5 + 0.5 * math.sin(2 * math.pi * ni / segments))))
        self._set_mesh(verts, faces, color, label, corner_uvs=corner_uvs, textured=True)
        return True

    def _set_mesh(self, verts, faces, color, label, corner_uvs=None, textured=False, corner_normals=None):
        self.title_text = label
        self.zoom = 1.0
        self._use_tex = 1.0 if textured else 0.0
        verts, corner_normals = _orient_flat_side(verts, corner_normals)
        c = str(color).lstrip("#")
        if len(c) != 6:
            c = "DF7F01"
        self._color = (
            int(c[0:2], 16) / 255.0,
            int(c[2:4], 16) / 255.0,
            int(c[4:6], 16) / 255.0,
        )
        sample = verts if len(verts) <= 50000 else verts[:: max(1, len(verts) // 50000)]
        xs = [v[0] for v in sample]
        ys = [v[1] for v in sample]
        zs = [v[2] for v in sample]
        self._center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2)
        max_r = max(
            math.sqrt((x - self._center[0]) ** 2 + (y - self._center[1]) ** 2 + (z - self._center[2]) ** 2)
            for x, y, z in sample
        ) or 1.0
        self._inv_radius = 1.0 / max_r

        if self.ctx is None:
            self.render()
            return
        self._release_parts()
        data = _triangulate(verts, faces, corner_uvs, corner_normals)
        self._mesh_tris = len(data) // 24
        if data:
            self._parts.append({
                "vbo": self.ctx.buffer(array.array("f", data).tobytes()),
                "vao": None,
                "tex": (self._texture if textured else None),
                "alpha_mode": 0,
                "uv_offset": (0.0, 0.0),
                "tris": len(data) // 24,
            })
            self._parts[-1]["vao"] = self.ctx.simple_vertex_array(
                self._prog_mesh, self._parts[-1]["vbo"], "in_pos", "in_normal", "in_uv")
        self.render()

    def _need_per_pixel_alpha(self, tex_path):
        """True, если в текстуре есть ненулевая альфа (иначе blend сделает её невидимой)."""
        try:
            alpha = Image.open(tex_path).convert("RGBA").getchannel("A")
            return alpha.getextrema()[1] > 8
        except Exception:
            return False

    def _load_texture(self, tex_path):
        if tex_path in self._tex_cache:
            return self._tex_cache[tex_path]
        try:
            img = Image.open(tex_path).convert("RGBA")
            tex = self.ctx.texture(img.size, 4, img.tobytes())
            tex.build_mipmaps()
            tex.filter = (self._mgl.LINEAR_MIPMAP_LINEAR, self._mgl.LINEAR_MIPMAP_LINEAR)
            try:
                tex.anisotropy = 8.0
            except Exception:
                pass
        except Exception:
            tex = None
        self._tex_cache[tex_path] = tex
        return tex

    def _release_parts(self):
        for part in self._parts:
            try:
                if part["vao"] is not None:
                    part["vao"].release()
                if part["vbo"] is not None:
                    part["vbo"].release()
            except Exception:
                pass
        self._parts = []

    def set_fbx_mesh(self, fbx_path: Path, texs, color="#DF7F01", label="FBX Mesh"):
        if self.ctx is None:
            return False
        key = str(fbx_path)
        if key not in self._fbx_cache:
            try:
                self._fbx_cache[key] = _parse_fbx_submeshes(fbx_path)
            except Exception:
                self._fbx_cache[key] = []
        parts = self._fbx_cache[key]
        if not parts:
            return False

        if isinstance(texs, dict):
            by_name = texs.get("by_name") or {}
            tex_list = texs.get("list") or []
            first_tex = texs.get("first")
            subs = texs.get("subs") or []
        else:
            by_name, tex_list, first_tex, subs = {}, [], texs, []

        def sub_for_part(i, part):
            mat = str(part.get("material") or "").lower()
            for sub in subs:
                if sub.get("key") and sub["key"] == mat:
                    return sub
            for sub in subs:
                if sub.get("key") and sub["key"] == str(part.get("name") or "").lower():
                    return sub
            if i < len(subs):
                return subs[i]
            return None

        def alpha_mode_of(sub):
            if not sub:
                return 0
            mat = str(sub.get("material") or "").lower()
            key = str(sub.get("key") or "").lower()
            if "glass" in mat or "glass" in key or "plastic" in key:
                return 2
            if "alpha" in mat:
                return 1
            return 0

        c = str(color).lstrip("#")
        if len(c) != 6:
            c = "DF7F01"
        self._color = (
            int(c[0:2], 16) / 255.0,
            int(c[2:4], 16) / 255.0,
            int(c[4:6], 16) / 255.0,
        )
        self.title_text = label
        self.zoom = 1.0
        all_raw = [v for part in parts for v in part["verts"]]
        axis = _flat_axis(all_raw)
        self._release_parts()
        total = 0
        for i, part in enumerate(parts):
            pverts = _apply_flat_axis(part["verts"], axis)
            pnorms = ([tuple(_apply_flat_axis(list(fn), axis)) for fn in part["norms"]]
                      if part.get("norms") else None)
            tex_path = None
            if part.get("uvs"):
                tex_path = by_name.get(str(part.get("material") or "").lower())
                if not tex_path:
                    tex_path = by_name.get(str(part["name"]).lower())
                if not tex_path and i < len(tex_list):
                    tex_path = tex_list[i]
                if not tex_path:
                    tex_path = first_tex
            tex = self._load_texture(tex_path) if tex_path else None
            sub = sub_for_part(i, part)
            uv_offset = (0.0, 0.0)
            if sub:
                uv0 = (sub.get("custom") or {}).get("uv0")
                if isinstance(uv0, dict):
                    try:
                        uv_offset = (float(uv0.get("u", 0.0)), -float(uv0.get("v", 0.0)))
                    except (TypeError, ValueError):
                        uv_offset = (0.0, 0.0)
            data = _triangulate(pverts, part["faces"], part["uvs"] or None, pnorms)
            if not data:
                continue
            vbo = self.ctx.buffer(array.array("f", data).tobytes())
            vao = self.ctx.simple_vertex_array(self._prog_mesh, vbo, "in_pos", "in_normal", "in_uv")
            self._parts.append({
                "vbo": vbo,
                "vao": vao,
                "tex": tex,
                "color": self._color,
                "alpha_mode": alpha_mode_of(sub),
                "alpha_const": 0.7 if alpha_mode_of(sub) == 2 else 1.0,
                "uv_offset": uv_offset,
                "tris": len(data) // 24,
            })
            total += len(data) // 24
        if not self._parts:
            return False
        self._mesh_tris = total

        oriented = _apply_flat_axis(all_raw, axis)
        sample = oriented if len(oriented) <= 50000 else oriented[:: max(1, len(oriented) // 50000)]
        xs = [v[0] for v in sample]
        ys = [v[1] for v in sample]
        zs = [v[2] for v in sample]
        self._center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2)
        max_r = max(
            math.sqrt((p[0] - self._center[0]) ** 2 + (p[1] - self._center[1]) ** 2 + (p[2] - self._center[2]) ** 2)
            for p in sample
        ) or 1.0
        self._inv_radius = 1.0 / max_r
        self.render()
        return True

    def _ensure_fbo(self, w, h):
        ss = 2
        fw, fh = max(2, w * ss), max(2, h * ss)
        if self._fbo is not None and (fw, fh) == (self._fbw, self._fbh):
            return
        if self._fbo is not None:
            self._fbo.color_attachments[0].release()
            self._fbo.depth_attachment.release()
            self._fbo.release()
        tex = self.ctx.texture((fw, fh), 4)
        depth = self.ctx.depth_renderbuffer((fw, fh))
        self._fbo = self.ctx.framebuffer([tex], depth)
        self._fbw, self._fbh = fw, fh

    def render(self):
        w = self.winfo_width() or 300
        h = self.winfo_height() or 230
        self.delete("all")
        if self.ctx is None or not self._parts:
            self.create_text(
                w / 2, h / 2, text="Выберите деталь\nдля 3D-превью", fill="#888", justify="center"
            )
            self._draw_overlays(w, h)
            return

        try:
            self._ensure_fbo(w, h)
            self._fbo.use()
            self.ctx.clear(0.118, 0.118, 0.141, 1.0)
            self.ctx.enable(self._mgl.DEPTH_TEST)

            dist = 3.3 / self.zoom
            proj = _m4_perspective(33.0, w / h, 0.1, 50.0)
            view = [
                1, 0, 0, 0,
                0, 1, 0, 0,
                0, 0, 1, 0,
                0, 0, -dist, 1,
            ]
            rot = _m4_mul(_m4_rot_x(self.pitch), _m4_rot_y(self.yaw))
            model = _m4_mul(_m4_scale(self._inv_radius), rot)
            cx, cy, cz = self._center
            neg = [-cx, -cy, -cz, 1.0]
            model[12] += neg[0] * model[0] + neg[1] * model[4] + neg[2] * model[8]
            model[13] += neg[0] * model[1] + neg[1] * model[5] + neg[2] * model[9]
            model[14] += neg[0] * model[2] + neg[1] * model[6] + neg[2] * model[10]
            mvp = _m4_mul(_m4_mul(proj, view), model)

            self._prog_grid["mvp"].write(struct.pack("<16f", *mvp))
            self._prog_grid["u_gcol"].value = (0.28, 0.30, 0.34, 0.55)
            self.ctx.enable(self._mgl.BLEND)
            self._grid_vao.render(self._mgl.LINES)
            self.ctx.disable(self._mgl.BLEND)

            self._prog_mesh["mvp"].write(struct.pack("<16f", *mvp))
            self._prog_mesh["model"].write(struct.pack("<16f", *model))
            self._prog_mesh["u_cam"].value = (0.0, 0.0, dist)
            if self._parts:
                def draw_part(part):
                    tex = part.get("tex")
                    use_tex = 1.0 if tex is not None else 0.0
                    self._prog_mesh["u_use_tex"].value = use_tex
                    self._prog_mesh["u_color"].value = part.get("color") or self._color
                    self._prog_mesh["u_uv_offset"].value = part.get("uv_offset") or (0.0, 0.0)
                    self._prog_mesh["u_alpha_mode"].value = float(part.get("alpha_mode") or 0)
                    self._prog_mesh["u_alpha_const"].value = float(part.get("alpha_const", 1.0))
                    if use_tex > 0.5:
                        tex.use(0)
                    part["vao"].render(self._mgl.TRIANGLES)

                opaque = [p for p in self._parts if (p.get("alpha_mode") or 0) < 2]
                blend = [p for p in self._parts if (p.get("alpha_mode") or 0) >= 2]
                for part in opaque:
                    draw_part(part)
                if blend:
                    self.ctx.enable(self._mgl.BLEND)
                    self.ctx.blend_func = (self._mgl.SRC_ALPHA, self._mgl.ONE_MINUS_SRC_ALPHA)
                    self.ctx.depth_mask = False
                    self.ctx.enable(self._mgl.CULL_FACE)
                    for part in blend:
                        draw_part(part)
                    self.ctx.disable(self._mgl.CULL_FACE)
                    self.ctx.depth_mask = True
                    self.ctx.disable(self._mgl.BLEND)

            data = self._fbo.read(components=3, alignment=1)
            img = Image.frombytes("RGB", (self._fbw, self._fbh), data)
            img = img.transpose(Image.FLIP_TOP_BOTTOM)
            if img.size != (w, h):
                img = img.resize((w, h), LANCZOS_FILTER)
            self._last_pil = img
            self._photo = ImageTk.PhotoImage(img)
        except Exception:
            self.create_text(w / 2, h / 2, text="GL-рендер недоступен", fill="#888")
            self._draw_overlays(w, h)
            return

        self.create_image(0, 0, anchor="nw", image=self._photo)
        self._draw_overlays(w, h)

    def _draw_overlays(self, w, h):
        self.create_text(8, 8, anchor="nw", text=f"[GPU] {self.title_text}", fill="#8fe888", font=("TkDefaultFont", 8))
        self.create_text(8, h - 8, anchor="sw", text="ЛКМ: вращать | Колесо: зум", fill="#777777", font=("TkDefaultFont", 8))


def make_3d_viewer(parent, width=280, height=230):
    """GPU-вьюер при наличии moderngl/EGL, иначе канвас-фолбэк."""
    try:
        viewer = GL3DViewer(parent, width=width, height=height)
        if not viewer.gl_failed:
            return viewer
    except Exception:
        pass
    return Simple3DViewer(parent, width=width, height=height)


