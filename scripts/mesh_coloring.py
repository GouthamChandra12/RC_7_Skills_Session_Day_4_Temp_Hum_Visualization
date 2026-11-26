# Colour a mesh by sensor readings. The sensor points come straight from Rhino.
# Works in the GhPython Script component (Rhino 7, and Rhino 8 legacy GhPython)
# and in the Rhino 8 Python 3 Script component.
#
# Inputs (name them exactly like this):
#   mesh      Mesh      item   the model surface
#   pts       Point3d   LIST   (right-click: List Access) sensor points in order: 1st point = sensor A, 2nd = B, ...
#   log_path  str       item   the CSV written by the ESP32
#   row       int       item   which row of the log to show (slider)
#   quantity  str       item   "temp" or "hum"                 (optional, default temp)
#   scale     str       item   "log", "now" or "fixed"         (optional, default log)
#   lo, hi    float     item   colour range, used when scale is "fixed"
#   power     float     item   IDW power                       (optional, default 2)
#   palette   str       item   colour scheme by name: auto, heat, humidity, viridis, plasma,
#                              coolwarm, grey                  (optional, default auto)
#   colors    Colour    LIST   your own colours, lowest value first, at least 2 (optional, overrides palette)
#   flip      bool      item   True reverses the colours       (optional)
# Outputs:
#   mesh_out, pts_out, labels, legend, legend_pts, legend_labels, time_label, stats, info
import csv, math, os, re
import Rhino.Geometry as rg
import System.Drawing as sd
import scriptcontext as sc


# ---------------------------------------------------------------- the log
def to_float(s):
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return None if v != v else v


def open_csv(path):
    try:
        return open(path, "r", newline="", encoding="utf-8-sig")      # Python 3
    except Exception:
        return open(path, "rb")                                       # IronPython 2.7


def read_log(path):
    with open_csv(path) as f:
        rd = csv.DictReader(f)
        ids = []
        for c in rd.fieldnames:
            m = re.match(r"temp(\w+)_C$", c)
            if m:
                ids.append(m.group(1))
        times, temp, hum = [], dict((s, []) for s in ids), dict((s, []) for s in ids)
        for r in rd:
            times.append(r["time"])
            for s in ids:
                temp[s].append(to_float(r.get("temp%s_C" % s)))
                hum[s].append(to_float(r.get("hum%s_pct" % s)))
    return ids, times, temp, hum


def load(path):
    key = (path, os.path.getmtime(path))
    cached = sc.sticky.get("rc7_log_cache")
    if cached and cached[0] == key:
        return cached[1]
    data = read_log(path)
    sc.sticky["rc7_log_cache"] = (key, data)
    return data


# ---------------------------------------------------------------- interpolation and colour
def idw(p, samples, power):
    num = den = 0.0
    for (sx, sy, sz), v in samples:
        d2 = (p[0] - sx) ** 2 + (p[1] - sy) ** 2 + (p[2] - sz) ** 2
        if d2 < 1e-9:
            return v
        w = 1.0 / d2 ** (power / 2.0)
        num += w * v
        den += w
    return num / den


RAMP_TEMP = [(0.00, (49, 54, 149)), (0.25, (69, 117, 180)), (0.50, (255, 255, 191)),
             (0.75, (244, 109, 67)), (1.00, (165, 0, 38))]        # blue -> cream -> red
RAMP_HUM = [(0.00, (246, 196, 69)), (0.50, (176, 181, 196)), (1.00, (26, 38, 105))]   # yellow -> navy


PALETTES = {
    "heat": RAMP_TEMP,
    "humidity": RAMP_HUM,
    "viridis": [(0.00, (68, 1, 84)), (0.25, (59, 82, 139)), (0.50, (33, 145, 140)),
                (0.75, (94, 201, 98)), (1.00, (253, 231, 37))],
    "plasma": [(0.00, (13, 8, 135)), (0.25, (126, 3, 168)), (0.50, (204, 71, 120)),
               (0.75, (248, 149, 64)), (1.00, (240, 249, 33))],
    "coolwarm": [(0.00, (59, 76, 192)), (0.50, (221, 221, 221)), (1.00, (180, 4, 38))],
    "grey": [(0.00, (25, 25, 25)), (1.00, (240, 240, 240))],
}
ALIASES = {"gray": "grey", "temp": "heat", "temperature": "heat", "hum": "humidity",
           "blue-red": "heat", "yellow-navy": "humidity", "diverging": "coolwarm"}


def pick_ramp(use_hum, palette, colors, flip):
    """Returns (ramp, name). A custom list of colours wins over a palette name."""
    if colors is not None and not isinstance(colors, (list, tuple)):
        colors = [colors]
    if colors:
        cols = [getattr(c, "Value", c) for c in colors]
        if len(cols) < 2:
            raise ValueError("'colors' needs at least two colours (lowest value first).")
        ramp = [(float(i) / (len(cols) - 1), (int(c.R), int(c.G), int(c.B))) for i, c in enumerate(cols)]
        name = "your %d colours" % len(cols)
    else:
        name = str(palette).strip().lower() if palette else "auto"
        name = ALIASES.get(name, name)
        if name == "auto":
            name = "humidity" if use_hum else "heat"
        if name not in PALETTES:
            raise ValueError("Unknown palette '%s'. Choose one of: auto, %s." % (palette, ", ".join(sorted(PALETTES))))
        ramp = PALETTES[name]
    if flip:
        ramp = [(1.0 - u, c) for u, c in reversed(ramp)]
        name += " (flipped)"
    return ramp, name


