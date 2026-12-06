"""render_deflection_sweep.py [--mach M0.90] [--preview] [--check] [--no-text] [--workers 8]
Side view of the fin and tab at the tab mid-span, with the tab sweeping 0 -> +15 -> -6 -> 0 degrees and the flow on both
sides following it. Built from the steady fixed-angle cases only (slices from sample_deflection_sweep.sh):

  * the flow field at each instant is a linear blend, in deflection, of the two neighbouring steady solutions, done in
    surface-aligned coordinates (distance above the upper surface / below the lower surface) so the blend follows the tab;
  * streamlines are in-plane (the flow is 3-D) and are re-integrated every frame from fixed upstream seeds;
  * the travelling dashes are presentation only, not particle timing.

It is a quasi-steady sequence, not a moving-mesh transient. Output: results/anim/deflection_sweep_<mach>/.
"""
import argparse
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import TwoSlopeNorm
from matplotlib.tri import Triangulation, LinearTriInterpolator

ROOT = Path(__file__).resolve().parent
ANGLES = [-6, 0, 3, 6, 9, 10, 12, 15]
TAGS = ['dm06', 'd00', 'd03', 'd06', 'd09', 'd10', 'd12', 'd15']
SLICE_X = -0.0854                      # m, tab mid-span plane
HINGE_Z = 0.05249999948937032          # m, hinge axis station (flow runs along -z)
XL, YL = (-125.0, 35.0), (-45.0, 45.0)  # mm; view x = -z (downstream to the right), y = fin-normal
GX = np.linspace(*XL, 800)
HEIGHT = 0.05 + 62.0*np.linspace(0, 1, 380)**1.7   # mm off the surface, clustered at the wall
XX, HH = np.meshgrid(GX, HEIGHT)
BG, FIN, TAB, FG = '#ffffff', '#7b838d', '#20262e', '#1b2027'   # panel, fin, tab, text and flow lines
# Cool-to-warm diverging map centred on the free stream: slower than flight speed is blue, faster is red, undisturbed is grey.
CMAP, NORM = 'coolwarm', TwoSlopeNorm(vmin=0.0, vcenter=0.9, vmax=1.3)
FPS = 30
# (duration s, target angle): hold, up, hold, down through zero, hold, back to neutral. 10 s total, loops cleanly.
TIMELINE = [(0.5, 0), (3.0, 15), (0.5, 15), (4.0, -6), (0.5, -6), (1.5, 0)]
STREAK_SPEED, STREAK_PERIOD = 43.2, 24.0   # mm/s of dash travel and dash spacing; 10 s * 43.2 = 18 periods


def read_vtp(path):
    piece = ET.parse(path).getroot().find('.//Piece')
    def arr(da):
        n = int(da.get('NumberOfComponents', 1)); a = np.array(da.text.split(), dtype=float)
        return a.reshape(-1, n) if n > 1 else a
    return arr(piece.find('Points/DataArray')), {da.get('Name'): arr(da) for da in piece.find('PointData').findall('DataArray')}


def read_stl(path):
    b = open(path, 'rb').read()
    if b'facet normal' in b[:2000]:
        return np.array(re.findall(rb'vertex\s+(\S+)\s+(\S+)\s+(\S+)', b), dtype=float).reshape(-1, 3, 3)
    n = (len(b)-84)//50
    a = np.frombuffer(b[84:84+n*50], dtype=np.dtype([('n', '<3f4'), ('v', '<9f4'), ('a', '<u2')]))
    return a['v'].reshape(-1, 3, 3).astype(float)


def section(tag, kind):
    """(K,2,2) segments in (y, z) metres: the STL cut by the slice plane"""
    tri = read_stl(ROOT / f'runs_v4/{tag}/mesh_sealedcad_fine/constant/triSurface/rocket_{kind}.stl')
    d = tri[:, :, 0]-SLICE_X; segs = []
    for t, dd in zip(tri, d):
        if dd.max() <= 0 or dd.min() >= 0:
            continue
        pts = [(t[i]+dd[i]/(dd[i]-dd[j])*(t[j]-t[i]))[1:] for i, j in ((0, 1), (1, 2), (2, 0)) if dd[i]*dd[j] < 0]
        if len(pts) == 2:
            segs.append(pts)
    return np.array(segs).reshape(-1, 2, 2)


