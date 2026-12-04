"""
Build the About section's 3D workspace in Blender and export it for the site.

Run inside Blender (Text Editor or Blender MCP):

    p = r"I:/Self projects with AI/Portfolio/ZIP/Portfolio-Website/scripts/build-about-workspace.py"
    ns = {"__file__": p}; exec(compile(open(p).read(), p, "exec"), ns)
    ns["build"]()          # whole model; build(upto=N) stops after step N
    ns["export"]()         # -> assets/models-src/about-workspace.glb
    # then, in the repo: node scripts/optimize-models.mjs about-workspace
    #                    (-> public/models/about-workspace.glb, the file the site loads)

Everything is built in its own scene, "AboutWorkspace". A rebuild wipes and
recreates only that scene's two collections, so other scenes in the file are
never touched.

Why it is structured the way it is
----------------------------------
The site recolours the glow at runtime, so every emissive part shares ONE
material, MAT_Accent_Emissive, and no texture carries accent colour.

The site also lifts platforms on hover and floats the whole model, so each
PLT_* / CUBE_Core / PANEL_* / TOWER_* is a separate object whose origin is the
centre of its bottom face, and whatever sits on a platform is parented to it.
Geometry is built in world space, then each object's origin is moved to its
bounding-box bottom centre; rotation and scale stay identity throughout.

Front of the model faces Blender -Y (glTF +Z after the +Y-up conversion).

The monitor UI comes from assets/about-workspace/screen-ui.png, drawn by
scripts/make-about-screen.py because PIL is not available inside Blender.
"""

import bpy
import bmesh
import json
import math
import os
from mathutils import Euler, Matrix, Vector

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCREEN_PNG = os.path.join(REPO, "assets", "about-workspace", "screen-ui.png")
SCREEN_JSON = os.path.join(REPO, "assets", "about-workspace", "screen-ui.json")
GLB_OUT = os.path.join(REPO, "assets", "models-src", "about-workspace.glb")
FONT_PATH = r"C:\Windows\Fonts\bahnschrift.ttf"

SCENE_NAME = "AboutWorkspace"
ROOT_NAME = "AboutWorkspace"
MODEL_COLL = "AboutWorkspace_Model"
PREVIEW_COLL = "AboutWorkspace_Preview"

# Material slot order shared by every builder; unused slots are dropped.
BODY, RECESS, ACCENT, LABEL, GLASS, SCREEN = range(6)
MAT_NAMES = ["MAT_Body", "MAT_Body_Recess", "MAT_Accent_Emissive",
             "MAT_Label", "MAT_Glass", "MAT_Screen"]

# Heights (metres). The footprint is 4 x 4, centred on the origin.
Z0 = 0.06            # top of the recessed plinth everything stands on
DESK_Z0 = 1.16       # underside of PLT_Desk (top of its static pedestal)
DZ = 1.42            # top of PLT_Desk
DZT = DZ + 0.34      # desk surface


# ---------------------------------------------------------------- utilities

def hex_rgba(h, a=1.0):
    """'#RRGGBB' (sRGB) -> linear RGBA, as Blender's colour picker stores it."""
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return (*lin, a)


def sock(node, ident):
    return next(s for s in node.inputs if s.identifier == ident)


def enum_ids(struct, prop):
    return [i.identifier for i in struct.bl_rna.properties[prop].enum_items]


# ---------------------------------------------------------------- scene setup

def get_scene():
    sc = bpy.data.scenes.get(SCENE_NAME) or bpy.data.scenes.new(SCENE_NAME)
    win = bpy.context.window
    if win is not None and win.scene != sc:
        win.scene = sc
    return sc


def get_coll(sc, name):
    c = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if c.name not in sc.collection.children:
        sc.collection.children.link(c)
    return c


def make_material(name, base, metallic=0.0, rough=0.5, emit=None, strength=0.0,
                  alpha=1.0, blended=False, cull=False):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if mat.node_tree is None:
        try:
            mat.use_nodes = True
        except AttributeError:
            pass
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (-300, 0)
    nt.links.new(bsdf.outputs[0], out.inputs[0])
    sock(bsdf, "Base Color").default_value = base
    sock(bsdf, "Metallic").default_value = metallic
    sock(bsdf, "Roughness").default_value = rough
    sock(bsdf, "Alpha").default_value = alpha
    sock(bsdf, "Emission Color").default_value = emit or (0, 0, 0, 1)
    sock(bsdf, "Emission Strength").default_value = strength
    mat.diffuse_color = (base[0], base[1], base[2], alpha)
    mat.use_backface_culling = cull
    methods = enum_ids(mat, "surface_render_method")
    want = "BLENDED" if blended else "DITHERED"
    if want in methods:
        mat.surface_render_method = want
    if blended and "BLEND" in enum_ids(mat, "blend_method"):
        mat.blend_method = "BLEND"
    return mat


def make_materials():
    body = make_material("MAT_Body", hex_rgba("#17191E"), metallic=0.55, rough=0.45)
    recess = make_material("MAT_Body_Recess", hex_rgba("#0D0F12"), metallic=0.55, rough=0.6)
    accent = make_material("MAT_Accent_Emissive", (0, 0, 0, 1), rough=0.4,
                           emit=hex_rgba("#CC182C"), strength=4.0)
    label = make_material("MAT_Label", hex_rgba("#C2CAD0"), rough=0.5,
                          emit=hex_rgba("#C2CAD0"), strength=0.3, cull=True)
    glass = make_material("MAT_Glass", hex_rgba("#C9D2DC"), rough=0.1, alpha=0.12, blended=True)
    # emission is replaced by screen-ui.png in hook_screen_texture()
    screen = make_material("MAT_Screen", (0, 0, 0, 1), rough=0.3,
                           emit=hex_rgba("#0D131B"), strength=1.2)
    return [body, recess, accent, label, glass, screen]


def hook_screen_texture(mat):
    """Feed screen-ui.png into MAT_Screen's emission (Base Color stays black)."""
    if not os.path.exists(SCREEN_PNG):
        return False
    img = bpy.data.images.load(SCREEN_PNG, check_existing=True)
    img.reload()
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.location = (-650, -150)
    sock(bsdf, "Emission Color").default_value = (1, 1, 1, 1)
    nt.links.new(tex.outputs[0], sock(bsdf, "Emission Color"))
    return True


def setup_world(sc):
    """Camera sees #0D131B; surfaces are lit and reflect a soft studio grey.

    MAT_Body is 55% metallic, so its faces mostly show reflections: against a
    near-black world they read as flat black. The site needs an environment map
    for the same reason (e.g. three.js RoomEnvironment through PMREM).
    """
    w = bpy.data.worlds.get("AboutWorkspace_World") or bpy.data.worlds.new("AboutWorkspace_World")
    sc.world = w
    if w.node_tree is None:
        try:
            w.use_nodes = True
        except AttributeError:
            pass
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    seen = nt.nodes.new("ShaderNodeBackground")
    sock(seen, "Color").default_value = hex_rgba("#0D131B")
    lit = nt.nodes.new("ShaderNodeBackground")
    sock(lit, "Color").default_value = hex_rgba("#5A6472")
    sock(lit, "Strength").default_value = 2.5
    path = nt.nodes.new("ShaderNodeLightPath")
    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(path.outputs["Is Camera Ray"], mix.inputs[0])
    nt.links.new(lit.outputs[0], mix.inputs[1])
    nt.links.new(seen.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs[0])


def setup_render(sc):
    """Preview only: Eevee + compositor bloom. Neither is exported."""
    for eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            sc.render.engine = eng
            break
        except TypeError:
            continue
    ee = sc.eevee
    for attr, val in (("use_shadows", True), ("use_raytracing", True), ("taa_samples", 16)):
        if hasattr(ee, attr):
            setattr(ee, attr, val)
    # Khronos PBR Neutral keeps the crimson saturated (AgX turns it salmon) and
    # is the same curve as three.js NeutralToneMapping, so the preview matches.
    for vt in ("Khronos PBR Neutral", "Standard"):
        try:
            sc.view_settings.view_transform = vt
            break
        except TypeError:
            continue

    ng = bpy.data.node_groups.get("AboutWorkspace_Bloom") or \
        bpy.data.node_groups.new("AboutWorkspace_Bloom", "CompositorNodeTree")
    ng.nodes.clear()
    if not any(i.item_type == "SOCKET" and i.in_out == "OUTPUT" for i in ng.interface.items_tree):
        ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    rl = ng.nodes.new("CompositorNodeRLayers")
    rl.scene = sc
    gl = ng.nodes.new("CompositorNodeGlare")
    for ident, val in (("Type", "Bloom"), ("Quality", "High"), ("Highlights Threshold", 0.9),
                       ("Strength", 0.9), ("Size", 0.6)):
        try:
            sock(gl, ident).default_value = val
        except (StopIteration, TypeError, ValueError):
            pass
    out = ng.nodes.new("NodeGroupOutput")
    ng.links.new(rl.outputs[0], gl.inputs[0])
    ng.links.new(gl.outputs[0], out.inputs[0])
    sc.compositing_node_group = ng


def setup_preview_rig(sc, coll):
    def area(name, loc, energy, size, color=(1, 1, 1)):
        ld = bpy.data.lights.new(name, "AREA")
        ld.energy, ld.size, ld.color = energy, size, color
        ob = bpy.data.objects.new(name, ld)
        coll.objects.link(ob)
        ob.location = loc
        d = Vector((0, 0, 1.2)) - Vector(loc)
        ob.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

    # lit from every side because the site rotates the model
    area("AW_Key", (3.0, -3.5, 8.5), 650, 4, (0.92, 0.95, 1.0))
    area("AW_Front", (-1.5, -8.0, 3.0), 380, 6, (0.88, 0.92, 1.0))
    area("AW_Left", (-8.0, 1.0, 4.0), 380, 6, (0.88, 0.92, 1.0))
    area("AW_Right", (8.0, 1.0, 4.0), 300, 6, (0.88, 0.92, 1.0))
    area("AW_Back", (0.0, 8.0, 4.5), 420, 6, (0.9, 0.93, 1.0))

    cd = bpy.data.cameras.new("AW_PreviewCam")
    cd.lens = 50
    cam = bpy.data.objects.new("AW_PreviewCam", cd)
    coll.objects.link(cam)
    cam.location = (8.6, -9.4, 7.6)
    cam.rotation_euler = (Vector((0, 0, 1.25)) - cam.location).to_track_quat("-Z", "Y").to_euler()
    sc.camera = cam


# ---------------------------------------------------------------- mesh helpers

