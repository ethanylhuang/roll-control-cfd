#!/usr/bin/env python3
"""render_tab_streamlines_3d.py: CAD-style 3D view of the fin tab sweeping through its range, with thin streamlines.

Built only from the finished steady cases (no transient run). sample_streamlines_3d.sh traces streamlines from the SAME seed
points at each of the 8 fixed deflections; here every line is resampled at common axial stations (all tracks are monotone in z)
and its shape is blended linearly between the two neighbouring deflections. That is quasi-steady: the flow crosses the fin in
about 0.4 ms, far faster than a servo moves. The tab is the 0 deg tab STL rotated about the fitted hinge (models_v4/hinge.json).
Geometry is the CFD surface (sealed CAD: no servo pocket), shaded like the Onshape view in the slide GIF. Lines only: no colour
fields. Sampling runs where runs_v4 lives (the Mac mini); rendering runs anywhere with vtk + numpy (pip install vtk) and ffmpeg,
given results/anim/tab_streamlines_3d_<mach>/sources/*.vtp and models_v4/.

  python render_tab_streamlines_3d.py [--mach M0.90] [--preview 0 15 -6] [--camera NAME] [--check] [--gif]
"""
import argparse, base64, json, re, subprocess, time
from pathlib import Path
import numpy as np
import vtk

HERE = Path(__file__).resolve().parent
ANGLES = [-6, 0, 3, 6, 9, 10, 12, 15]
TAGS = ['dm06', 'd00', 'd03', 'd06', 'd09', 'd10', 'd12', 'd15']
HINGE = json.loads((HERE / 'models_v4/hinge.json').read_text())
STATIONS = np.concatenate([np.linspace(0.16, 0.078, 50, endpoint=False), np.linspace(0.078, -0.08, 316, endpoint=False), np.linspace(-0.08, -0.30, 140)])
FPS, SIZE, SS = 30, (1600, 1000), 2                      # output size; rendered SS x larger and scaled down for clean edges
TIMELINE = [(0.5, 0), (3.0, 15), (0.5, 15), (4.0, -6), (0.5, -6), (1.5, 0)]   # (seconds, angle reached at the end), 10 s loop
# Seeds (x mm, y mm, z mm) of the lines shown, out of the 670 traced. The camera is on the -y face; the tab spans x = -89.4 ... -81.4
# and the fin faces are at y = +/-5. "far" seeds start 20 mm upstream of the fin (the blunt leading edge lifts them ~5 mm off the
# face); "rake" seeds start 1.5 mm above the face just aft of the leading edge, so they run close to the surface over the tab.
band = [-97.5, -95, -92.5, -90, -87.5, -85, -82.5, -80, -77.5, -75, -72.5]
SEEDS = ([(x, -6, 160) for x in (-50, -60, -70)] + [(x, -6, 160) for x in band] + [(x, 6, 160) for x in band[2:9]]
         + [(x, -6.5, 78) for x in band[1:10]] + [(x, 6.5, 78) for x in band[3:8]])
COL = dict(bg=(1, 1, 1), fins=(0.19, 0.34, 0.66), body=(0.56, 0.77, 0.90), aft=(0.93, 0.93, 0.93), tab=(0.66, 0.67, 0.68), edge=(0.05, 0.07, 0.12),
           line=(0.90, 0.33, 0.13))
LINE_WIDTH, LINE_ALPHA = 2.2, 0.92
# dir: unit-ish vector from the focal point to the camera. -y is up on screen so that the flow (towards -z) runs left to right
# when the tabbed fin (on -x) is seen from outboard, and +15 deg (trailing edge towards -y) reads as "up".
CAMERAS = dict(
    aft=dict(focal=(-0.076, -0.004, 0.022), dir=(-0.34, 0.52, -0.78), dist=0.215, up=(0, 1, 0), angle=30),          # first version: along the flow
    side=dict(focal=(-0.085, -0.014, 0.000), dir=(-0.86, -0.42, -0.28), dist=0.20, up=(0, -1, 0), angle=30),       # chosen: from outboard, 25 deg above the fin
    quarter=dict(focal=(-0.085, -0.008, 0.000), dir=(-0.74, -0.48, -0.47), dist=0.20, up=(0, -1, 0), angle=30),
    high=dict(focal=(-0.085, -0.008, 0.000), dir=(-0.70, -0.62, -0.35), dist=0.20, up=(0, -1, 0), angle=30))