def envelope(segments):
    low, high = np.full_like(GX, np.inf), np.full_like(GX, -np.inf)
    for seg in segments:
        x, y = -seg[:, 1]*1000, seg[:, 0]*1000
        if abs(x[1]-x[0]) < 1e-8:
            continue
        sel = (GX >= x.min()) & (GX <= x.max())
        value = y[0]+(GX[sel]-x[0])*(y[1]-y[0])/(x[1]-x[0])
        low[sel] = np.minimum(low[sel], value); high[sel] = np.maximum(high[sel], value)
    return low, high


def surfaces(cuts, te):
    """(wall_top, wall_bot, map_top, map_bot) over GX. wall_*: the solid's surfaces where there is solid (bridging the hinge
    gap), and one shared line upstream and downstream of it: the leading-edge height upstream, the height of the trailing-edge
    face centre te = (x, y) mm downstream. The trailing edge comes from the hinge rotation, not from the cut outline, because
    the outline's last column lands anywhere on the slanted end face and makes the wake origin jump between frames.
    map_*: the same lines with their slope limited to 45 degrees by cutting into the solid, never out of it; these are the
    origin of the surface-aligned coordinates, so steep faces (hinge pocket, trailing edge) do not shear the field."""
    low, high = envelope(np.concatenate(cuts))
    valid = np.isfinite(low) & np.isfinite(high)
    first = np.flatnonzero(valid)[0]
    top = np.interp(GX, GX[valid], high[valid]); bot = np.interp(GX, GX[valid], low[valid])
    lead = (high[first]+low[first])/2
    top = np.where(GX < GX[first], lead, np.where(GX > te[0], te[1], top))
    bot = np.where(GX < GX[first], lead, np.where(GX > te[0], te[1], bot))
    step = GX[1]-GX[0]; mtop, mbot = top.copy(), bot.copy()
    for order in (range(1, len(GX)), range(len(GX)-2, -1, -1)):
        for k in order:
            n = k-1 if order.start == 1 else k+1
            mtop[k] = min(mtop[k], mtop[n]+step); mbot[k] = max(mbot[k], mbot[n]-step)
    return top, bot, mtop, mbot


def trailing_edge(tab0, angle):
    """(x, y) mm of the centre of the tab's end face: the 0-degree section's rearmost vertices, rotated about the hinge"""
    pts = tab0.reshape(-1, 2); rear = pts[pts[:, 1] < pts[:, 1].min()+5e-5]
    centre = np.array([[(rear[:, 0].min()+rear[:, 0].max())/2, rear[:, 1].mean()]])
    y, z = rotate_tab(centre[None], angle)[0, 0]
    return -z*1000, y*1000


def rotate_tab(tab0, angle):
    th = np.deg2rad(angle); tab = tab0.copy()
    y, z = tab0[:, :, 0], tab0[:, :, 1]-HINGE_Z
    tab[:, :, 0] = y*np.cos(th)+z*np.sin(th)
    tab[:, :, 1] = -y*np.sin(th)+z*np.cos(th)+HINGE_Z
    return tab


def load_sources(out):
    """fields[angle index, side(0 upper, 1 lower), quantity(Mach, u streamwise, v normal), height, x]"""
    cache = out / 'sources/aligned_fields.npz'
    if cache.exists():
        return np.load(cache)['fields']
    fields = []; tab0 = section('d00', 'tab')
    for tag, source_angle in zip(TAGS, ANGLES):
        p, d = read_vtp(out / f'sources/{tag}.vtp')
        xy = np.column_stack((-p[:, 2], p[:, 1]))*1000
        _, ids = np.unique(np.round(xy, 6), axis=0, return_index=True)
        tri = Triangulation(xy[ids, 0], xy[ids, 1])
        _, _, top, bot = surfaces([section(tag, 'fins'), section(tag, 'tab')], trailing_edge(tab0, source_angle))
        mach = np.linalg.norm(d['U'], axis=1)/np.sqrt(1.4*d['p']/d['rho'])
        sides = []
        for yy in (top[None, :]+HH, bot[None, :]-HH):
            quantities = []
            for data in (mach, -d['U'][:, 2], d['U'][:, 1]):
                grid = np.ma.filled(LinearTriInterpolator(tri, data[ids])(XX, yy), np.nan)
                for col in range(grid.shape[1]):   # fill unsampled corners from the nearest valid height
                    ok = np.isfinite(grid[:, col])
                    grid[:, col] = np.interp(HEIGHT, HEIGHT[ok], grid[ok, col]) if ok.any() else 0.0
                quantities.append(grid)
            sides.append(quantities)
        fields.append(sides)
        print(f'aligned {tag}', flush=True)
    fields = np.array(fields, dtype=np.float32)
    np.savez_compressed(cache, fields=fields)
    return fields