def _box(t, x0, x1, y0, y1, z0, z1, mat):
    co = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
          (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    v = [t.verts.new(c) for c in co]
    for idx in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        t.faces.new([v[i] for i in idx]).material_index = mat


def _cut(t, co, no):
    bmesh.ops.bisect_plane(t, geom=t.verts[:] + t.edges[:] + t.faces[:], dist=1e-6,
                           plane_co=co, plane_no=no)


def _bevel(t, edges, offset, segs):
    if not edges:
        return
    # material=-1: bevel faces take the adjacent face's material (the op's
    # default is slot 0, which would turn an accent or recess block's edges body)
    try:
        bmesh.ops.bevel(t, geom=edges, offset=offset, offset_type="OFFSET", segments=segs,
                        profile=0.5, affect="EDGES", clamp_overlap=True, material=-1)
    except TypeError:
        bmesh.ops.bevel(t, geom=edges, offset=offset, segments=segs, profile=0.5,
                        vertex_only=False, clamp_overlap=True, material=-1)


def _inset(t, faces, thick, depth, mat):
    if not faces:
        return
    bmesh.ops.inset_individual(t, faces=faces, thickness=thick, depth=depth, use_even_offset=True)
    if mat is not None:
        for f in faces:
            f.material_index = mat


def merge(dst, src, uv=False):
    vmap = {v: dst.verts.new(v.co) for v in src.verts}
    uv_s = src.loops.layers.uv.active if uv else None
    uv_d = (dst.loops.layers.uv.active or dst.loops.layers.uv.new("UVMap")) if uv_s else None
    for f in src.faces:
        try:
            nf = dst.faces.new([vmap[v] for v in f.verts])
        except ValueError:
            continue
        nf.material_index = f.material_index
        if uv_s:
            for ln, lo in zip(nf.loops, f.loops):
                ln[uv_d].uv = lo[uv_s].uv


def block(bm, x0, x1, y0, y1, z0, z1, mat=BODY, bevel=0.018, segs=None,
          top=(0.035, -0.006), top_mat=RECESS, side=(0.028, -0.006), side_mat=BODY,
          xcuts=(), ycuts=(), zcuts=(), groove=None):
    """Bevelled slab with optional panel tiling (cut lines) and recessed panels.

    top / side are (inset, depth) pairs for the top face and the vertical faces;
    cut lines split those faces into tiles that are each recessed on their own.
    Bevels of 12 mm and up get two segments so the edges catch a rounded
    highlight (weighted normals keep the big faces flat, see realize()).

    groove=(rim, width, depth) replaces the recessed top with flush top panels
    split by narrow MAT_Body_Recess seams along the cut lines, inside a rim.
    """
    if segs is None:
        segs = 2 if bevel >= 0.012 else 1
    t = bmesh.new()
    _box(t, x0, x1, y0, y1, z0, z1, mat)
    for x in xcuts:
        if x0 < x < x1:
            _cut(t, (x, 0, 0), (1, 0, 0))
    for y in ycuts:
        if y0 < y < y1:
            _cut(t, (0, y, 0), (0, 1, 0))
    for z in zcuts:
        if z0 < z < z1:
            _cut(t, (0, 0, z), (0, 0, 1))
    t.normal_update()
    if bevel:
        edges = [e for e in t.edges if len(e.link_faces) == 2
                 and e.link_faces[0].normal.dot(e.link_faces[1].normal) < 0.5]
        _bevel(t, edges, bevel, segs)
        t.normal_update()
    tops = [f for f in t.faces if f.normal.z > 0.999
            and abs(f.calc_center_median().z - z1) < 1e-4]
    if groove and tops:
        rim, gw, gd = groove
        if rim:
            bmesh.ops.inset_region(t, faces=tops, thickness=rim, depth=0, use_even_offset=True)
        for f in tops:
            seam = []
            for th, dp in ((0.0006, -gd), (gw, 0.0), (0.0006, gd)):     # wall, floor, wall
                seam += bmesh.ops.inset_individual(t, faces=[f], thickness=th, depth=dp,
                                                   use_even_offset=True)["faces"]
            for g in seam:
                g.material_index = RECESS
    elif top:
        _inset(t, tops, top[0], top[1], top_mat)
    if side:
        sides = [f for f in t.faces if abs(f.normal.z) < 1e-3
                 and max(abs(f.normal.x), abs(f.normal.y)) > 0.999]
        _inset(t, sides, side[0], side[1], side_mat)
    merge(bm, t)
    t.free()


def strip(bm, x0, x1, y0, y1, z0, z1, mat=ACCENT):
    """Plain box, used for glow strips, trench lines and small hard parts."""
    t = bmesh.new()
    _box(t, x0, x1, y0, y1, z0, z1, mat)
    merge(bm, t)
    t.free()


def fbox(bm, axis, s, plane, h0, h1, z0, z1, o0, o1, mat):
    """Box on a vertical face. axis 'x' or 'y' is the face normal's axis, s its
    sign (outward), plane the face's coordinate; h runs along the face, o is the
    offset out of the face (negative sinks into the slab)."""
    a, b = sorted((plane + s * o0, plane + s * o1))
    if axis == "y":
        strip(bm, h0, h1, a, b, z0, z1, mat)
    else:
        strip(bm, a, b, h0, h1, z0, z1, mat)


def vent(bm, axis, s, plane, hc, zc, w, h, louvres=None):
    """Louvred vent: dark plate in a raised frame with horizontal slats."""
    t = 0.012
    louvres = louvres or max(3, round(h / 0.03))
    fbox(bm, axis, s, plane, hc - w / 2, hc + w / 2, zc - h / 2, zc + h / 2, -0.006, 0.001, RECESS)
    for h0, h1, z0, z1 in ((hc - w / 2, hc + w / 2, zc + h / 2 - t, zc + h / 2),
                           (hc - w / 2, hc + w / 2, zc - h / 2, zc - h / 2 + t),
                           (hc - w / 2, hc - w / 2 + t, zc - h / 2 + t, zc + h / 2 - t),
                           (hc + w / 2 - t, hc + w / 2, zc - h / 2 + t, zc + h / 2 - t)):
        fbox(bm, axis, s, plane, h0, h1, z0, z1, -0.006, 0.006, BODY)
    pitch = (h - 2 * t) / louvres
    for i in range(louvres):
        zl = zc - h / 2 + t + (i + 0.5) * pitch
        fbox(bm, axis, s, plane, hc - w / 2 + t, hc + w / 2 - t, zl - pitch * 0.22, zl + pitch * 0.22,
             -0.006, 0.003, BODY)


def hatch(bm, axis, s, plane, hc, zc, w, h, light=True):
    """Access panel: a raised plate with a handle slot and a small status light."""
    a, b = sorted((plane - s * 0.006, plane + s * 0.005))
    if axis == "y":
        block(bm, hc - w / 2, hc + w / 2, a, b, zc - h / 2, zc + h / 2, bevel=0.004, top=None, side=None)
    else:
        block(bm, a, b, hc - w / 2, hc + w / 2, zc - h / 2, zc + h / 2, bevel=0.004, top=None, side=None)
    fbox(bm, axis, s, plane, hc - w * 0.3, hc + w * 0.3, zc - h / 2 + 0.03, zc - h / 2 + 0.042,
         0.005, 0.007, RECESS)
    if light:
        hl = hc + w / 2 - 0.035
        fbox(bm, axis, s, plane, hl - 0.008, hl + 0.008, zc + h / 2 - 0.045, zc + h / 2 - 0.029,
             0.005, 0.008, ACCENT)


def channel(bm, axis, s, plane, hc, z0, z1, lights=3):
    """Recessed vertical channel between two rails, with indicator lights."""
    fbox(bm, axis, s, plane, hc - 0.022, hc + 0.022, z0, z1, -0.006, 0.001, RECESS)
    for sgn in (-1, 1):
        r = hc + sgn * 0.028
        fbox(bm, axis, s, plane, r - 0.007, r + 0.007, z0, z1, -0.006, 0.008, BODY)
    for i in range(lights):
        zc = z1 - 0.08 - i * (z1 - z0 - 0.16) / max(1, lights - 1) if lights > 1 else (z0 + z1) / 2
        fbox(bm, axis, s, plane, hc - 0.008, hc + 0.008, zc - 0.018, zc + 0.018, 0.001, 0.005, ACCENT)


def cylinder(bm, cx, cy, z0, z1, r, segs=16, mat=BODY, top=None, top_mat=RECESS):
    t = bmesh.new()
    m = Matrix.Translation((cx, cy, (z0 + z1) / 2))
    try:
        bmesh.ops.create_cone(t, cap_ends=True, cap_tris=False, segments=segs,
                              radius1=r, radius2=r, depth=z1 - z0, matrix=m)
    except TypeError:
        bmesh.ops.create_cone(t, cap_ends=True, cap_tris=False, segments=segs,
                              diameter1=r, diameter2=r, depth=z1 - z0, matrix=m)
    for f in t.faces:
        f.material_index = mat
    if top:
        t.normal_update()
        tf = [f for f in t.faces if f.normal.z > 0.99]
        bmesh.ops.inset_region(t, faces=tf, thickness=top[0], depth=top[1])
        for f in tf:
            f.material_index = top_mat
    merge(bm, t)
    t.free()


def transformed(build_fn, matrix):
    """Run build_fn(tmp_bmesh), transform the result, return the temp bmesh."""
    t = bmesh.new()
    build_fn(t)
    bmesh.ops.transform(t, matrix=matrix, verts=t.verts)
    return t


def put(bm, build_fn, matrix, uv=False):
    t = transformed(build_fn, matrix)
    merge(bm, t, uv=uv)
    t.free()


def sweep(bm, pts, w, h, normal, closed=False, mat=ACCENT):
    """Rectangular-section ribbon along a polyline: w wide in the plane whose
    normal is given, h thick along that normal. Used for frames, icons, handles."""
    n = Vector(normal).normalized()
    P = [Vector(p) for p in pts]
    N = len(P)
    rings = []
    for i in range(N):
        if closed:
            a, b = P[i] - P[i - 1], P[(i + 1) % N] - P[i]
        else:
            a = P[i] - P[i - 1] if i > 0 else P[1] - P[0]
            b = P[i + 1] - P[i] if i < N - 1 else P[i] - P[i - 1]
        a.normalize()
        b.normalize()
        tan = a + b
        tan = tan.normalized() if tan.length > 1e-6 else b
        side = n.cross(tan).normalized()
        s = side * ((w / 2) / max(0.3, tan.dot(b)))
        d = n * (h / 2)
        rings.append([bm.verts.new(P[i] + s + d), bm.verts.new(P[i] - s + d),
                      bm.verts.new(P[i] - s - d), bm.verts.new(P[i] + s - d)])
    new = []
    for i in (range(N) if closed else range(N - 1)):
        r0, r1 = rings[i], rings[(i + 1) % N]
        for k in range(4):
            new.append(bm.faces.new((r0[k], r0[(k + 1) % 4], r1[(k + 1) % 4], r1[k])))
    if not closed:
        new.append(bm.faces.new(rings[0][::-1]))
        new.append(bm.faces.new(rings[-1]))
    for f in new:
        f.material_index = mat
    bmesh.ops.recalc_face_normals(bm, faces=new)


def arc(cx, cz, rx, rz, a0, a1, n, y=0.0):
    """Points on an ellipse arc in the XZ plane (angles in degrees)."""
    return [(cx + rx * math.cos(math.radians(a0 + (a1 - a0) * i / n)), y,
             cz + rz * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


# ---------------------------------------------------------------- builders

class Builder:
    def __init__(self, name, parent, props):
        self.name, self.parent, self.props = name, parent, props or {}
        self.bm = bmesh.new()


BUILDERS = {}


def get(name, parent=ROOT_NAME, **props):
    b = BUILDERS.get(name)
    if b is None:
        b = BUILDERS[name] = Builder(name, parent, props)
    return b.bm


def split_off(bm, mats):
    """Move the faces using any of mats out of bm into a new bmesh (or None)."""
    faces = [f for f in bm.faces if f.material_index in mats]
    if not faces:
        return None
    out, vmap = bmesh.new(), {}
    for f in faces:
        vs = []
        for v in f.verts:
            if v not in vmap:
                vmap[v] = out.verts.new(v.co)
            vs.append(vmap[v])
        out.faces.new(vs).material_index = f.material_index
    bmesh.ops.delete(bm, geom=faces, context="FACES")
    return out


def split_platforms():
    """Keep every PLT_* node single-material.

    three.js GLTFLoader turns a multi-material node into a Group whose
    per-material child meshes are named PLT_Desk_1, PLT_Desk_2, ... The site
    treats anything named PLT_* as a liftable platform, so those children would
    drift and lift on their own. Seams and glow therefore live in children
    named TRIM_* and GLOW_*, parented to the platform so they move with it.
    """
    for name in [n for n in BUILDERS if n.startswith("PLT_")]:
        word = name[len("PLT_"):]
        for mat, prefix, role in ((RECESS, "TRIM", "trim"), (ACCENT, "GLOW", "accent")):
            out = split_off(BUILDERS[name].bm, {mat})
            if out is None:
                continue
            child = Builder(f"{prefix}_{word}", name, {"role": role})
            child.bm.free()
            child.bm = out
            BUILDERS[child.name] = child


_WN = None


def add_weighted_normals(ob):
    """Face-area weighted normals: big faces stay flat, bevels shade round."""
    global _WN
    if _WN is None:
        _WN = "WEIGHTED_NORMAL" in enum_ids(bpy.types.Modifier, "type")
    if not _WN:
        return
    m = ob.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
    modes = enum_ids(m, "mode")
    m.mode = "FACE_AREA" if "FACE_AREA" in modes else modes[0]
    m.keep_sharp = True


def realize(coll):
    split_platforms()
    root = bpy.data.objects.new(ROOT_NAME, None)
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 0.5
    coll.objects.link(root)
    root["role"] = "root"
    root["accent_material"] = "MAT_Accent_Emissive"
    objs, world_pos = {ROOT_NAME: root}, {ROOT_NAME: Vector()}
    mats = [bpy.data.materials[n] for n in MAT_NAMES]

    for name, b in BUILDERS.items():
        if not b.bm.faces:
            b.bm.free()
            continue
        me = bpy.data.meshes.new(name)
        b.bm.to_mesh(me)
        b.bm.free()

        xs = [v.co for v in me.vertices]
        lo = Vector((min(c.x for c in xs), min(c.y for c in xs), min(c.z for c in xs)))
        hi = Vector((max(c.x for c in xs), max(c.y for c in xs)))
        c = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
        me.transform(Matrix.Translation(-c))

        used = sorted({p.material_index for p in me.polygons})
        for i in used:
            me.materials.append(mats[i])
        remap = {old: new for new, old in enumerate(used)}
        me.polygons.foreach_set("material_index", [remap[p.material_index] for p in me.polygons])
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        # 2-segment bevels bend 22.5/45 degrees per step (kept smooth); recess
        # and groove walls are 90 degrees (kept sharp).
        me.set_sharp_from_angle(angle=math.radians(50))

        ob = bpy.data.objects.new(name, me)
        coll.objects.link(ob)
        add_weighted_normals(ob)
        ob.parent = objs[b.parent]
        ob.location = c - world_pos[b.parent]
        for k, v in b.props.items():
            ob[k] = v
        objs[name], world_pos[name] = ob, c
    BUILDERS.clear()
    return objs


# ---------------------------------------------------------------- step 1: base

# Platform-top panel seams: (rim inset, seam width, seam depth).
GROOVE = (0.045, 0.006, 0.006)


def step_base():
    bm = get("BASE_Static", role="static")
    side = (0.03, -0.006)

    # recessed plinth under everything, so lifted platforms reveal a floor
    block(bm, -1.97, 1.97, -1.97, 1.97, 0.0, Z0, mat=RECESS, bevel=0.008, top=None, side=None)

    # front-corner fillers either side of LEADERSHIP / GROWTH
    block(bm, -2.0, -1.51, -1.92, -1.05, Z0, 0.42, ycuts=(-1.48,), zcuts=(0.24,), side=side,
          groove=GROOVE)
    block(bm, 1.55, 2.0, -1.9, -1.05, Z0, 0.40, ycuts=(-1.48,), zcuts=(0.23,), side=side,
          groove=GROOVE)

    # side blocks beside the desk platform
    block(bm, -2.0, -1.25, -0.15, 1.35, Z0, 0.98, xcuts=(-1.62,), ycuts=(0.4, 0.9),
          zcuts=(0.36, 0.68), side=side, groove=GROOVE)
    block(bm, 1.25, 2.0, -0.15, 1.35, Z0, 0.92, xcuts=(1.62,), ycuts=(0.45, 0.95),
          zcuts=(0.34, 0.64), side=side, groove=GROOVE)

    # back row the towers stand on
    block(bm, -2.0, -0.95, 1.4, 2.0, Z0, 1.00, xcuts=(-1.45,), zcuts=(0.38, 0.7), side=side,
          groove=GROOVE)
    block(bm, -0.9, 0.2, 1.4, 2.0, Z0, 1.22, xcuts=(-0.35,), zcuts=(0.42, 0.84), side=side,
          groove=GROOVE)
    block(bm, 0.25, 1.15, 1.4, 2.0, Z0, 1.12, xcuts=(0.7,), zcuts=(0.4, 0.78), side=side,
          groove=GROOVE)
    block(bm, 1.2, 2.0, 1.4, 2.0, Z0, 0.95, xcuts=(1.6,), zcuts=(0.36, 0.66), side=side,
          groove=GROOVE)

    # pedestal under PLT_Desk, inset so the platform overhangs it
    block(bm, -1.1, 1.1, -0.05, 1.28, Z0, DESK_Z0, mat=RECESS, top=None,
          xcuts=(-0.55, 0.0, 0.55), zcuts=(0.6,), side=(0.03, -0.01), side_mat=RECESS)

    # courtyard floor in front of the desk, between ARCHITECTURE and FRONTEND
    block(bm, -0.75, 0.73, -1.0, -0.08, Z0, 0.80, xcuts=(-0.38, 0.0, 0.38), ycuts=(-0.55,),
          zcuts=(0.43,), side=side, groove=GROOVE)


# ---------------------------------------------------------------- text

_FONT = None


def font():
    global _FONT
    if _FONT is None:
        _FONT = bpy.data.fonts.load(FONT_PATH, check_existing=True)
    return _FONT


def text_bm(body, size, spacing=1.25, res=5):
    """Flat text mesh in the XY plane, facing +Z, left end of baseline at origin."""
    cu = bpy.data.curves.new("_txt", "FONT")
    cu.body = body
    cu.font = font()
    cu.size = size
    cu.space_character = spacing
    cu.resolution_u = res
    cu.extrude = 0.0
    ob = bpy.data.objects.new("_txt", cu)
    sc = bpy.data.scenes[SCENE_NAME]
    sc.collection.objects.link(ob)
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    bpy.data.objects.remove(ob, do_unlink=True)
    bpy.data.curves.remove(cu)
    t = bmesh.new()
    t.from_mesh(me)
    bpy.data.meshes.remove(me)
    t.normal_update()
    flip = [f for f in t.faces if f.normal.z < 0]
    if flip:
        bmesh.ops.reverse_faces(t, faces=flip)
    return t


def place_text(bm, body, size, matrix, mat=LABEL, spacing=1.25, max_w=None):
    """Text rotated upright (+Z normal -> -Y) and moved by matrix. Returns its
    width; text wider than max_w is scaled down (about its baseline start)."""
    t = text_bm(body, size, spacing)
    width = max((v.co.x for v in t.verts), default=0.0)
    if max_w and width > max_w:
        bmesh.ops.scale(t, vec=(max_w / width,) * 3, verts=t.verts)
        width = max_w
    for f in t.faces:
        f.material_index = mat
    bmesh.ops.transform(t, matrix=matrix @ Matrix.Rotation(math.radians(90), 4, "X"), verts=t.verts)
    merge(bm, t)
    t.free()
    return width


# ---------------------------------------------------------------- step 2: platforms

# name: footprint (x0, x1, y0, y1), top z, label, label x / baseline z, front-face
# cut lines (kept clear of the label), and node boxes (cx, cy, sx, sy, h).
PLATFORMS = {
    "PLT_Architecture": dict(box=(-2.0, -0.8, -1.0, -0.2), top=1.12, label="ARCHITECTURE",
                             lx=-1.86, lz=0.95, xcuts=(-1.0,), ycuts=(-0.6,), zcuts=(0.78,),
                             nodes=[]),
    "PLT_Development": dict(box=(0.78, 2.0, -1.0, -0.2), top=1.06, label="FRONTEND",
                            lx=0.97, lz=0.89, xcuts=(1.82,), ycuts=(-0.6,), zcuts=(0.72,),
                            nodes=[]),
    "PLT_Leadership": dict(box=(-1.46, -0.03, -2.0, -1.05), top=0.64, label="LEADERSHIP",
                           lx=-1.3, lz=0.49, xcuts=(-0.5,), ycuts=(-1.52,), zcuts=(0.33,),
                           nodes=[]),
    "PLT_Growth": dict(box=(0.03, 1.5, -2.0, -1.05), top=0.56, label="GROWTH",
                       lx=0.19, lz=0.42, xcuts=(0.8,), ycuts=(-1.52,), zcuts=(0.28,),
                       nodes=[(1.2, -1.28, 0.14, 0.14, 0.2)]),
}
# The three platforms the About tour stops at carry what their words say
# (step_subjects); their old node boxes made way for it.
SIDE_DEPTH = 0.006   # recess of side panels; labels sit just proud of it
LABEL_SIZE = 0.12    # cut lines above are placed to keep each label on one panel


def node_box(bm, cx, cy, sx, sy, z0, h):
    """Small node box whose recessed top glows."""
    block(bm, cx - sx / 2, cx + sx / 2, cy - sy / 2, cy + sy / 2, z0, z0 + h, bevel=0.008,
          top=(0.022, -0.006), top_mat=ACCENT, side=None)


def step_platforms():
    for name, p in PLATFORMS.items():
        x0, x1, y0, y1 = p["box"]
        z1 = p["top"]
        word = p["label"].title()
        bm = get(name, role="platform", label=p["label"])
        block(bm, x0, x1, y0, y1, Z0, z1, bevel=0.02, groove=GROOVE,
              side=(0.03, -SIDE_DEPTH), xcuts=p["xcuts"], ycuts=p["ycuts"], zcuts=p["zcuts"])

        # engraved label on the front face, with a short glowing dash under it
        lab = get(f"LABEL_{word}", parent=name, role="label")
        yf = y0 + SIDE_DEPTH - 0.0015
        width = place_text(lab, p["label"], LABEL_SIZE, Matrix.Translation((p["lx"], yf, p["lz"])))
        dash = get(f"DASH_{word}", parent=name, role="accent")
        strip(dash, p["lx"], p["lx"] + 0.15, yf - 0.003, yf, p["lz"] - 0.065, p["lz"] - 0.049)
        p["label_width"] = width

        for i, (cx, cy, sx, sy, h) in enumerate(p["nodes"], 1):
            node_box(get(f"NODE_{word}_{i:02d}", parent=name, role="node"), cx, cy, sx, sy, z1, h)


# ---------------------------------------------------------------- step 3: desk

# The monitor is two halves meeting at a seam, each turned toward the chair.
# The lit area of each half is LIT_W x LIT_H; make-about-screen.py draws the
# texture at exactly that aspect (both halves side by side).
SCREEN_YM = 0.88               # y of the seam
SCREEN_ZB = DZT + 0.12         # bottom of the monitor bodies
HALF_W, SCREEN_H = 0.655, 0.48
LIT_X0, LIT_W, LIT_H, LIT_Z0 = 0.004, 0.639, 0.456, 0.012
SCREEN_TILT = 7.0              # degrees each half is turned


# The desk set (table, monitor, keyboard, mouse, mug, chair) is modelled at the
# sizes below and then scaled up about the platform's centre, standing on its
# top, so it reads as the hero the way it does in the references.
DESK_SCALE = 1.15
DESK_M = Matrix.Translation((0, 0.6, DZ)) @ Matrix.Scale(DESK_SCALE, 4) @ \
    Matrix.Translation((0, -0.6, -DZ))


def screen_matrix(s):
    """Half-local -> world; s = -1 for the left half, +1 for the right."""
    return DESK_M @ Matrix.Translation((0, SCREEN_YM, 0)) @ \
        Matrix.Rotation(math.radians(-s * SCREEN_TILT), 4, "Z")


def monitor_half(t, s):
    def sx(a, b):
        return sorted((s * a, s * b))

    block(t, *sx(0.0, HALF_W), 0.0, 0.028, SCREEN_ZB, SCREEN_ZB + SCREEN_H,
          bevel=0.006, top=None, side=None)
    block(t, *sx(0.15, 0.5), 0.028, 0.058, SCREEN_ZB + 0.08, SCREEN_ZB + 0.38,
          bevel=0.01, top=None, side=None)
    block(t, *sx(0.30, 0.35), 0.058, 0.082, DZT + 0.01, SCREEN_ZB + 0.26,
          bevel=0.005, top=None, side=None)
    block(t, *sx(0.23, 0.42), -0.03, 0.14, DZT, DZT + 0.012, bevel=0.004, top=None, side=None)

    uv = t.loops.layers.uv.active or t.loops.layers.uv.new("UVMap")
    la, lb = sx(LIT_X0, LIT_X0 + LIT_W)
    z0, z1 = SCREEN_ZB + LIT_Z0, SCREEN_ZB + LIT_Z0 + LIT_H
    vs = [t.verts.new(c) for c in ((la, -0.0012, z0), (lb, -0.0012, z0),
                                   (lb, -0.0012, z1), (la, -0.0012, z1))]
    f = t.faces.new(vs)
    f.material_index = SCREEN
    u0, u1 = (0.0, 0.5) if s < 0 else (0.5, 1.0)
    for loop, co in zip(f.loops, ((u0, 0), (u1, 0), (u1, 1), (u0, 1))):
        loop[uv].uv = co


def chair(t):
    """Gaming chair facing +Y, built around its own origin on the floor."""
    for k in range(5):
        a = math.radians(90 + k * 72)
        put(t, lambda b: block(b, 0.0, 0.15, -0.011, 0.011, 0.035, 0.055, bevel=0.004,
                               top=None, side=None), Matrix.Rotation(a, 4, "Z"))
        cylinder(t, 0.15 * math.cos(a), 0.15 * math.sin(a), 0.0, 0.03, 0.016, segs=8, mat=RECESS)
    cylinder(t, 0, 0, 0.03, 0.06, 0.03, segs=12)
    cylinder(t, 0, 0, 0.06, 0.2, 0.013, segs=10, mat=RECESS)

    block(t, -0.13, 0.13, -0.11, 0.14, 0.2, 0.245, bevel=0.014, segs=2, top=None, side=None)
    for s in (-1, 1):
        def sx(a, b):
            return sorted((s * a, s * b))
        block(t, *sx(0.1, 0.138), -0.11, 0.14, 0.235, 0.262, bevel=0.01, segs=2, top=None, side=None)
        strip(t, *sx(0.137, 0.142), -0.1, 0.13, 0.244, 0.254)              # seat piping
        block(t, *sx(0.148, 0.165), -0.03, 0.01, 0.22, 0.33, bevel=0.004, top=None, side=None)
        block(t, *sx(0.138, 0.175), -0.08, 0.07, 0.33, 0.345, bevel=0.006, top=None, side=None)
        strip(t, *sx(0.174, 0.178), -0.07, 0.06, 0.334, 0.341)             # armrest trim

    def back(b):
        block(b, -0.125, 0.125, -0.028, 0.02, 0.0, 0.31, bevel=0.016, segs=2, top=None, side=None)
        for s in (-1, 1):
            xa, xb = sorted((s * 0.095, s * 0.135))
            block(b, xa, xb, -0.03, 0.048, 0.02, 0.29, bevel=0.012, segs=2, top=None, side=None)
            pa, pb = sorted((s * 0.108, s * 0.116))
            strip(b, pa, pb, -0.035, -0.029, 0.04, 0.27)          # accent piping
        block(b, -0.07, 0.07, -0.02, 0.015, 0.3, 0.335, bevel=0.008, top=None, side=None)
        block(b, -0.095, 0.095, -0.026, 0.02, 0.33, 0.44, bevel=0.018, segs=2, top=None, side=None)
        strip(b, -0.06, 0.06, -0.031, -0.025, 0.405, 0.413)               # headrest band

    # upright at the seat's back edge, then reclined 10 degrees
    put(t, back, Matrix.Translation((0, -0.1, 0.23)) @ Matrix.Rotation(math.radians(10), 4, "X"))


DESK_NODES = [(-1.05, 1.15, 0.14, 0.14, 0.34), (1.0, 0.62, 0.16, 0.14, 0.44),
              (1.07, -0.04, 0.12, 0.12, 0.18)]


def step_desk():
    P = "PLT_Desk"
    bm = get(P, role="platform", label="DESK")
    block(bm, -1.2, 1.2, -0.15, 1.35, DESK_Z0, DZ, bevel=0.02, groove=(0.06, 0.006, 0.005),
          side=(0.03, -SIDE_DEPTH), xcuts=(-0.8, -0.4, 0.4, 0.8), ycuts=(0.25, 0.6))

    def table(d):
        block(d, -0.74, 0.74, 0.5, 1.02, DZ + 0.305, DZT, bevel=0.008, top=None, side=None)
        for xa, xb in ((-0.72, -0.67), (0.67, 0.72)):
            block(d, xa, xb, 0.54, 0.98, DZ, DZ + 0.305, bevel=0.006, top=None,
                  side=(0.012, -0.004))
        block(d, -0.67, 0.67, 0.93, 0.96, DZ + 0.1, DZ + 0.305, bevel=0.004, top=None, side=None)
        strip(d, -0.44, 0.48, 0.56, 0.8, DZT, DZT + 0.004, mat=RECESS)      # desk mat

    def keyboard(k):
        block(k, -0.21, 0.19, 0.6, 0.72, DZT + 0.004, DZT + 0.016, bevel=0.004,
              top=(0.008, -0.003), side=None)
        for row in range(4):
            y = 0.611 + row * 0.0255
            cols = [(c, c) for c in range(14)] if row else \
                [(0, 0), (1, 1), (2, 2), (3, 10), (11, 11), (12, 12), (13, 13)]
            for ca, cb in cols:
                x = -0.198 + ca * 0.0268
                strip(k, x, x + 0.022 + (cb - ca) * 0.0268, y, y + 0.02, DZT + 0.013,
                      DZT + 0.02, mat=BODY)

    def mouse(m):
        block(m, 0.31, 0.355, 0.62, 0.69, DZT + 0.004, DZT + 0.022, bevel=0.008, segs=2,
              top=None, side=None)
        strip(m, 0.331, 0.334, 0.635, 0.68, DZT + 0.0215, DZT + 0.0235)     # glow line
        strip(m, 0.329, 0.336, 0.66, 0.675, DZT + 0.021, DZT + 0.025)       # lit wheel

    def mug(t):
        cylinder(t, -0.56, 0.7, DZT, DZT + 0.085, 0.038, segs=24, mat=BODY, top=(0.005, -0.012),
                 top_mat=ACCENT)
        cylinder(t, -0.56, 0.7, DZT + 0.073, DZT + 0.081, 0.0395, segs=24, mat=ACCENT)  # rim band
        sweep(t, [(x, 0.7 + y, z) for x, y, z in arc(-0.598, DZT + 0.044, 0.022, 0.024, 90, 270, 8)],
              0.01, 0.012, (0, 1, 0), mat=BODY)
        sweep(t, arc(-0.56, DZT + 0.038, 0.013, 0.013, 0, 360, 16, 0.7 - 0.0395)[:-1],
              0.004, 0.002, (0, 1, 0), closed=True)                          # logo ring

    def speaker(t, cx):
        block(t, cx - 0.04, cx + 0.04, 0.55, 0.65, DZT, DZT + 0.14, bevel=0.007, top=None, side=None)
        for zc, r in ((DZT + 0.05, 0.026), (DZT + 0.108, 0.013)):
            t.faces.new([t.verts.new(p) for p in arc(cx, zc, r, r, 0, 360, 16, 0.5488)[:-1]]
                        ).material_index = RECESS
            sweep(t, arc(cx, zc, r + 0.003, r + 0.003, 0, 360, 16, 0.549)[:-1], 0.005, 0.004,
                  (0, 1, 0), closed=True, mat=BODY)
        strip(t, cx - 0.005, cx + 0.005, 0.5465, 0.55, DZT + 0.127, DZT + 0.133)  # indicator

    def pc(t):
        block(t, 0.42, 0.62, 0.58, 0.9, DZ, DZ + 0.27, bevel=0.01, top=None, side=None)
        fbox(t, "y", -1, 0.58, 0.45, 0.59, DZ + 0.03, DZ + 0.2, -0.004, 0.001, RECESS)
        for i in range(6):
            zl = DZ + 0.045 + i * 0.026
            fbox(t, "y", -1, 0.58, 0.46, 0.58, zl, zl + 0.01, -0.004, 0.003, BODY)
        fbox(t, "y", -1, 0.58, 0.595, 0.603, DZ + 0.06, DZ + 0.24, 0.0, 0.003, ACCENT)   # light bar
        fbox(t, "y", -1, 0.58, 0.45, 0.47, DZ + 0.235, DZ + 0.248, 0.0, 0.003, ACCENT)   # power

    put(get("DESK_Table", parent=P, role="prop"), table, DESK_M)
    put(get("DESK_Keyboard", parent=P, role="prop"), keyboard, DESK_M)
    put(get("DESK_Mouse", parent=P, role="prop"), mouse, DESK_M)
    put(get("DESK_Mug", parent=P, role="prop"), mug, DESK_M)
    put(get("DESK_Speaker_L", parent=P, role="prop"), lambda t: speaker(t, -0.67), DESK_M)
    put(get("DESK_Speaker_R", parent=P, role="prop"), lambda t: speaker(t, 0.67), DESK_M)
    put(get("DESK_PC", parent=P, role="prop"), pc, DESK_M)
    put(get("DESK_Chair", parent=P, role="prop"), chair,
        DESK_M @ Matrix.Translation((0.02, 0.3, DZ)) @ Matrix.Rotation(math.radians(-12), 4, "Z"))

    scr = get("SCREEN_Main", parent=P, role="screen")
    for s in (-1, 1):
        put(scr, lambda t, s=s: monitor_half(t, s), screen_matrix(s), uv=True)

    for i, (cx, cy, sx, sy, h) in enumerate(DESK_NODES, 1):
        node_box(get(f"NODE_Desk_{i:02d}", parent=P, role="node"), cx, cy, sx, sy, DZ, h)


# ---------------------------------------------------------------- step 4: towers

# name, centre x/y, size x/y, base z (top of what it stands on), height,
# beacon on top, antenna, and front-face indicator slits.
TOWERS = [
    ("TOWER_01", -1.62, 1.68, 0.44, 0.44, 1.00, 1.60, True, False, 1),
    ("TOWER_02", -1.12, 1.80, 0.24, 0.26, 1.00, 1.15, True, True, 0),
    ("TOWER_03", -0.42, 1.72, 0.56, 0.42, 1.22, 0.55, False, False, 3),
    ("TOWER_04", 0.62, 1.70, 0.50, 0.50, 1.12, 1.85, True, True, 1),
    ("TOWER_05", 1.35, 1.80, 0.28, 0.28, 0.95, 1.35, True, False, 0),
    ("TOWER_06", 1.78, 1.52, 0.34, 0.34, 0.95, 1.55, True, True, 1),
    ("TOWER_07", -1.62, 0.88, 0.32, 0.32, 0.98, 0.80, True, False, 1),
    ("TOWER_08", -1.75, 0.20, 0.22, 0.26, 0.98, 0.42, True, False, 0),
    ("TOWER_09", 1.65, 0.92, 0.36, 0.36, 0.92, 1.05, True, False, 1),
    ("TOWER_10", 1.66, 0.22, 0.22, 0.22, 0.92, 0.38, True, False, 0),
    ("TOWER_11", -1.76, -1.62, 0.24, 0.24, 0.42, 0.55, True, False, 0),
    ("TOWER_12", 1.78, -1.48, 0.24, 0.24, 0.40, 0.32, True, False, 0),
]


def step_towers():
    for name, cx, cy, sx, sy, z0, h, *_ in TOWERS:
        bm = get(name, role="tower")
        n = max(1, round(h / 0.42))
        zc = [z0 + h * i / n for i in range(1, n)]
        xc = (cx,) if sx > 0.4 else ()
        block(bm, cx - sx / 2, cx + sx / 2, cy - sy / 2, cy + sy / 2, z0, z0 + h,
              bevel=0.018, top=(0.03, -0.008), side=(0.022, -0.006), zcuts=zc, xcuts=xc)


# ---------------------------------------------------------------- step 5: glass panels

PANEL_FOOT = 0.035     # height of the dark foot rail each sheet stands in
TXT_Y = -0.004         # panel text / icons sit just in front of the glass


def rrect(cx, w, h, r, z0, segs=4):
    """Rounded rectangle in the XZ plane, counter-clockwise seen from -Y."""
    pts = []
    for (ox, oz), a0 in (((cx + w / 2 - r, z0 + r), -90), ((cx + w / 2 - r, z0 + h - r), 0),
                         ((cx - w / 2 + r, z0 + h - r), 90), ((cx - w / 2 + r, z0 + r), 180)):
        for i in range(segs + 1):
            a = math.radians(a0 + 90 * i / segs)
            pts.append((ox + r * math.cos(a), oz + r * math.sin(a)))
    return pts


def glass_sheet(t, w, h, x=0.0, y=0.0, r=0.05):
    """Glass sheet facing -Y with a glowing frame, standing in a dark foot rail."""
    pts = rrect(x, w, h, r, PANEL_FOOT)
    t.faces.new([t.verts.new((px, y, pz)) for px, pz in pts]).material_index = GLASS
    sweep(t, [(px, y, pz) for px, pz in pts], 0.012, 0.012, (0, 1, 0), closed=True)
    block(t, x - w / 2 + 0.03, x + w / 2 - 0.03, y - 0.025, y + 0.025, 0.0, PANEL_FOOT,
          bevel=0.006, top=None, side=None)


ICON_W = 0.0055      # line-icon stroke width


def icon_stroke(t, pts, closed=False):
    sweep(t, pts, ICON_W, 0.003, (0, 1, 0), closed=closed)


def icon_globe(t, cx, cz, k=1.0):
    y, R = TXT_Y - 0.001, 0.03 * k
    icon_stroke(t, arc(cx, cz, R, R, 0, 360, 24, y)[:-1], closed=True)
    icon_stroke(t, arc(cx, cz, R * 0.42, R, 0, 360, 18, y)[:-1], closed=True)
    icon_stroke(t, [(cx - R, y, cz), (cx + R, y, cz)])
    for dz in (-0.5, 0.5):
        hw = R * math.sqrt(1 - dz * dz) * 0.95
        icon_stroke(t, [(cx - hw, y, cz + dz * R), (cx + hw, y, cz + dz * R)])


def icon_database(t, cx, cz, k=1.0):
    y, rx, rz, hh = TXT_Y - 0.001, 0.028 * k, 0.009 * k, 0.021 * k
    icon_stroke(t, arc(cx, cz + hh, rx, rz, 0, 360, 20, y)[:-1], closed=True)
    for zc in (cz, cz - hh):
        icon_stroke(t, arc(cx, zc, rx, rz, 180, 360, 10, y))
    for sx in (-1, 1):
        icon_stroke(t, [(cx + sx * rx, y, cz + hh), (cx + sx * rx, y, cz - hh)])


def icon_people(t, cx, cz, k=1.0):
    y = TXT_Y - 0.001
    for hx, hz, hr, sx, sz, srx, srz, a0, a1 in (
            (-0.011, 0.011, 0.0095, -0.011, -0.022, 0.02, 0.019, 5, 175),
            (0.014, 0.016, 0.008, 0.016, -0.011, 0.016, 0.014, 15, 165)):
        icon_stroke(t, arc(cx + hx * k, cz + hz * k, hr * k, hr * k, 0, 360, 16, y)[:-1], closed=True)
        icon_stroke(t, arc(cx + sx * k, cz + sz * k, srx * k, srz * k, a0, a1, 10, y))


def bullet(t, cx, cz, r=0.01):
    y = TXT_Y - 0.001
    t.faces.new([t.verts.new(p) for p in arc(cx, cz, r, r, 0, 360, 16, y)[:-1]]).material_index = ACCENT


PANEL_LEFT = dict(centre=(-0.98, 0.18), angle=45, w=0.62, h=0.92)
# Tucked into the gap between the desk's back edge and the centre panels (the
# desk set grew 15%; at its old spot this sheet cut through the desk corner).
PANEL_RIGHT = dict(centre=(0.92, 1.128), angle=-4, w=0.56, h=0.86)


def panel_left(t):
    w, h = PANEL_LEFT["w"], PANEL_LEFT["h"]
    glass_sheet(t, w, h)
    tx = -0.11
    for frac, word, icon in ((0.74, "WEB APPS", icon_globe), (0.5, "SYSTEMS", icon_database),
                             (0.26, "TEAMS", icon_people)):
        zc = PANEL_FOOT + h * frac
        icon(t, -0.195, zc, 1.3)
        place_text(t, word, 0.064, Matrix.Translation((tx, TXT_Y, zc - 0.023)),
                   max_w=w / 2 - 0.04 - tx)


def panel_right(t):
    w, h = PANEL_RIGHT["w"], PANEL_RIGHT["h"]
    glass_sheet(t, w, h)
    tx = -0.19
    for frac, word in ((0.72, "SCALABLE"), (0.53, "PERFORMANT"), (0.34, "USER FOCUSED")):
        zc = PANEL_FOOT + h * frac
        bullet(t, -0.225, zc)
        place_text(t, word, 0.054, Matrix.Translation((tx, TXT_Y, zc - 0.019)),
                   max_w=w / 2 - 0.035 - tx)
    zd = PANEL_FOOT + h * 0.2
    strip(t, -0.225, -0.105, TXT_Y - 0.003, TXT_Y, zd, zd + 0.014)


def panel_center(t):
    glass_sheet(t, 1.9, 1.05, y=0.0)
    glass_sheet(t, 1.0, 1.38, x=0.22, y=0.09)


def step_panels():
    P = "PLT_Desk"
    for name, fn, spec in (("PANEL_Left", panel_left, PANEL_LEFT),
                           ("PANEL_Right", panel_right, PANEL_RIGHT),
                           ("PANEL_Center", panel_center, dict(centre=(0.0, 1.2), angle=0))):
        bm = get(name, parent=P, role="panel")
        cx, cy = spec["centre"]
        put(bm, fn, Matrix.Translation((cx, cy, DZ)) @
            Matrix.Rotation(math.radians(spec["angle"]), 4, "Z"))


# ---------------------------------------------------------------- step 6: cube

CUBE = dict(cx=0.39, cy=-0.58, size=0.44, z0=0.88, edge=0.014)


def step_cube():
    bm = get("CUBE_Core", role="cube")
    cx, cy, s, z0, e = CUBE["cx"], CUBE["cy"], CUBE["size"], CUBE["z0"], CUBE["edge"]
    h = s / 2
    _box(bm, cx - h + e / 2, cx + h - e / 2, cy - h + e / 2, cy + h - e / 2,
         z0 + e / 2, z0 + s - e / 2, GLASS)
    for sx in (-1, 1):
        for sy in (-1, 1):
            x, y = cx + sx * (h - e / 2), cy + sy * (h - e / 2)
            strip(bm, x - e / 2, x + e / 2, y - e / 2, y + e / 2, z0, z0 + s)
    for z in (z0, z0 + s - e):
        for sy in (-1, 1):
            y = cy + sy * (h - e / 2)
            strip(bm, cx - h + e, cx + h - e, y - e / 2, y + e / 2, z, z + e)
        for sx in (-1, 1):
            x = cx + sx * (h - e / 2)
            strip(bm, x - e / 2, x + e / 2, cy - h + e, cy + h - e, z, z + e)

    # inner core: a vertical light line through a small glowing diamond.
    # A child of CUBE_Core (not named CUBE_Core*), so it rises with the cube.
    core = get("CORE_Glow", parent="CUBE_Core", role="accent")
    strip(core, cx - 0.007, cx + 0.007, cy - 0.007, cy + 0.007, z0 + 0.02, z0 + s - 0.02)
    put(core, lambda t: block(t, -0.048, 0.048, -0.048, 0.048, -0.048, 0.048, mat=ACCENT,
                              bevel=0.008, top=None, side=None),
        Matrix.Translation((cx, cy, z0 + s / 2)) @ Matrix.Rotation(math.radians(45), 4, "Z")
        @ Matrix.Rotation(math.radians(35.26), 4, "X"))

    # static socket the cube stands in: its lower 8 cm sit below the rim, so
    # on hover the cube visibly rises out of it
    base = get("BASE_Static")
    m, gap, rim = 0.07, 0.01, z0 + 0.08
    x0, x1, y0, y1 = cx - h - m, cx + h + m, cy - h - m, cy + h + m
    o0, o1, p0, p1 = cx - h - gap, cx + h + gap, cy - h - gap, cy + h + gap
    block(base, x0, x1, y0, y1, 0.80, z0, bevel=0.012, top=None, side=(0.02, -0.004))
    for bx0, bx1, by0, by1 in ((x0, x1, y0, p0), (x0, x1, p1, y1), (x0, o0, p0, p1), (o1, x1, p0, p1)):
        block(base, bx0, bx1, by0, by1, z0, rim, bevel=0.01, top=None, side=None)
    for sx0, sx1, sy0, sy1 in ((o0, o1, p0 - 0.004, p0), (o0, o1, p1, p1 + 0.004),
                               (o0 - 0.004, o0, p0, p1), (o1, o1 + 0.004, p0, p1)):
        strip(base, sx0, sx1, sy0, sy1, rim - 0.012, rim - 0.004)          # lit inner rim
    fbox(base, "y", -1, y0, cx - 0.06, cx + 0.06, 0.835, 0.847, 0.0, 0.004, ACCENT)


# ---------------------------------------------------------------- step 7: glow

def step_glow():
    base = get("BASE_Static")
    st = lambda *a: strip(base, *a)          # noqa: E731

    # underglow on the desk pedestal, just below PLT_Desk
    st(-1.1, 1.1, -0.054, -0.05, 1.105, 1.12)
    st(-1.104, -1.1, -0.05, 1.28, 1.105, 1.12)
    st(1.1, 1.104, -0.05, 1.28, 1.105, 1.12)

    # trench lines: desk -> courtyard -> between the front platforms, plus branches
    ct = 0.8
    st(-0.015, 0.015, -1.0, -0.08, ct - 0.003, ct + 0.003)
    st(-0.015, 0.015, -1.004, -0.998, Z0, ct)
    st(-0.015, 0.015, -2.0, -1.0, Z0, Z0 + 0.006)
    st(-2.0, 2.0, -1.035, -1.015, Z0, Z0 + 0.006)
    st(-1.495, -1.475, -2.0, -1.05, Z0, Z0 + 0.006)
    st(1.515, 1.535, -2.0, -1.05, Z0, Z0 + 0.006)
    st(0.015, 0.1, -0.595, -0.565, ct - 0.003, ct + 0.003)          # to the cube socket
    st(-0.28, -0.015, -0.765, -0.735, ct - 0.003, ct + 0.003)       # to the Architecture bridge
    node_box(base, 0.66, -0.93, 0.08, 0.08, ct, 0.1)                # corner node above GROWTH

    # vertical seams at the courtyard's front corners
    st(-0.745, -0.73, -1.004, -0.998, Z0, ct)
    st(0.715, 0.73, -1.004, -0.998, Z0, ct)

    # outer faces: left / right side blocks, back row, front fillers
    st(-2.004, -2.0, 0.39, 0.41, Z0, 0.98)
    st(-2.004, -2.0, -0.12, 1.32, 0.672, 0.688)
    st(2.0, 2.004, 0.44, 0.46, Z0, 0.92)
    st(2.0, 2.004, -0.12, 1.32, 0.632, 0.648)
    st(-1.95, -1.0, 2.0, 2.004, 0.692, 0.708)
    st(-0.85, 0.15, 2.0, 2.004, 0.832, 0.848)
    st(0.69, 0.71, 2.0, 2.004, Z0, 1.12)
    st(1.59, 1.61, 2.0, 2.004, Z0, 0.95)
    st(-1.98, -1.53, -1.924, -1.92, 0.232, 0.248)
    st(1.57, 1.98, -1.904, -1.9, 0.222, 0.238)

    # platform edge strips (they move with their platform)
    for name, p in PLATFORMS.items():
        x0, x1, y0, y1 = p["box"]
        z1 = p["top"]
        bm = get(name)
        if y0 < -1.5:                                        # front row: bottom glow
            strip(bm, x0 + 0.05, x1 - 0.05, y0 - 0.004, y0, Z0 + 0.016, Z0 + 0.028)
        else:                                                # mid row: inner top edge
            xi = x1 if x1 < 0 else x0 - 0.004
            strip(bm, xi, xi + 0.004, y0 + 0.05, y1 - 0.05, z1 - 0.05, z1 - 0.038)
            xo = x0 - 0.004 if x1 < 0 else x1
            strip(bm, xo, xo + 0.004, -0.62, -0.58, Z0, z1)
    g = get("PLT_Growth")
    strip(g, 1.5, 1.504, -1.95, -1.1, Z0 + 0.016, Z0 + 0.028)

    d = get("PLT_Desk")
    strip(d, -1.15, 1.15, -0.154, -0.15, DZ - 0.05, DZ - 0.038)
    strip(d, -1.204, -1.2, -0.1, 1.3, DZ - 0.05, DZ - 0.038)
    strip(d, 1.2, 1.204, -0.1, 1.3, DZ - 0.05, DZ - 0.038)
    put(get("DESK_Table"), lambda t: strip(t, -0.7, 0.7, 0.505, 0.52, DZ + 0.298, DZ + 0.305),
        DESK_M)
    strip(get("NODE_Desk_02"), 0.993, 1.007, 0.546, 0.55, DZ + 0.25, DZ + 0.33)

    # tower beacons, antennas and indicator slits
    for name, cx, cy, sx, sy, z0, h, beacon, antenna, slits in TOWERS:
        bm = get(name)
        z1 = z0 + h
        if beacon:
            b = min(sx, sy) * 0.4
            strip(bm, cx - b / 2, cx + b / 2, cy - b / 2, cy + b / 2, z1 - 0.008, z1 + 0.03)
        if antenna:
            ax = cx + sx * 0.3
            strip(bm, ax - 0.008, ax + 0.008, cy - 0.008, cy + 0.008, z1, z1 + 0.4, mat=BODY)
            strip(bm, ax - 0.014, ax + 0.014, cy - 0.014, cy + 0.014, z1 + 0.4, z1 + 0.428)
        yf = cy - sy / 2
        if h < TOWER_CHANNEL_MIN:                     # short towers keep plain slits
            for k in range(slits):
                x = cx + (k - (slits - 1) / 2) * 0.05
                strip(bm, x - 0.007, x + 0.007, yf - 0.004, yf, z1 - 0.28, z1 - 0.22)


# ---------------------------------------------------------------- step 8: screen

def step_screen():
    """Accent marks over the monitor UI (texture itself is hooked in build())."""
    if not os.path.exists(SCREEN_JSON):
        return
    with open(SCREEN_JSON) as fh:
        spec = json.load(fh)
    assert abs(spec["lit_w"] - LIT_W) < 1e-6 and abs(spec["lit_h"] - LIT_H) < 1e-6, \
        "screen-ui.json is stale: re-run scripts/make-about-screen.py"
    scr = get("SCREEN_Main")
    for a in spec["accents"]:
        s = -1 if a["u1"] <= 0.5 else 1
        def ux(u, s=s):
            return -(LIT_X0 + LIT_W) + u * 2 * LIT_W if s < 0 else LIT_X0 + (u - 0.5) * 2 * LIT_W
        z0 = SCREEN_ZB + LIT_Z0 + a["v0"] * LIT_H
        z1 = SCREEN_ZB + LIT_Z0 + a["v1"] * LIT_H
        put(scr, lambda t, a=a, ux=ux, z0=z0, z1=z1: strip(t, ux(a["u0"]), ux(a["u1"]),
                                                            -0.004, -0.0015, z0, z1),
            screen_matrix(s), uv=True)


# ---------------------------------------------------------------- step 9: surface detail

TOWER_CHANNEL_MIN = 0.7      # towers at least this tall get a lit channel


def step_detail():
    base = get("BASE_Static")

    # vents and access hatches on the faces the site's camera sees (-Y, +X),
    # plus a few on the left and back for the side / back views
    vent(base, "y", -1, -1.92, -1.755, 0.15, 0.3, 0.1)              # front-left filler
    vent(base, "y", -1, -1.9, 1.775, 0.145, 0.3, 0.1)               # front-right filler
    vent(base, "y", -1, -1.0, -0.44, 0.62, 0.26, 0.24)              # courtyard front
    hatch(base, "y", -1, -1.0, 0.45, 0.62, 0.3, 0.22)
    vent(base, "x", 1, 2.0, 0.2, 0.2, 0.36, 0.2)                    # right side block
    hatch(base, "x", 1, 2.0, 0.7, 0.49, 0.32, 0.2)
    vent(base, "x", 1, 2.0, 1.15, 0.79, 0.26, 0.16)
    vent(base, "x", -1, -2.0, 0.15, 0.2, 0.36, 0.2)                 # left side block
    hatch(base, "x", -1, -2.0, 0.65, 0.52, 0.32, 0.22)
    vent(base, "y", 1, 2.0, -0.62, 0.25, 0.4, 0.24)                 # back row
    hatch(base, "y", 1, 2.0, -0.08, 0.63, 0.3, 0.26)
    vent(base, "y", 1, 2.0, 0.95, 0.24, 0.3, 0.2)
    vent(base, "y", 1, 2.0, -1.72, 0.2, 0.36, 0.18)

    # platform sides (these parts go to the platforms' TRIM_ / GLOW_ children)
    vent(get("PLT_Leadership"), "y", -1, -2.0, -0.27, 0.195, 0.3, 0.14)
    hatch(get("PLT_Growth"), "y", -1, -2.0, 0.42, 0.17, 0.3, 0.13)
    vent(get("PLT_Growth"), "y", -1, -2.0, 1.15, 0.17, 0.4, 0.12)
    vent(get("PLT_Development"), "x", 1, 2.0, -0.8, 0.39, 0.24, 0.42)
    hatch(get("PLT_Development"), "x", 1, 2.0, -0.4, 0.39, 0.26, 0.3)
    vent(get("PLT_Architecture"), "x", -1, -2.0, -0.8, 0.42, 0.24, 0.42)
    vent(get("PLT_Desk"), "x", 1, 1.2, 0.95, 1.29, 0.4, 0.1)
    vent(get("PLT_Desk"), "x", -1, -1.2, 0.3, 1.29, 0.4, 0.1)

    # lit channels up the tall towers (front face, and the back face on the back row)
    for name, cx, cy, sx, sy, z0, h, *_ in TOWERS:
        if h < TOWER_CHANNEL_MIN:
            continue
        bm = get(name)
        lights = 2 if h < 1.2 else 3
        channel(bm, "y", -1, cy - sy / 2, cx, z0 + 0.08, z0 + h - 0.12, lights)
        if cy > 1.3:
            channel(bm, "y", 1, cy + sy / 2, cx, z0 + 0.08, z0 + h - 0.12, lights)
        if cx > 0.5:                                   # right faces face the site camera
            channel(bm, "x", 1, cx + sx / 2, cy, z0 + 0.08, z0 + h - 0.12, lights)


# ---------------------------------------------------------------- step 10: bridges

def step_bridges():
    """Raised beams across the courtyard (static, part of BASE_Static).

    An L-beam leaves ARCHITECTURE's inner face, crosses toward the centre and
    turns to the courtyard's front edge above LEADERSHIP, standing on a lit
    foot. A second beam runs from the centre to FRONTEND (PLT_Development), its top edge lit.
    Each stops 1 cm short of the platform it points at, so lifting clears it.
    """
    b = get("BASE_Static")
    g = (0.02, 0.005, 0.004)
    top0, top1 = 0.92, 1.08

    # Architecture L
    block(b, -0.79, -0.27, -0.55, -0.34, top0, top1, bevel=0.018, groove=g, xcuts=(-0.53,),
          side=(0.02, -0.004))
    block(b, -0.48, -0.27, -0.98, -0.55, top0, top1, bevel=0.018, groove=g, ycuts=(-0.76,),
          side=(0.02, -0.004))
    block(b, -0.45, -0.30, -0.52, -0.37, 0.80, top0, bevel=0.01, top=None, side=None)
    block(b, -0.47, -0.28, -0.97, -0.81, 0.80, top0, bevel=0.012, top=None, side=None)
    fbox(b, "y", -1, -0.55, -0.76, -0.50, 0.935, 0.947, 0.0, 0.004, ACCENT)   # underglow lines
    fbox(b, "x", 1, -0.27, -0.95, -0.58, 0.935, 0.947, 0.0, 0.004, ACCENT)
    fbox(b, "y", -1, -0.98, -0.45, -0.30, 0.96, 1.05, 0.0, 0.004, ACCENT)     # end cap
    for axis, s, plane, h0, h1 in (("y", -1, -0.97, -0.47, -0.28), ("y", 1, -0.81, -0.47, -0.28),
                                   ("x", -1, -0.47, -0.97, -0.81), ("x", 1, -0.28, -0.97, -0.81)):
        fbox(b, axis, s, plane, h0, h1, 0.80, 0.814, 0.0, 0.004, ACCENT)        # lit foot

    # Development beam
    block(b, 0.10, 0.77, -0.27, -0.15, 0.90, 1.0, bevel=0.016, groove=g, xcuts=(0.43,),
          side=(0.02, -0.004))
    block(b, 0.10, 0.22, -0.27, -0.15, 0.80, 0.90, bevel=0.01, top=None, side=None)
    block(b, 0.50, 0.58, -0.25, -0.17, 0.80, 0.90, bevel=0.008, top=None, side=None)
    fbox(b, "y", -1, -0.27, 0.13, 0.75, 0.981, 0.991, 0.0, 0.004, ACCENT)     # lit top edge
    fbox(b, "x", -1, 0.10, -0.25, -0.17, 0.83, 0.97, 0.0, 0.004, ACCENT)       # end cap
    strip(b, 0.70, 0.745, -0.235, -0.185, 1.0, 1.03)                           # end light

    # small T-post node in the courtyard, lit at its foot
    block(b, -0.145, -0.095, -0.925, -0.875, 0.8, 0.97, bevel=0.006, top=None, side=None)
    block(b, -0.19, -0.05, -0.97, -0.83, 0.97, 0.995, bevel=0.008, top=(0.02, -0.004),
          top_mat=ACCENT, side=None)
    strip(b, -0.16, -0.08, -0.94, -0.86, 0.8, 0.81)


# ---------------------------------------------------------------- step 11: under-desk glow

def step_underglow():
    """Light spilling from under PLT_Desk: a slatted front on its pedestal with
    lit gaps, lit corners, and a glow line on the floor in front (all static)."""
    b = get("BASE_Static")
    yf, zt = -0.05, DESK_Z0 - 0.02
    x = -1.05
    while x < 1.06:                                             # vertical fins
        strip(b, x - 0.011, x + 0.011, yf - 0.03, yf, 0.80, zt, mat=BODY)
        x += 0.075
    for xs in (-0.9375, -0.6375, -0.3375, -0.0375, 0.2625, 0.5625, 0.8625):
        strip(b, xs - 0.006, xs + 0.006, yf - 0.006, yf, 0.80, zt)  # lit gaps between fins
    for sx in (-1, 1):                                          # lit pedestal corners
        xc = sx * 1.1
        a, c = sorted((xc, xc + sx * 0.004))
        strip(b, a, c, -0.05, -0.03, Z0, zt)
        strip(b, xc - 0.012 if sx > 0 else xc - 0.004, xc + 0.004 if sx > 0 else xc + 0.012,
              -0.054, -0.05, Z0, zt)
    strip(b, -0.7, 0.7, -0.098, -0.088, 0.8, 0.806)            # floor glow line


# ---------------------------------------------------------------- step 12: what each stop is about

def top_text(bm, body, size, x, y, z, mat=LABEL, max_w=None, spacing=1.15):
    """Flat text lying on a top face, read from the front (baseline along +X,
    letters' tops toward +Y), centred on (x, y) at height z."""
    t = text_bm(body, size, spacing)
    xs = [v.co.x for v in t.verts]
    ys = [v.co.y for v in t.verts]
    w = max(xs) - min(xs)
    if max_w and w > max_w:
        bmesh.ops.scale(t, vec=(max_w / w,) * 3, verts=t.verts)
        xs = [v.co.x for v in t.verts]
        ys = [v.co.y for v in t.verts]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    for f in t.faces:
        f.material_index = mat
    bmesh.ops.translate(t, vec=(x - cx, y - cy, z), verts=t.verts)
    merge(bm, t)
    t.free()


def flat_line(bm, pts, w=0.008, z=0.0, h=0.004, mat=ACCENT):
    """Glowing connector lying on a surface: axis-aligned segments through pts."""
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        xa, xb = sorted((x0, x1))
        ya, yb = sorted((y0, y1))
        strip(bm, xa - w / 2, xb + w / 2, ya - w / 2, yb + w / 2, z, z + h, mat)


def cone(bm, cx, cy, z0, z1, r0, r1, segs=12, mat=BODY):
    t = bmesh.new()
    m = Matrix.Translation((cx, cy, (z0 + z1) / 2))
    try:
        bmesh.ops.create_cone(t, cap_ends=True, cap_tris=False, segments=segs,
                              radius1=r0, radius2=r1, depth=z1 - z0, matrix=m)
    except TypeError:
        bmesh.ops.create_cone(t, cap_ends=True, cap_tris=False, segments=segs,
                              diameter1=r0, diameter2=r1, depth=z1 - z0, matrix=m)
    for f in t.faces:
        f.material_index = mat
    merge(bm, t)
    t.free()


def ball(bm, cx, cy, cz, r, mat=BODY):
    t = bmesh.new()
    m = Matrix.Translation((cx, cy, cz))
    try:
        bmesh.ops.create_uvsphere(t, u_segments=12, v_segments=7, radius=r, matrix=m)
    except TypeError:
        bmesh.ops.create_uvsphere(t, u_segments=12, v_segments=7, diameter=r, matrix=m)
    for f in t.faces:
        f.material_index = mat
    merge(bm, t)
    t.free()


# --- Systems Architecture: the system drawn before it is built. A blueprint
# sheet on a grid, services laid out like a diagram (client -> API -> three
# services -> data), joined by glowing connectors, and a title block that
# says PLAN FIRST.

ARCH_Z = 1.12 + 0.02           # top of the blueprint sheet on PLT_Architecture


def step_architecture():
    P = "PLT_Architecture"
    bm = get("ARCH_Blueprint", parent=P, role="prop")
    z = ARCH_Z
    x0, x1, y0, y1 = -1.93, -0.87, -0.94, -0.26
    block(bm, x0, x1, y0, y1, z - 0.02, z, mat=RECESS, bevel=0.006, top=None, side=None)
    # dot grid (long thin lines shimmer as the camera moves), inside a border
    d = 0.0035
    gx = x0 + 0.05
    while gx < x1 - 0.03:
        gy = y0 + 0.05
        while gy < y1 - 0.03:
            strip(bm, gx - d / 2, gx + d / 2, gy - d / 2, gy + d / 2, z, z + 0.001, LABEL)
            gy += 0.06
        gx += 0.06
    sweep(bm, [(x0 + 0.02, y0 + 0.02, z + 0.001), (x1 - 0.02, y0 + 0.02, z + 0.001),
               (x1 - 0.02, y1 - 0.02, z + 0.001), (x0 + 0.02, y1 - 0.02, z + 0.001)],
          0.005, 0.002, (0, 0, 1), closed=True, mat=LABEL)

    def node(cx, cy, w, d, h, word):
        block(bm, cx - w / 2, cx + w / 2, cy - d / 2, cy + d / 2, z, z + h, bevel=0.008,
              top=None, side=None)
        strip(bm, cx - w / 2 + 0.02, cx + w / 2 - 0.02, cy - d / 2 - 0.0035, cy - d / 2 + 0.002,
              z + h * 0.35, z + h * 0.35 + 0.008)                            # lit status line
        e, zt = 0.008, z + h + 0.001                                        # drawn box outline
        xa, xb, ya, yb = cx - w / 2 + e, cx + w / 2 - e, cy - d / 2 + e, cy + d / 2 - e
        sweep(bm, [(xa, ya, zt), (xb, ya, zt), (xb, yb, zt), (xa, yb, zt)], 0.004, 0.002,
              (0, 0, 1), closed=True, mat=LABEL)
        top_text(bm, word, 0.034, cx, cy, z + h + 0.0006, max_w=w - 0.03)

    def store(cx, cy, r, h, word):
        cylinder(bm, cx, cy, z, z + h, r, segs=20)
        for zz in (z + h * 0.33, z + h * 0.66):                             # disk bands
            cylinder(bm, cx, cy, zz - 0.003, zz + 0.003, r + 0.002, segs=20, mat=RECESS)
        ring = arc(cx, cy, r - 0.008, r - 0.008, 0, 360, 24)[:-1]          # (x, _, y) points
        sweep(bm, [(px, py, z + h + 0.001) for px, _, py in ring], 0.004, 0.002, (0, 0, 1),
              closed=True, mat=LABEL)
        top_text(bm, word, 0.03, cx, cy, z + h + 0.0006, max_w=r * 1.7)

    yb, ym, yf = -0.40, -0.60, -0.80
    node(-1.79, ym, 0.17, 0.13, 0.05, "CLIENT")
    node(-1.53, ym, 0.15, 0.24, 0.08, "API")
    for yy, word in ((yb, "AUTH"), (ym, "CORE"), (yf, "JOBS")):
        node(-1.25, yy, 0.17, 0.12, 0.11, word)
    store(-1.01, -0.49, 0.065, 0.13, "DB")
    store(-1.01, -0.73, 0.055, 0.09, "CACHE")

    # connectors: client -> API -> bus -> services -> bus -> stores
    zc = z + 0.0008
    flat_line(bm, [(-1.705, ym), (-1.605, ym)], z=zc)
    flat_line(bm, [(-1.455, ym), (-1.375, ym)], z=zc)
    flat_line(bm, [(-1.375, yb), (-1.375, yf)], z=zc)
    for yy in (yb, yf):
        flat_line(bm, [(-1.375, yy), (-1.335, yy)], z=zc)
    flat_line(bm, [(-1.375, ym), (-1.335, ym)], z=zc)
    flat_line(bm, [(-1.165, yb), (-1.115, yb), (-1.115, yf), (-1.165, yf)], z=zc)
    flat_line(bm, [(-1.165, ym), (-1.115, ym)], z=zc)
    flat_line(bm, [(-1.115, -0.49), (-1.075, -0.49)], z=zc)
    flat_line(bm, [(-1.115, -0.73), (-1.065, -0.73)], z=zc)
    for px, py in ((-1.375, ym), (-1.115, ym)):                            # junctions
        strip(bm, px - 0.011, px + 0.011, py - 0.011, py + 0.011, zc, zc + 0.006)

    # title block, bottom-left of the sheet, the way a drawing is signed off
    tx0, tx1, ty0, ty1 = -1.91, -1.68, -0.92, -0.84
    sweep(bm, [(tx0, ty0, z + 0.001), (tx1, ty0, z + 0.001), (tx1, ty1, z + 0.001),
               (tx0, ty1, z + 0.001)], 0.004, 0.002, (0, 0, 1), closed=True, mat=LABEL)
    strip(bm, tx0 + 0.014, tx0 + 0.03, (ty0 + ty1) / 2 - 0.008, (ty0 + ty1) / 2 + 0.008,
          z, z + 0.003)
    top_text(bm, "PLAN FIRST", 0.026, (tx0 + 0.04 + tx1) / 2, (ty0 + ty1) / 2, z + 0.0008,
             max_w=tx1 - tx0 - 0.06)


# --- Team Leadership: lead by doing. The lead walks out in front carrying
# the same block as everyone, the team follows in formation, along a lit lane
# toward a LIVE marker (the deploy it all ends in).

LEAD_Z = 0.64                   # top of PLT_Leadership


def figure(bm, x, y, z, s=1.0, lead=False):
    """A stylised person (base, body, collar, head) holding a block overhead.
    Light (MAT_Label) so the people read against the dark slab."""
    cylinder(bm, x, y, z, z + 0.012 * s, 0.036 * s, segs=16, mat=BODY)
    cone(bm, x, y, z + 0.012 * s, z + 0.118 * s, 0.032 * s, 0.017 * s, segs=14, mat=LABEL)
    cylinder(bm, x, y, z + 0.112 * s, z + 0.124 * s, 0.026 * s, segs=14,
             mat=ACCENT if lead else BODY)
    ball(bm, x, y, z + 0.150 * s, 0.025 * s, mat=LABEL)
    for sy in (-1, 1):                                                   # arms up
        ya = y + sy * 0.024 * s
        strip(bm, x - 0.006 * s, x + 0.006 * s, ya - 0.006 * s, ya + 0.006 * s,
              z + 0.105 * s, z + 0.2 * s, LABEL)
    c = 0.034 * s
    block(bm, x - c, x + c, y - c, y + c, z + 0.198 * s, z + 0.198 * s + 2 * c, bevel=0.005,
          top=(0.008, -0.003), top_mat=ACCENT if lead else LABEL, side=None)


def step_leadership():
    P = "PLT_Leadership"
    bm = get("LEAD_Team", parent=P, role="prop")
    z = LEAD_Z
    yl = -1.51
    # the lane, with chevrons pointing to where it goes
    block(bm, -1.38, -0.34, yl - 0.07, yl + 0.07, z, z + 0.008, mat=RECESS, bevel=0.004,
          top=None, side=None)
    for xc in (-0.50, -0.43):
        sweep(bm, [(xc - 0.022, yl + 0.035, z + 0.01), (xc + 0.012, yl, z + 0.01),
                   (xc - 0.022, yl - 0.035, z + 0.01)], 0.009, 0.003, (0, 0, 1))
    # LIVE marker at the lane's end: a post and a sign facing the viewer
    mx, my = -0.24, -1.44
    block(bm, mx - 0.018, mx + 0.018, my - 0.018, my + 0.018, z, z + 0.24, bevel=0.005,
          top=None, side=None)
    block(bm, mx - 0.12, mx + 0.12, my - 0.02, my + 0.0, z + 0.2, z + 0.31, bevel=0.006,
          top=None, side=None)
    fbox(bm, "y", -1, my - 0.02, mx - 0.108, mx + 0.108, z + 0.212, z + 0.298, -0.002, 0.001,
         RECESS)
    fbox(bm, "y", -1, my - 0.02, mx - 0.09, mx - 0.06, z + 0.24, z + 0.27, 0.0, 0.004, ACCENT)
    place_text(bm, "LIVE", 0.05, Matrix.Translation((mx - 0.04, my - 0.0245, z + 0.232)),
               max_w=0.13)
    strip(bm, mx - 0.11, mx - 0.096, yl - 0.07, yl + 0.07, z + 0.008, z + 0.011)  # finish line

    figure(bm, -0.66, yl, z + 0.008, 1.5, lead=True)
    for fx, fy in ((-0.92, yl + 0.15), (-0.92, yl - 0.15), (-1.18, yl + 0.29), (-1.18, yl - 0.29)):
        figure(bm, fx, fy, z, 1.25)


# --- Frontend Standards: a design-system board facing the stop's camera,
# showing the standard every project starts from: type scale, buttons and an
# input, colour swatches, cards and the layout grid, one tile snapping in.

FE_W, FE_H = 1.04, 0.64
FE_M = Matrix.Translation((1.39, -0.6, 1.06 + 0.085)) @ Matrix.Rotation(math.radians(-10), 4, "X")
FY = -0.003                     # board face (local y); marks stand proud of it


def fe_rect(t, u0, u1, v0, v1, mat, y0=FY - 0.002, y1=FY):
    strip(t, u0, u1, y0, y1, v0, v1, mat)


def fe_outline(t, u0, u1, v0, v1, w=0.005, r=0.012, mat=LABEL, y=FY - 0.0015):
    pts = rrect((u0 + u1) / 2, u1 - u0, v1 - v0, r, v0, segs=3)
    sweep(t, [(px, y, pz) for px, pz in pts], w, 0.003, (0, 1, 0), closed=True, mat=mat)


def fe_fill(t, u0, u1, v0, v1, mat, r=0.012, y=FY - 0.003):
    pts = rrect((u0 + u1) / 2, u1 - u0, v1 - v0, r, v0, segs=3)
    t.faces.new([t.verts.new((px, y, pz)) for px, pz in pts]).material_index = mat


def fe_text(t, body, size, u, v, max_w=None, y=FY - 0.004):
    place_text(t, body, size, Matrix.Translation((u, y, v)), max_w=max_w, spacing=1.12)


def board(t):
    hw = FE_W / 2
    # stand: two legs behind, and the frame
    for lx in (-0.36, 0.36):
        block(t, lx - 0.02, lx + 0.02, 0.012, 0.05, -0.12, 0.05, bevel=0.005, top=None, side=None)
    block(t, -hw, hw, 0.0, 0.03, 0.0, FE_H, bevel=0.01, top=None, side=None)
    fe_rect(t, -hw + 0.02, hw - 0.02, 0.02, FE_H - 0.02, RECESS, y0=FY, y1=0.0)
    strip(t, -hw + 0.06, hw - 0.06, -0.001, 0.0, 0.006, 0.012)            # lit foot line

    # header
    fe_text(t, "DESIGN SYSTEM", 0.03, -hw + 0.045, FE_H - 0.07, max_w=0.36)
    for i, m in enumerate((LABEL, BODY, ACCENT)):
        u = hw - 0.06 - i * 0.03
        fe_fill(t, u - 0.009, u + 0.009, FE_H - 0.07, FE_H - 0.052, m, r=0.009)
    fe_rect(t, -hw + 0.045, hw - 0.045, FE_H - 0.094, FE_H - 0.09, LABEL)

    def caption(word, u, v):
        fe_text(t, word, 0.02, u, v, max_w=0.2)

    top0, top1 = 0.30, 0.50                     # upper row of modules
    # type scale
    ua = -hw + 0.045
    caption("TYPE", ua, top1 - 0.005)
    fe_text(t, "Aa", 0.12, ua, top0 + 0.065, max_w=0.16)
    fe_text(t, "Heading", 0.042, ua + 0.15, top0 + 0.1, max_w=0.13)
    fe_text(t, "Body text", 0.026, ua + 0.15, top0 + 0.06, max_w=0.11)
    fe_text(t, "Caption", 0.018, ua + 0.15, top0 + 0.028, max_w=0.09)

    # buttons + input
    ub = -0.17
    caption("BUTTONS", ub, top1 - 0.005)
    fe_fill(t, ub, ub + 0.15, top0 + 0.115, top0 + 0.165, ACCENT, r=0.018)
    fe_text(t, "PRIMARY", 0.022, ub + 0.028, top0 + 0.132, max_w=0.1, y=FY - 0.006)
    fe_outline(t, ub + 0.17, ub + 0.32, top0 + 0.115, top0 + 0.165, r=0.018)
    fe_text(t, "GHOST", 0.022, ub + 0.21, top0 + 0.132, max_w=0.1)
    fe_outline(t, ub, ub + 0.32, top0 + 0.02, top0 + 0.08, r=0.01)
    fe_rect(t, ub + 0.02, ub + 0.13, top0 + 0.044, top0 + 0.056, BODY)
    fe_rect(t, ub + 0.145, ub + 0.149, top0 + 0.032, top0 + 0.068, ACCENT)  # caret

    # colour swatches: accent, text, surface, and the outlined background
    uc = 0.225
    caption("COLOUR", uc, top1 - 0.005)
    for i in range(4):
        u = uc + i * 0.062
        if i < 3:
            fe_fill(t, u, u + 0.05, top0 + 0.05, top0 + 0.15, (ACCENT, LABEL, BODY)[i], r=0.01)
        else:
            fe_outline(t, u, u + 0.05, top0 + 0.05, top0 + 0.15, r=0.01)
        fe_rect(t, u, u + 0.036, top0 + 0.02, top0 + 0.03, LABEL)

    bot0, bot1 = 0.04, 0.25                     # lower row
    # cards
    caption("CARDS", ua, bot1 - 0.005)
    for i in range(2):
        u0 = ua + i * 0.235
        u1 = u0 + 0.21
        fe_outline(t, u0, u1, bot0, bot1 - 0.03, w=0.004, r=0.014)
        fe_fill(t, u0 + 0.014, u1 - 0.014, bot0 + 0.075, bot1 - 0.045, GLASS, r=0.008,
                y=FY - 0.0045)                                          # image, frosted
        fe_rect(t, u0 + 0.014, u0 + 0.15, bot0 + 0.045, bot0 + 0.058, LABEL, y0=FY - 0.006,
                y1=FY - 0.0035)
        fe_rect(t, u0 + 0.014, u0 + 0.1, bot0 + 0.02, bot0 + 0.03, LABEL, y0=FY - 0.006,
                y1=FY - 0.0035)
        fe_fill(t, u1 - 0.04, u1 - 0.016, bot0 + 0.018, bot0 + 0.034, ACCENT, r=0.008,
                y=FY - 0.0045)

    # layout grid: six columns, the last slot waiting for the tile in front
    ug0, ug1 = 0.0, hw - 0.045
    caption("GRID", ug0, bot1 - 0.005)
    n, gut = 6, 0.012
    cw = (ug1 - ug0 - gut * (n - 1)) / n
    for i in range(n):
        u = ug0 + i * (cw + gut)
        if i < n - 1:
            fe_fill(t, u, u + cw, bot0, bot1 - 0.03, GLASS, r=0.004)
        else:
            fe_outline(t, u, u + cw, bot0, bot1 - 0.03, w=0.004, r=0.004, mat=ACCENT)
    # the loose tile, just in front of its slot, about to snap in
    u = ug0 + (n - 1) * (cw + gut)
    block(t, u + 0.012, u + cw + 0.012, -0.075, -0.06, bot0 + 0.03, bot1, bevel=0.003,
          top=None, side=None)
    fe_outline(t, u + 0.016, u + cw + 0.008, bot0 + 0.034, bot1 - 0.004, w=0.003, r=0.004,
               y=-0.0765)
    strip(t, u + 0.02, u + cw + 0.004, -0.077, -0.075, bot1 - 0.035, bot1 - 0.025, LABEL)
    strip(t, u + 0.02, u + cw - 0.01, -0.077, -0.075, bot1 - 0.055, bot1 - 0.047, LABEL)


def step_frontend():
    put(get("FE_Board", parent="PLT_Development", role="prop"), board, FE_M)


def step_subjects():
    step_architecture()
    step_leadership()
    step_frontend()


STEPS = [step_base, step_platforms, step_desk, step_towers, step_panels, step_cube, step_glow,
         step_screen, step_detail, step_bridges, step_underglow, step_subjects]


# ---------------------------------------------------------------- viewport

VIEWS = {   # view_rotation euler (deg), perspective?, look-at z, distance
    "front": ((78, 0, 0), False, 1.55, 9.6),
    "left": ((78, 0, -90), False, 1.55, 9.6),
    "right": ((78, 0, 90), False, 1.55, 9.6),
    "back": ((78, 0, 180), False, 1.55, 9.6),
    "top": ((20, 0, 0), False, 1.0, 11.5),
    "persp": ((60, 0, 35), True, 1.3, 11.5),
    # the site's camera: three.js CAM_DIR (6, 5.2, 7) plus its resting yaw
    "site": ((60.6, 0, 47), True, 1.15, 10.5),
}


def view(name):
    rot, persp, lz, dist = VIEWS[name]
    for area in bpy.context.window.screen.areas:
        if area.type != "VIEW_3D":
            continue
        sp = area.spaces.active
        sp.shading.type = "RENDERED"
        sp.shading.use_compositor = "ALWAYS"
        sp.overlay.show_overlays = False
        r = sp.region_3d
        r.view_perspective = "PERSP" if persp else "ORTHO"
        r.view_rotation = Euler([math.radians(a) for a in rot]).to_quaternion()
        r.view_location = (0, 0, lz)
        r.view_distance = dist


# ---------------------------------------------------------------- entry points

def build(upto=None):
    sc = get_scene()
    model = get_coll(sc, MODEL_COLL)
    preview = get_coll(sc, PREVIEW_COLL)
    for c in (model, preview):
        for ob in list(c.all_objects):
            bpy.data.objects.remove(ob, do_unlink=True)
    for store in (bpy.data.meshes, bpy.data.lights, bpy.data.cameras, bpy.data.curves):
        for d in list(store):
            if d.users == 0 and (d.name.startswith(("BASE_", "PLT_", "TOWER_", "PANEL_", "CUBE_",
                                                     "NODE_", "LABEL_", "DASH_", "DESK_", "SCREEN_",
                                                     "AW_", "_txt", "ARCH_", "LEAD_", "FE_"))):
                store.remove(d)

    mats = make_materials()
    setup_world(sc)
    setup_render(sc)
    setup_preview_rig(sc, preview)
    BUILDERS.clear()
    steps = STEPS if upto is None else STEPS[:upto]
    for fn in steps:
        fn()
    if len(steps) == len(STEPS) or upto is None:
        hook_screen_texture(mats[SCREEN])
    objs = realize(model)
    return sc, objs


def export(path=GLB_OUT):
    """Export only AboutWorkspace (root + descendants) as a .glb, no preview rig."""
    sc = get_scene()
    root = bpy.data.objects[ROOT_NAME]
    keep = [root] + list(root.children_recursive)
    for ob in sc.objects:
        ob.select_set(ob in keep)
    bpy.context.view_layer.objects.active = root
    os.makedirs(os.path.dirname(path), exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=path, export_format="GLB", use_selection=True, use_active_scene=True,
        export_yup=True, export_apply=True, export_extras=True,
        export_materials="EXPORT", export_image_format="AUTO", export_texcoords=True,
        export_normals=True, export_tangents=False, export_animations=False,
        export_draco_mesh_compression_enable=False, export_lights=False, export_cameras=False)
    for ob in sc.objects:
        ob.select_set(False)
    return path, os.path.getsize(path)