CAMERA = 'side'


def read_tracks(path):
    s = Path(path).read_text()
    def arr(name, dt):
        raw = base64.b64decode(re.search(r"Name='%s'[^>]*>\s*([A-Za-z0-9+/=]+)" % name, s).group(1))
        return np.frombuffer(raw[8:8 + int(np.frombuffer(raw[:8], '<u8')[0])], dt)
    pts, off, con = arr('Points', '<f4').reshape(-1, 3).astype(float), arr('offsets', '<i4'), arr('connectivity', '<i4')
    return [pts[con[a:b]] for a, b in zip(np.r_[0, off[:-1]], off)]


def load_lines(out):
    """[angle, line, station, xyz] for SEEDS, each track resampled at STATIONS (x, y interpolated in z); NaN upstream of a seed."""
    lines = np.full((len(ANGLES), len(SEEDS), len(STATIONS), 3), np.nan)
    for a, tag in enumerate(TAGS):
        tracks = read_tracks(out / 'sources' / f'{tag}.vtp'); starts = np.array([t[0] for t in tracks]) * 1000
        for k, seed in enumerate(SEEDS):
            t = tracks[int(np.argmin(np.linalg.norm(starts - seed, axis=1)))]
            assert np.linalg.norm(t[0] * 1000 - seed) < 0.01, f'{tag}: no track seeded at {seed}'
            assert (np.diff(t[:, 2]) < 1e-7).all() and t[-1, 2] < STATIONS[-1] + 1e-4, f'{tag} seed {seed}: track not monotone or short'
            z, ok = t[::-1, 2], STATIONS <= t[0, 2] + 1e-9
            lines[a, k, ok] = np.c_[np.interp(STATIONS[ok], z, t[::-1, 0]), np.interp(STATIONS[ok], z, t[::-1, 1]), STATIONS[ok]]
    return lines


def blend(lines, angle):
    i = int(np.clip(np.searchsorted(ANGLES, angle, side='right') - 1, 0, len(ANGLES) - 2))
    f = (angle - ANGLES[i]) / (ANGLES[i + 1] - ANGLES[i])
    return (1 - f) * lines[i] + f * lines[i + 1]


def angle_at(t):
    t, a0 = t % sum(d for d, _ in TIMELINE), TIMELINE[-1][1]
    for d, a1 in TIMELINE:
        if t < d:
            s = t / d
            return a0 + (a1 - a0) * s * s * (3 - 2 * s)
        t, a0 = t - d, a1
    return a0


def tab_local(p, angle):
    """Points in the frame of the tab at `angle`: (x, y, z) relative to the hinge with the rotation undone."""
    c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    y, z = p[..., 1] - HINGE['point'][1], p[..., 2] - HINGE['point'][2]
    return np.stack([p[..., 0], c * y - s * z, s * y + c * z], -1)


def stl(path):
    r = vtk.vtkSTLReader(); r.SetFileName(str(path)); r.Update()
    c = vtk.vtkCleanPolyData(); c.SetInputData(r.GetOutput()); c.Update()
    return c.GetOutput()


def verts(poly):
    return np.array([poly.GetPoint(i) for i in range(poly.GetNumberOfPoints())])


def solid(ren, poly, colour, edges=True, feature=28):
    n = vtk.vtkPolyDataNormals(); n.SetInputData(poly); n.SetFeatureAngle(feature); n.SplittingOn(); n.ConsistencyOn(); n.Update()
    m = vtk.vtkPolyDataMapper(); m.SetInputData(n.GetOutput()); m.ScalarVisibilityOff()
    a = vtk.vtkActor(); a.SetMapper(m); p = a.GetProperty()
    p.SetColor(*colour); p.SetAmbient(0.42); p.SetDiffuse(0.62); p.SetSpecular(0.06); p.SetSpecularPower(20)
    ren.AddActor(a); out = [a]
    if edges:
        f = vtk.vtkFeatureEdges(); f.SetInputData(poly); f.SetFeatureAngle(feature); f.BoundaryEdgesOn(); f.FeatureEdgesOn(); f.ManifoldEdgesOff(); f.NonManifoldEdgesOff(); f.ColoringOff(); f.Update()
        em = vtk.vtkPolyDataMapper(); em.SetInputData(f.GetOutput()); em.ScalarVisibilityOff()
        e = vtk.vtkActor(); e.SetMapper(em); e.GetProperty().SetColor(*COL['edge']); e.GetProperty().SetLineWidth(1.3 * SS); e.GetProperty().LightingOff()
        ren.AddActor(e); out.append(e)
    return out