def angle_at(t):
    a0 = 0.0
    for dur, a1 in TIMELINE:
        if t <= dur:
            s = t/dur
            return a0+(a1-a0)*s*s*(3-2*s)
        t -= dur; a0 = a1
    return a0


def sample(grid, x, h):
    ix = np.clip((x-GX[0])/(GX[-1]-GX[0])*(len(GX)-1), 0, len(GX)-1.001)
    iy = np.clip(np.interp(h, HEIGHT, np.arange(len(HEIGHT))), 0, len(HEIGHT)-1.001)
    i, j = ix.astype(int), iy.astype(int); fx, fy = ix-i, iy-j
    return (1-fx)*(1-fy)*grid[j, i]+fx*(1-fy)*grid[j, i+1]+(1-fx)*fy*grid[j+1, i]+fx*fy*grid[j+1, i+1]


def trace(field, surf, wall, sign, seeds, sx):
    """march in-plane streamlines downstream from the inlet; field = (Mach, u, v) on one side, sign +1 upper / -1 lower.
    surf is the coordinate origin line (map_*), wall the real surface the lines must stay outside of."""
    ys = surf[0]+sign*seeds
    paths = np.empty((len(ys), len(sx), 2)); paths[:, 0, 0], paths[:, 0, 1] = sx[0], ys
    for k in range(1, len(sx)):
        x = np.full_like(ys, sx[k-1]); h = sign*(ys-np.interp(x, GX, surf))
        slope = sample(field[2], x, h)/np.maximum(sample(field[1], x, h), 20)
        ys = ys+(sx[k]-sx[k-1])*np.clip(slope, -2, 2)
        edge = np.interp(sx[k], GX, wall)
        ys = np.maximum(ys, edge+0.12) if sign > 0 else np.minimum(ys, edge-0.12)
        paths[:, k, 0], paths[:, k, 1] = sx[k], ys
    return paths


G = {}


def init(out, text, check):
    G.update(out=out, text=text, check=check, fields=load_sources(out),
             fin=section('d00', 'fins'), tab0=section('d00', 'tab'))


