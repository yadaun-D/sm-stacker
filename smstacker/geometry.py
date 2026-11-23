import math
import struct
import zlib
from pathlib import Path


def _m4_mul(a, b):
    r = [0.0] * 16
    for i in range(4):
        for j in range(4):
            r[j * 4 + i] = sum(a[k * 4 + i] * b[j * 4 + k] for k in range(4))
    return r


def _m4_perspective(fov_deg, aspect, near, far):
    f = 1.0 / math.tan(math.radians(fov_deg) / 2.0)
    return [
        f / aspect, 0, 0, 0,
        0, f, 0, 0,
        0, 0, (far + near) / (near - far), -1,
        0, 0, 2 * far * near / (near - far), 0,
    ]


def _m4_rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return [1, 0, 0, 0, 0, c, s, 0, 0, -s, c, 0, 0, 0, 0, 1]


def _m4_rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return [c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1]


def _m4_scale(s):
    return [s, 0, 0, 0, 0, s, 0, 0, 0, 0, s, 0, 0, 0, 0, 1]


def _triangulate(verts, faces, corner_uvs=None, corner_normals=None):
    """Треугольники (fan): pos3+normal3+uv2 на вершину.

    corner_normals — авторские нормали FBX по углам полигонов (если есть) вместо плоских.
    """
    data = []
    for fi, face in enumerate(faces):
        idx = [i for i in face if 0 <= i < len(verts)]
        fuv = corner_uvs[fi] if corner_uvs and fi < len(corner_uvs) else None
        fnr = corner_normals[fi] if corner_normals and fi < len(corner_normals) else None
        for k in range(1, len(idx) - 1):
            a, b, c = verts[idx[0]], verts[idx[k]], verts[idx[k + 1]]
            if fnr and len(fnr) == len(face):
                tri_nr = (fnr[0], fnr[k], fnr[k + 1])
            else:
                ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
                vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
                nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                nlen = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                tri_nr = ((nx / nlen, ny / nlen, nz / nlen),) * 3
            tri_uv = (fuv[0], fuv[k], fuv[k + 1]) if fuv and len(fuv) == len(face) else ((0.0, 0.0),) * 3
            tri = (idx[0], idx[k], idx[k + 1])
            for j in range(3):
                v = verts[tri[j]]
                data.extend((v[0], v[1], v[2], tri_nr[j][0], tri_nr[j][1], tri_nr[j][2], tri_uv[j][0], tri_uv[j][1]))
    return data


def _fbx_nodes(data, pos, end, wide=False):
    """Итератор нод бинарного FBX 7.x."""
    fmt = "<QQQ" if wide else "<III"
    hsize = 25 if wide else 13
    while pos + hsize <= end:
        end_off, nprops, plen = struct.unpack_from(fmt, data, pos)
        if end_off == 0 and nprops == 0 and plen == 0:
            return
        nlen = data[pos + hsize - 1]
        name = data[pos + hsize:pos + hsize + nlen].decode("ascii", "replace")
        p = pos + hsize + nlen
        props = []
        for _ in range(nprops):
            t = chr(data[p])
            p += 1
            if t == "Y":
                props.append(struct.unpack_from("<h", data, p)[0]); p += 2
            elif t == "C":
                props.append(data[p] != 0); p += 1
            elif t == "I":
                props.append(struct.unpack_from("<i", data, p)[0]); p += 4
            elif t == "F":
                props.append(struct.unpack_from("<f", data, p)[0]); p += 4
            elif t == "D":
                props.append(struct.unpack_from("<d", data, p)[0]); p += 8
            elif t == "L":
                props.append(struct.unpack_from("<q", data, p)[0]); p += 8
            elif t in "fdlib":
                n, enc, blen = struct.unpack_from("<III", data, p)
                p += 12
                payload = data[p:p + blen]
                p += blen
                if enc == 1:
                    payload = zlib.decompress(payload)
                afmt = {"f": "f", "d": "d", "l": "q", "i": "i", "b": "B"}[t]
                props.append(struct.unpack_from(f"<{n}{afmt}", payload))
            elif t in "SR":
                n = struct.unpack_from("<I", data, p)[0]
                p += 4
                props.append(data[p:p + n]); p += n
        yield name, props, p, end_off
        pos = end_off