def split_z(poly, z0):
    """Body STL in two: aft of z0 (boattail, drawn light like the motor in the CAD view) and forward of it (tube)."""
    parts = []
    for lo, hi in ((-1e9, z0), (z0, 1e9)):
        ids = vtk.vtkIdTypeArray()
        for i in range(poly.GetNumberOfCells()):
            b = poly.GetCell(i).GetBounds()
            if lo <= 0.5 * (b[4] + b[5]) < hi: ids.InsertNextValue(i)
        sel = vtk.vtkSelectionNode(); sel.SetFieldType(vtk.vtkSelectionNode.CELL); sel.SetContentType(vtk.vtkSelectionNode.INDICES); sel.SetSelectionList(ids)
        s = vtk.vtkSelection(); s.AddNode(sel)
        ex = vtk.vtkExtractSelection(); ex.SetInputData(0, poly); ex.SetInputData(1, s); ex.Update()
        g = vtk.vtkGeometryFilter(); g.SetInputData(ex.GetOutput()); g.Update(); parts.append(g.GetOutput())
    return parts


class Scene:
    def __init__(self, lines, camera=CAMERA):
        vtk.vtkMapper.SetResolveCoincidentTopologyToPolygonOffset()
        self.lines, self.ren, self.win = lines, vtk.vtkRenderer(), vtk.vtkRenderWindow()
        self.win.SetOffScreenRendering(1); self.win.AddRenderer(self.ren); self.win.SetSize(SIZE[0] * SS, SIZE[1] * SS); self.win.SetMultiSamples(0)
        self.ren.SetBackground(*COL['bg'])
        models = HERE / 'models_v4/d00'
        aft, tube = split_z(stl(models / 'rocket_body.stl'), 0.0)
        solid(self.ren, tube, COL['body'], feature=40); solid(self.ren, aft, COL['aft'], feature=40)
        solid(self.ren, stl(models / 'rocket_fins.stl'), COL['fins'])
        solid(self.ren, stl(models / 'rocket_slot.stl'), COL['fins'], edges=False)
        self.tab = solid(self.ren, stl(models / 'rocket_tab.stl'), COL['tab'])
        # streamlines: one polyline each over its valid stations, plain colour, fading in after its seed so it does not start abruptly
        n, m = lines.shape[1], lines.shape[2]
        self.pts = vtk.vtkPoints(); self.pts.SetNumberOfPoints(n * m)
        cells, rgba = vtk.vtkCellArray(), vtk.vtkUnsignedCharArray(); rgba.SetNumberOfComponents(4); rgba.SetNumberOfTuples(n * m)
        self.valid = ~np.isnan(lines[0, :, :, 0])
        for k in range(n):
            idx = np.flatnonzero(self.valid[k]); z0 = STATIONS[idx[0]]; ramp = 0.035 if z0 > 0.1 else 0.018
            fade = np.clip((z0 - 0.004 - STATIONS) / ramp, 0, 1) * np.clip((STATIONS + 0.30) / 0.06, 0, 1) * LINE_ALPHA
            cells.InsertNextCell(len(idx))
            for j in range(m):
                rgba.SetTuple4(k * m + j, *(int(255 * c) for c in COL['line']), int(255 * fade[j]))
            for j in idx: cells.InsertCellPoint(k * m + int(j))
        self.poly = vtk.vtkPolyData(); self.poly.SetPoints(self.pts); self.poly.SetLines(cells); self.poly.GetPointData().SetScalars(rgba)
        lm = vtk.vtkPolyDataMapper(); lm.SetInputData(self.poly); lm.SetColorModeToDirectScalars()
        la = vtk.vtkActor(); la.SetMapper(lm); la.GetProperty().SetLineWidth(LINE_WIDTH * SS); la.GetProperty().LightingOff(); la.ForceTranslucentOn()
        self.ren.AddActor(la)
        c = CAMERAS[camera]; cam = self.ren.GetActiveCamera(); d = np.array(c['dir'], float); d /= np.linalg.norm(d)
        cam.SetFocalPoint(*c['focal']); cam.SetPosition(*(np.array(c['focal']) + c['dist'] * d)); cam.SetViewUp(*c['up']); cam.SetViewAngle(c['angle'])
        self.ren.ResetCameraClippingRange()
        self.ren.RemoveAllLights()                         # lights fixed to the camera (x right, y up, z towards the viewer), so any view is lit alike
        for pos, inten in (((-0.5, 0.9, 1.0), 0.72), ((0.9, 0.1, 0.8), 0.33), ((0.0, -0.8, 0.6), 0.22)):
            l = vtk.vtkLight(); l.SetLightTypeToCameraLight(); l.SetPositional(False); l.SetPosition(*pos); l.SetFocalPoint(0, 0, 0); l.SetIntensity(inten); self.ren.AddLight(l)

    def set(self, angle):
        t = vtk.vtkTransform(); t.Translate(*HINGE['point']); t.RotateWXYZ(angle, *HINGE['axis']); t.Translate(*(-np.array(HINGE['point'])))
        for a in self.tab: a.SetUserTransform(t)
        p = np.nan_to_num(blend(self.lines, angle)).reshape(-1, 3)
        for i, q in enumerate(p): self.pts.SetPoint(i, *q)
        self.pts.Modified(); self.poly.Modified()

    def save(self, path):
        self.win.Render()
        w = vtk.vtkWindowToImageFilter(); w.SetInput(self.win); w.SetInputBufferTypeToRGB(); w.ReadFrontBufferOff(); w.Update()
        o = vtk.vtkPNGWriter(); o.SetFileName(str(path)); o.SetInputData(w.GetOutput()); o.Write()

    def project(self, p):
        """World points -> output-image pixels (x right, y down)."""
        self.win.Render(); out = np.full(p.shape[:-1] + (2,), np.nan)
        for i in np.ndindex(p.shape[:-1]):
            if not np.isnan(p[i][0]):
                self.ren.SetWorldPoint(*p[i], 1.0); self.ren.WorldToDisplay(); d = self.ren.GetDisplayPoint()
                out[i] = d[0] / SS, SIZE[1] - d[1] / SS
        return out

    def wake_shift(self, a0=0.0, a1=15.0):
        """On-screen movement (output px) of each line between two angles, over the stations that are inside the frame."""
        p0, p1 = self.project(blend(self.lines, a0)), self.project(blend(self.lines, a1))
        inside = (p0[..., 0] > 0) & (p0[..., 0] < SIZE[0]) & (p0[..., 1] > 0) & (p0[..., 1] < SIZE[1]) & (STATIONS < 0.02)
        d = np.where(inside, np.linalg.norm(p1 - p0, axis=-1), np.nan)
        return np.nanmax(d, axis=1)