def render(i):
    t = i/FPS; angle = angle_at(t)
    tab = rotate_tab(G['tab0'], angle)
    wtop, wbot, top, bot = surfaces([G['fin'], tab], trailing_edge(G['tab0'], angle))
    lo = int(np.clip(np.searchsorted(ANGLES, angle, side='right')-1, 0, len(ANGLES)-2))
    w = (angle-ANGLES[lo])/(ANGLES[lo+1]-ANGLES[lo])
    field = G['fields'][lo]*(1-w)+G['fields'][lo+1]*w
    fig = plt.figure(figsize=(16, 9), dpi=120, facecolor=BG)
    ax = fig.add_axes([0, 0, 1, 1], facecolor=plt.get_cmap(CMAP)(0.0))   # still-air blue behind any uncovered sliver of the hinge gap
    sx = np.linspace(*XL, 640); seeds = np.linspace(0.9, 46, 30)
    lines, streaks = [], []
    for side, (surf, wall, sign) in enumerate(((top, wtop, 1), (bot, wbot, -1))):
        mesh = ax.pcolormesh(XX, surf[None, :]+sign*HH, field[side, 0], shading='gouraud', cmap=CMAP, norm=NORM, rasterized=True)
        paths = trace(field[side], surf, wall, sign, seeds, sx)
        lines.extend(paths)
        for j, path in enumerate(paths):
            phase = np.mod(sx-XL[0]-t*STREAK_SPEED+(j+side*0.5)*3.7, STREAK_PERIOD)
            for start in np.flatnonzero((phase[:-1] > 3) & (phase[1:] <= 3)):
                streaks.append(path[start:min(start+16, len(path))])
    ax.add_collection(LineCollection(lines, colors=[(0.1, 0.12, 0.15, 0.16)], linewidths=0.6))
    ax.add_collection(LineCollection(streaks, colors=[(0.1, 0.12, 0.15, 0.62)], linewidths=1.2))
    for cuts, color in ((G['fin'], FIN), (tab, TAB)):
        low, high = envelope(cuts); ok = np.isfinite(low) & np.isfinite(high)
        ax.fill_between(GX, np.where(ok, low, np.nan), np.where(ok, high, np.nan), color=color, zorder=5, linewidth=0)
    if G['check']:   # overlay the real CAD tab outline of the nearest source angle, to check the rotation model
        near = int(np.argmin(np.abs(np.array(ANGLES)-angle)))
        real = section(TAGS[near], 'tab')
        ax.add_collection(LineCollection([np.column_stack((-s[:, 1], s[:, 0]))*1000 for s in real], colors='magenta', linewidths=0.8, zorder=6))
    if G['text']:
        box = dict(facecolor=BG, edgecolor='none', alpha=0.82, boxstyle='round,pad=0.45')
        ax.text(0.025, 0.955, f'Tab deflection  {angle:+5.1f}°', transform=ax.transAxes, color=FG, fontsize=22,
                va='top', family='DejaVu Sans Mono', bbox=box, zorder=9)
        ax.text(0.025, 0.045, 'Mach 0.9 · steady CFD at 8 tab angles, blended between angles', transform=ax.transAxes, color=FG,
                fontsize=13, va='bottom', bbox=box, zorder=9)
        pad = fig.add_axes([0.772, 0.022, 0.216, 0.098], facecolor=BG, xticks=[], yticks=[]); pad.patch.set_alpha(0.82)
        for spine in pad.spines.values(): spine.set_visible(False)
        cax = fig.add_axes([0.79, 0.058, 0.18, 0.018]); cb = fig.colorbar(mesh, cax=cax, orientation='horizontal', ticks=[0, 0.5, 0.9, 1.3])
        cb.outline.set_edgecolor(FG); cb.ax.tick_params(colors=FG, labelsize=11, length=3)
        cax.set_title('Local Mach number', color=FG, fontsize=12, pad=5)
    ax.set(xlim=XL, ylim=YL, aspect='equal'); ax.set_axis_off()
    path = G['out'] / f'frames/frame_{i:04d}.png'
    fig.savefig(path, facecolor=BG); plt.close(fig)
    return i, angle


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mach', default='M0.90'); ap.add_argument('--preview', action='store_true', help='render five key frames only')
    ap.add_argument('--check', action='store_true', help='overlay the real CAD tab outline'); ap.add_argument('--no-text', action='store_true')
    ap.add_argument('--workers', type=int, default=8)
    a = ap.parse_args()
    out = ROOT / f'results/anim/deflection_sweep_{a.mach}'; (out / 'frames').mkdir(parents=True, exist_ok=True)
    load_sources(out)   # build the cache once, before the workers start
    count = int(round(sum(d for d, _ in TIMELINE)*FPS))
    frames = [0, 60, 105, 180, 240] if a.preview else list(range(count))
    with Pool(a.workers, initializer=init, initargs=(out, not a.no_text, a.check)) as pool:
        for n, (i, angle) in enumerate(pool.imap_unordered(render, frames)):
            if n % 30 == 0 or a.preview:
                print(f'{n+1}/{len(frames)} done (frame {i}: {angle:+.2f} deg)', flush=True)
    if a.preview:
        return
    video = out / f'fin_tab_sweep_{a.mach}{"_notext" if a.no_text else ""}.mp4'
    ffmpeg = next((p for p in ('/opt/homebrew/bin/ffmpeg', '/usr/local/bin/ffmpeg') if Path(p).exists()), 'ffmpeg')
    subprocess.run([ffmpeg, '-y', '-v', 'error', '-framerate', str(FPS), '-i', str(out / 'frames/frame_%04d.png'), '-an', '-c:v', 'libx264',
                    '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(video)], check=True)
    (out / 'provenance.json').write_text(json.dumps(dict(
        kind='Quasi-steady illustration from fixed-angle steady CFD, not a moving-tab transient', mach=a.mach,
        source_angles_deg=ANGLES, source_cases=[f'runs_v4/{tag}/{a.mach}_sealedcad_fine_opensides' for tag in TAGS], slice_x_m=SLICE_X,
        interpolation='Linear in deflection between neighbouring steady fields, in surface-aligned coordinates on each side of the fin',
        geometry='0-degree CAD tab section rotated about the hinge axis; fixed fin section',
        timeline_s_deg=TIMELINE, streaks='Dash travel is presentation only; streamlines are in-plane projections of a 3-D flow',
        fps=FPS, resolution=[1920, 1080], video=str(video.relative_to(ROOT))), indent=2)+'\n')
    print(f'video: {video} ({video.stat().st_size/1e6:.1f} MB)')


if __name__ == '__main__':
    main()