def ramp_rgb(ramp, u):
    u = max(0.0, min(1.0, u))
    for (u0, c0), (u1, c1) in zip(ramp, ramp[1:]):
        if u <= u1:
            k = (u - u0) / (u1 - u0)
            return tuple(int(round(a + (b - a) * k)) for a, b in zip(c0, c1))
    return ramp[-1][1]


def paint(mesh, samples, power, lo, hi, ramp):
    m = mesh.DuplicateMesh()
    m.VertexColors.Clear()
    span = (hi - lo) or 1.0
    for i in range(m.Vertices.Count):
        v = m.Vertices[i]
        val = idw((v.X, v.Y, v.Z), samples, power)
        r, g, b = ramp_rgb(ramp, (val - lo) / span)
        m.VertexColors.Add(sd.Color.FromArgb(r, g, b))
    return m


def make_legend(mesh, lo, hi, unit, ramp):
    bb = mesh.GetBoundingBox(True)
    dx, dy = bb.Max.X - bb.Min.X, bb.Max.Y - bb.Min.Y
    x = bb.Max.X + 0.08 * dx
    y0 = bb.Min.Y
    w = 0.05 * max(dx, dy)
    n = 24
    leg = rg.Mesh()
    for i in range(n + 1):
        z = bb.Min.Z + (bb.Max.Z - bb.Min.Z) * float(i) / n
        r, g, b = ramp_rgb(ramp, float(i) / n)
        leg.Vertices.Add(x, y0, z)
        leg.Vertices.Add(x, y0 + w, z)
        leg.VertexColors.Add(sd.Color.FromArgb(r, g, b))
        leg.VertexColors.Add(sd.Color.FromArgb(r, g, b))
    for i in range(n):
        leg.Faces.AddFace(2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2)
    texts, pos = [], []
    for u in (0.0, 0.5, 1.0):
        z = bb.Min.Z + (bb.Max.Z - bb.Min.Z) * u
        texts.append("%.1f %s" % (lo + (hi - lo) * u, unit))
        pos.append(rg.Point3d(x, y0 + w * 1.4, z))
    return leg, texts, pos


def snap(msh, p):
    """Moves a point onto the closest spot on the mesh."""
    q = msh.ClosestPoint(p)
    return q if (q is not None and q.IsValid) else p


# ---------------------------------------------------------------- main
for _name in ("palette", "colors", "flip"):     # these inputs are optional: older components do not have them yet
    if _name not in globals():
        globals()[_name] = None

if mesh is None:
    raise ValueError("Plug your mesh into the 'mesh' input.")
if not pts:
    raise ValueError("Plug your sensor points into 'pts' (right-click the input and choose List Access).")
if row is None:
    row = 0
if power is None:
    power = 2.0
use_hum = quantity is not None and str(quantity).strip().lower().startswith("h")
unit = "%" if use_hum else "C"
ramp, ramp_name = pick_ramp(use_hum, palette, colors, flip)
mode = (str(scale).strip().lower() if scale else "log")

all_ids, times, temp, hum = load(log_path)
data = hum if use_hum else temp
pts = list(pts)
if len(pts) > len(all_ids):
    raise ValueError("You plugged in %d points but the log only has %d sensors (%s)."
                     % (len(pts), len(all_ids), ", ".join(all_ids)))
ids = all_ids[:len(pts)]
row = max(0, min(len(times) - 1, int(row)))

pts_out = [snap(mesh, p) for p in pts]
now = [(s, data[s][row]) for s in ids]
samples = [((q.X, q.Y, q.Z), v) for q, (_, v) in zip(pts_out, now) if v is not None]

log_vals = [v for s in ids for v in data[s] if v is not None]
cur = [v for _, v in now if v is not None]
if mode == "fixed" and lo is not None and hi is not None:
    a, b = lo, hi
elif mode == "now" and cur:
    a, b = min(cur), max(cur)
else:
    mode = "log"
    a, b = min(log_vals), max(log_vals)

labels = ["%s  %s" % (s, "no data" if v is None else "%.1f %s" % (v, unit)) for s, v in now]
time_label = "%s   (row %d of %d)" % (times[row], row, len(times) - 1)

if samples:
    mesh_out = paint(mesh, samples, power, a, b, ramp)
    vals = [v for _, v in samples]
    stats = "min %.1f / mean %.1f / max %.1f %s   (%d of %d sensors reporting)" % (
        min(vals), sum(vals) / len(vals), max(vals), unit, len(vals), len(ids))
else:
    mesh_out = mesh
    stats = "no sensor reported at this row"

legend, legend_labels, legend_pts = make_legend(mesh, a, b, unit, ramp)
info = "Sensors %s on %d points. Colour range %.1f to %.1f %s (%s). Colours: %s." % (
    ", ".join(ids), len(pts), a, b, unit, {"log": "whole log", "now": "this moment", "fixed": "fixed"}[mode], ramp_name)
info += (" The log has more sensors (%s); the extra ones are ignored." % ", ".join(all_ids[len(ids):])) if len(ids) < len(all_ids) else ""