def check(lines):
    """Rotated 0 deg tab against the exported tabs, blended lines against the rotated tab box and the fin slab, and smoothness."""
    v0 = tab_local(verts(stl(HERE / 'models_v4/d00/rocket_tab.stl')), 0); lo0, hi0 = v0.min(0), v0.max(0)
    for ang, tag in zip(ANGLES, TAGS):
        v = tab_local(verts(stl(HERE / f'models_v4/{tag}/rocket_tab.stl')), ang)
        print(f'{tag}: exported tab vs rotated 0 deg tab, bounding-box mismatch {1000 * max(abs(v.min(0) - lo0).max(), abs(v.max(0) - hi0).max()):.3f} mm')
    worst, fin = 1e9, 1e9
    for ang in np.arange(-6, 15.01, 0.25):
        b = blend(lines, ang); q = tab_local(b, ang)
        inside = (q[..., 0] > lo0[0]) & (q[..., 0] < hi0[0]) & (q[..., 2] > lo0[2]) & (q[..., 2] < hi0[2])
        if inside.any(): worst = min(worst, (np.abs(q[..., 1][inside]) - hi0[1]).min())
        over = (b[..., 2] > 0.0525) & (b[..., 2] < 0.078)       # fin slab ahead of the hinge, aft of the rake (faces at y = +/-5 mm)
        fin = min(fin, (np.abs(b[..., 1][over]) - 0.005).min())
    print(f'closest any blended line comes to the tab faces over the sweep: {1000 * worst:+.2f} mm (negative = inside the tab)')
    print(f'closest any blended line comes to the fin faces ahead of the tab: {1000 * fin:+.2f} mm')
    n = int(round(sum(d for d, _ in TIMELINE) * FPS)); f = np.array([blend(lines, angle_at(i / FPS)) for i in range(n + 1)])
    d = np.nanmax(np.abs(np.diff(f, axis=0)), axis=(1, 2, 3)) * 1000
    print(f'largest line movement between consecutive frames: {d.max():.2f} mm (median of moving frames {np.median(d[d > 0]):.2f} mm); loop seam {1000 * np.nanmax(np.abs(f[-1] - f[0])):.3f} mm')
    step = np.nanmax(np.abs(np.diff(lines, axis=0)), axis=(1, 2, 3)) * 1000
    print('largest line movement between neighbouring CFD angles (mm):', ' '.join(f'{a}->{b}: {s:.1f}' for a, b, s in zip(ANGLES, ANGLES[1:], step)))
    for name in CAMERAS:
        s = Scene(lines, name).wake_shift()
        print(f'camera {name:8s}: on-screen line shift 0 -> +15 deg, px at {SIZE[0]}x{SIZE[1]}: max {np.nanmax(s):.0f}, median over lines {np.nanmedian(s):.0f}, lines moving > 20 px: {(s > 20).sum()}/{len(s)}')


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--mach', default='M0.90'); ap.add_argument('--preview', nargs='*', type=float)
    ap.add_argument('--camera', default=CAMERA, choices=list(CAMERAS)); ap.add_argument('--check', action='store_true'); ap.add_argument('--gif', action='store_true'); a = ap.parse_args()
    out = HERE / f'results/anim/tab_streamlines_3d_{a.mach}'; lines = load_lines(out)
    if a.check: return check(lines)
    sc = Scene(lines, a.camera)
    scale = ['-vf', f'scale={SIZE[0]}:{SIZE[1]}:flags=lanczos']
    if a.preview is not None:
        for ang in a.preview or [0.0]:
            sc.set(ang); raw = out / f'preview_{a.camera}_{ang:+05.1f}_raw.png'; sc.save(raw)
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(raw), *scale, str(out / f'preview_{a.camera}_{ang:+05.1f}.png')], check=True); raw.unlink()
        return
    frames = out / 'frames'; frames.mkdir(exist_ok=True); n = int(round(sum(d for d, _ in TIMELINE) * FPS)); t0 = time.time()
    for i in range(n):
        sc.set(angle_at(i / FPS)); sc.save(frames / f'f{i:04d}.png')
    mp4 = out / f'tab_streamlines_3d_{a.mach}.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-framerate', str(FPS), '-i', str(frames / 'f%04d.png'), *scale, '-c:v', 'libx264', '-crf', '17', '-pix_fmt', 'yuv420p', str(mp4)], check=True)
    if a.gif:
        vf = 'fps=20,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=256:stats_mode=full:reserve_transparent=0[p];[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(mp4), '-vf', vf, '-loop', '0', str(mp4.with_suffix('.gif'))], check=True)
    for f in frames.glob('f*.png'): f.unlink()
    frames.rmdir()
    shift = sc.wake_shift()
    (out / 'provenance.json').write_text(json.dumps(dict(
        what='CAD-style 3D view of the tab sweeping 0 -> +15 -> -6 -> 0 deg with thin streamlines, lines only',
        real_cfd=f'streamlines traced by OpenFOAM streamLine in the final field of the 8 steady {a.mach} sealedcad_fine_opensides cases ({", ".join(TAGS)}), same seeds in each',
        interpolated='between those 8 angles each line is a linear blend of its two neighbouring shapes at fixed axial stations; the tab is the 0 deg STL rotated about models_v4/hinge.json',
        not_modelled='no transient solve: unsteady shedding and servo-rate effects are absent; geometry is the sealed CFD surface (no servo pocket or linkage)',
        lines=len(SEEDS), seeds_mm_xyz=SEEDS, line_width_px=LINE_WIDTH, line_alpha=LINE_ALPHA, timeline=TIMELINE, fps=FPS, frames=n, size=SIZE, camera_name=a.camera, camera=CAMERAS[a.camera],
        onscreen_shift_px_0_to_15=dict(max=round(float(np.nanmax(shift))), median=round(float(np.nanmedian(shift)))),
        scripts=['sample_streamlines_3d.sh', 'render_tab_streamlines_3d.py'], rendered_in_s=round(time.time() - t0, 1)), indent=1))
    print(mp4, f'{mp4.stat().st_size / 1e6:.1f} MB')


if __name__ == '__main__':
    main()