ASSIMP_GAME_FLAGS = 0x1000 | 0x800 | 0x20 | 0x8 | 0x1 | 0x600000


def _ensure_distutils_shim():
    """Python 3.12+ удалил distutils, а pyassimp его импортирует (anaconda-детект)."""
    import sys
    import types
    try:
        import distutils.sysconfig  # noqa: F401
        return
    except Exception:
        pass
    try:
        import sysconfig

        pkg = types.ModuleType("distutils")
        cfg = types.ModuleType("distutils.sysconfig")
        cfg.get_python_lib = lambda *args, **kwargs: sysconfig.get_paths().get("purelib", sys.prefix)
        pkg.sysconfig = cfg
        sys.modules.setdefault("distutils", pkg)
        sys.modules["distutils.sysconfig"] = cfg
    except Exception:
        pass


def _ensure_assimp_search_path():
    """Добавляет папку приложения в путь поиска libassimp (для собранных билдов)."""
    import os
    import sys
    try:
        base = os.path.dirname(os.path.abspath(sys.argv[0]))
        if not (base and os.path.isdir(base)):
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        candidates = [base, os.path.join(base, "lib"), os.getcwd()]
        sep = os.pathsep
        if os.name == "nt":
            cur = os.environ.get("PATH", "")
            have = cur.split(sep) if cur else []
            extra = [d for d in candidates if d and os.path.isdir(d) and d not in have]
            if extra:
                os.environ["PATH"] = sep.join(extra + have)
        else:
            cur = os.environ.get("LD_LIBRARY_PATH", "")
            have = cur.split(":") if cur else []
            extra = [d for d in candidates if d and d not in have]
            if extra:
                os.environ["LD_LIBRARY_PATH"] = ":".join(extra + have)
    except Exception:
        pass


def _parse_fbx_submeshes(fbx_path: Path):
    """Самеши FBX через libassimp: [{'name','verts','faces','uvs','norms'}, ...]."""
    _ensure_distutils_shim()
    _ensure_assimp_search_path()
    try:
        import pyassimp
    except Exception:
        if os.environ.get("SM_DEBUG"):
            import traceback
            traceback.print_exc()
        return []
    try:
        with pyassimp.load(str(fbx_path), processing=ASSIMP_GAME_FLAGS) as scene:
            parts = []
            total_faces = 0
            for mi, mesh_ref in enumerate(scene.meshes):
                m = mesh_ref.contents
                try:
                    name = m.mName.data.decode("utf-8", "replace") if m.mName.data else ""
                except Exception:
                    name = ""
                if not name:
                    name = "part%d" % mi
                mat_name = ""
                try:
                    mi_idx = int(m.mMaterialIndex)
                    if 0 <= mi_idx < len(scene.materials):
                        mat = scene.materials[mi_idx].contents if hasattr(scene.materials[mi_idx], "contents") else scene.materials[mi_idx]
                        for pi_ in range(mat.mNumProperties):
                            prop_ref = mat.mProperties[pi_]
                            prop = prop_ref.contents if hasattr(prop_ref, "contents") else prop_ref
                            try:
                                key = prop.mKey.data.decode(errors="replace")
                            except Exception:
                                continue
                            if key == "?mat.name":
                                raw = bytes(prop.mData[:prop.mDataLength])
                                if len(raw) >= 4:
                                    slen = int.from_bytes(raw[:4], "little")
                                    mat_name = raw[4:4 + slen].split(b"\0")[0].decode("utf-8", "replace")
                                break
                except Exception:
                    mat_name = ""
                nv = m.mNumVertices
                verts = [(m.mVertices[i].x, m.mVertices[i].y, m.mVertices[i].z) for i in range(nv)]
                tex = m.mTextureCoords[0] if len(m.mTextureCoords) and m.mTextureCoords[0] else None
                nrm = m.mNormals if m.mNormals else None
                faces, uvs, norms = [], [], []
                for fi in range(m.mNumFaces):
                    f = m.mFaces[fi]
                    idx = [f.mIndices[j] for j in range(f.mNumIndices)]
                    if len(idx) < 3:
                        continue
                    faces.append(tuple(idx))
                    if tex:
                        uvs.append(tuple((tex[i].x, tex[i].y) for i in idx))
                    if nrm:
                        norms.append(tuple((nrm[i].x, nrm[i].y, nrm[i].z) for i in idx))
                total_faces += len(faces)
                parts.append({
                    "name": name,
                    "material": mat_name,
                    "verts": verts,
                    "faces": faces,
                    "uvs": uvs,
                    "norms": norms,
                })
            if total_faces > 50000 and len(parts) == 1:
                part = parts[0]
                keep = list(range(0, len(part["faces"]), (total_faces + 49999) // 50000))
                part["faces"] = [part["faces"][i] for i in keep]
                if part["uvs"]:
                    part["uvs"] = [part["uvs"][i] for i in keep]
                if part["norms"]:
                    part["norms"] = [part["norms"][i] for i in keep]
            return [p for p in parts if p["faces"]]
    except Exception:
        if os.environ.get("SM_DEBUG"):
            import traceback
            traceback.print_exc()
        return []


def _parse_fbx_mesh_assimp(fbx_path: Path):
    """Загрузка через libassimp с флагами движка (точные UV как в игре). Все меши сливаются."""
    try:
        import pyassimp
    except ImportError:
        return [], [], [], None
    try:
        with pyassimp.load(str(fbx_path), processing=ASSIMP_GAME_FLAGS) as scene:
            if not scene.meshes:
                return [], [], [], None
            verts, faces, uvs, norms = [], [], [], []
            any_uv = any_norm = False
            for mesh_ref in scene.meshes:
                m = mesh_ref.contents
                base = len(verts)
                nv = m.mNumVertices
                verts.extend((m.mVertices[i].x, m.mVertices[i].y, m.mVertices[i].z) for i in range(nv))
                tex = m.mTextureCoords[0] if len(m.mTextureCoords) and m.mTextureCoords[0] else None
                nrm = m.mNormals if m.mNormals else None
                if tex:
                    any_uv = True
                if nrm:
                    any_norm = True
                for fi in range(m.mNumFaces):
                    f = m.mFaces[fi]
                    idx = [base + f.mIndices[j] for j in range(f.mNumIndices)]
                    if len(idx) < 3:
                        continue
                    faces.append(tuple(idx))
                    if tex:
                        uvs.append(tuple((tex[i - base].x, tex[i - base].y) for i in idx))
                    if nrm:
                        norms.append(tuple((nrm[i - base].x, nrm[i - base].y, nrm[i - base].z) for i in idx))
            if not any_uv:
                uvs = []
            if not any_norm:
                norms = []
            if len(faces) > 50000:
                step = (len(faces) + 49999) // 50000
                keep = list(range(0, len(faces), step))
                faces = [faces[i] for i in keep]
                if uvs:
                    uvs = [uvs[i] for i in keep]
                if norms:
                    norms = [norms[i] for i in keep]
            return verts, faces, uvs, (norms if norms else None)
    except Exception:
        return [], [], [], None


def _parse_fbx_mesh(fbx_path: Path):
    """FBX: сначала libassimp с флагами движка (точные UV), ручной парсер — фолбэк."""
    tuned = _parse_fbx_mesh_assimp(fbx_path)
    if tuned[0] and tuned[1]:
        return tuned
    try:
        data = Path(fbx_path).read_bytes()
    except Exception:
        return [], [], [], None
    if data[:20] != b"Kaydara FBX Binary  ":
        return [], [], [], None
    version = struct.unpack_from("<I", data, 23)[0]
    wide = version >= 7500
    start = 27 + (16 if wide else 0)

    verts_arr = None
    pvi = None
    uv_arr = None
    uv_idx = None
    norm_arr = None
    norm_idx = None
    for name, props, pstart, eoff in _fbx_nodes(data, start, len(data), wide):
        if name != "Objects":
            continue
        for cn, cp, cps, ceo in _fbx_nodes(data, pstart, eoff, wide):
            if cn != "Geometry":
                continue
            for sn, sp, sps, seo in _fbx_nodes(data, cps, ceo, wide):
                if sn == "Vertices" and isinstance(sp[0], tuple):
                    verts_arr = sp[0]
                elif sn == "PolygonVertexIndex" and isinstance(sp[0], tuple):
                    pvi = sp[0]
                elif sn == "LayerElementUV":
                    # только ПЕРВЫЙ UV-слой (UV0 = диффузный); второй — lightmap/детали
                    if uv_arr is not None:
                        continue
                    for un, up, _, _ in _fbx_nodes(data, sps, seo, wide):
                        if un in ("UV", "UVDouble") and up and isinstance(up[0], tuple):
                            uv_arr = up[0]
                        elif un == "UVIndex" and up and isinstance(up[0], tuple):
                            uv_idx = up[0]
                elif sn == "LayerElementNormal":
                    if norm_arr is not None:
                        continue
                    for un, up, _, _ in _fbx_nodes(data, sps, seo, wide):
                        if un == "Normals" and up and isinstance(up[0], tuple):
                            norm_arr = up[0]
                        elif un == "NormalsIndex" and up and isinstance(up[0], tuple):
                            norm_idx = up[0]
    if not verts_arr or not pvi:
        return [], [], [], None

    verts = [(verts_arr[i], verts_arr[i + 1], verts_arr[i + 2]) for i in range(0, len(verts_arr), 3)]
    faces = []
    uvs = []
    norms = []
    poly = []
    for v in pvi:
        if v < 0:
            poly.append(~v)
            faces.append(tuple(poly))
            if uv_arr:
                if uv_idx:
                    uvs.append(tuple((uv_arr[2 * uv_idx[c]], uv_arr[2 * uv_idx[c] + 1]) for c in poly))
                else:
                    uvs.append(tuple((uv_arr[2 * c], uv_arr[2 * c + 1]) for c in poly))
            if norm_arr and len(norm_arr) >= 3 * len(pvi):
                if norm_idx:
                    norms.append(tuple((norm_arr[3 * norm_idx[c]], norm_arr[3 * norm_idx[c] + 1], norm_arr[3 * norm_idx[c] + 2]) for c in poly))
                else:
                    norms.append(tuple((norm_arr[3 * c], norm_arr[3 * c + 1], norm_arr[3 * c + 2]) for c in poly))
            poly = []
        else:
            poly.append(v)
    return verts, faces, uvs, (norms if norms else None)


def _face_normal(a, b, c):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
    if nlen < 1e-12:
        return None
    return (nx / nlen, ny / nlen, nz / nlen)


def _dist_to_line(pa, pb, p):
    ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
    vx, vy, vz = p[0] - pa[0], p[1] - pa[1], p[2] - pa[2]
    cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    return math.sqrt(cx * cx + cy * cy + cz * cz) / (math.sqrt(ux * ux + uy * uy + uz * uz) or 1.0)


def _quickhull3d(pts, eps=1e-6):
    """Выпуклая оболочка облака точек: список треугольников (индексы)."""
    uniq = {}
    for i, p in enumerate(pts):
        uniq.setdefault((round(p[0], 6), round(p[1], 6), round(p[2], 6)), i)
    ids = sorted(uniq.values())
    if len(ids) < 4:
        return []

    a = min(ids, key=lambda i: pts[i][0])
    b = max(ids, key=lambda i: pts[i][0])
    if math.dist(pts[a], pts[b]) < eps:
        a = min(ids, key=lambda i: pts[i][1])
        b = max(ids, key=lambda i: pts[i][1])
    if math.dist(pts[a], pts[b]) < eps:
        return []
    c = max(ids, key=lambda i: _dist_to_line(pts[a], pts[b], pts[i]))
    if _dist_to_line(pts[a], pts[b], pts[c]) < eps:
        return []

    def plane_dist(i):
        n = _face_normal(pts[a], pts[b], pts[c])
        if n is None:
            return 0.0
        p = pts[i]
        f = pts[a]
        return (p[0] - f[0]) * n[0] + (p[1] - f[1]) * n[1] + (p[2] - f[2]) * n[2]

    d = max(ids, key=lambda i: abs(plane_dist(i)))
    if abs(plane_dist(d)) < eps or len({a, b, c, d}) < 4:
        return []

    g = tuple(
        (pts[a][k] + pts[b][k] + pts[c][k] + pts[d][k]) / 4.0 for k in range(3)
    )

    faces = []
    alive = []

    def add_face(ia, ib, ic):
        nrm = _face_normal(pts[ia], pts[ib], pts[ic])
        if nrm is None:
            return None
        fc = tuple(
            (pts[ia][k] + pts[ib][k] + pts[ic][k]) / 3.0 for k in range(3)
        )
        out = (fc[0] - g[0]) * nrm[0] + (fc[1] - g[1]) * nrm[1] + (fc[2] - g[2]) * nrm[2]
        if out < 0:
            ib, ic = ic, ib
            nrm = (-nrm[0], -nrm[1], -nrm[2])
        faces.append([ia, ib, ic, nrm, []])
        alive.append(True)
        return len(faces) - 1

    add_face(a, b, c)
    add_face(a, c, d)
    add_face(a, d, b)
    add_face(b, d, c)

    initial = {a, b, c, d}
    for i in ids:
        if i in initial:
            continue
        for f in faces:
            p, n, f0 = pts[i], f[3], pts[f[0]]
            if (p[0] - f0[0]) * n[0] + (p[1] - f0[1]) * n[1] + (p[2] - f0[2]) * n[2] > eps:
                f[4].append(i)
                break

    for _ in range(len(ids) * 8 + 64):
        fid = next((j for j, ok in enumerate(alive) if ok and faces[j][4]), None)
        if fid is None:
            break
        f = faces[fid]
        n, f0 = f[3], pts[f[0]]
        apex = max(f[4], key=lambda i: (pts[i][0] - f0[0]) * n[0] + (pts[i][1] - f0[1]) * n[1] + (pts[i][2] - f0[2]) * n[2])
        p = pts[apex]

        visible = []
        for j, ok in enumerate(alive):
            if not ok:
                continue
            fj = faces[j]
            nj, f0j = fj[3], pts[fj[0]]
            if (p[0] - f0j[0]) * nj[0] + (p[1] - f0j[1]) * nj[1] + (p[2] - f0j[2]) * nj[2] > eps:
                visible.append(j)

        directed = set()
        for j in visible:
            ia, ib, ic, *_ = faces[j]
            directed.update({(ia, ib), (ib, ic), (ic, ia)})
        horizon = [(x, y) for (x, y) in directed if (y, x) not in directed]

        orphaned = []
        for j in visible:
            orphaned.extend(faces[j][4])
            alive[j] = False

        new_faces = []
        for ea, eb in horizon:
            nf = add_face(ea, eb, apex)
            if nf is not None:
                new_faces.append(nf)

        for i in orphaned:
            if i == apex:
                continue
            pi = pts[i]
            for nf in new_faces:
                fj = faces[nf]
                nj, f0j = fj[3], pts[fj[0]]
                if (pi[0] - f0j[0]) * nj[0] + (pi[1] - f0j[1]) * nj[1] + (pi[2] - f0j[2]) * nj[2] > eps:
                    fj[4].append(i)
                    break

    return [(f[0], f[1], f[2]) for j, ok in enumerate(alive) if ok for f in [faces[j]]]


def _parse_obj_geometry(obj_path: Path):
    """Читает .obj → (verts, faces). Для облаков точек без граней строит выпуклую оболочку."""
    verts = []
    faces = []
    try:
        for line in Path(obj_path).read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("v "):
                parts = line.split()
                if len(parts) >= 4:
                    verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith("f "):
                parts = line.split()[1:]
                idx = []
                for p in parts:
                    if p:
                        try:
                            idx.append(int(p.split("/")[0]) - 1)
                        except ValueError:
                            idx = []
                            break
                if len(idx) >= 3:
                    faces.append(tuple(idx))
    except Exception:
        return [], []

    if not faces and len(verts) >= 4:
        faces = _quickhull3d(verts)
    return verts, faces


