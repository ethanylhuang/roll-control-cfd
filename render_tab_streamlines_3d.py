#!/usr/bin/env python3
"""render_tab_streamlines_3d.py: CAD-style 3D view of the fin tab sweeping through its range, with a sparse set of streamlines.

Built only from the finished steady cases (no transient run). sample_streamlines_3d.sh traces streamlines from the SAME seed
points at each of the 8 fixed deflections; here every line is resampled at common axial stations (all tracks are monotone in z)
and its shape is blended linearly between the two neighbouring deflections. That is quasi-steady: the flow crosses the fin in
about 0.4 ms, far faster than a servo moves. The tab is the 0 deg tab STL rotated about the fitted hinge (models_v4/hinge.json).
Geometry is the CFD surface (sealed CAD: no servo pocket), shaded like the Onshape view in the slide GIF. Lines only: no colour
fields. Sampling runs where runs_v4 lives (the Mac mini); rendering runs anywhere with vtk + numpy (pip install vtk) and ffmpeg,
given results/anim/tab_streamlines_3d_<mach>/sources/*.vtp and models_v4/.

  python render_tab_streamlines_3d.py [--mach M0.90] [--preview 0 15 -6] [--check] [--gif]
"""
import argparse, base64, json, re, subprocess, sys, time
from pathlib import Path
import numpy as np
import vtk

HERE = Path(__file__).resolve().parent
ANGLES = [-6, 0, 3, 6, 9, 10, 12, 15]
TAGS = ['dm06', 'd00', 'd03', 'd06', 'd09', 'd10', 'd12', 'd15']
HINGE = json.loads((HERE / 'models_v4/hinge.json').read_text())
STATIONS = np.concatenate([np.linspace(0.16, 0.06, 60, endpoint=False), np.linspace(0.06, -0.06, 240, endpoint=False), np.linspace(-0.06, -0.30, 160)])
FPS, SIZE, SS = 30, (1600, 1000), 2                      # output size; rendered SS x larger and scaled down for clean edges
TIMELINE = [(0.5, 0), (3.0, 15), (0.5, 15), (4.0, -6), (0.5, -6), (1.5, 0)]   # (seconds, angle reached at the end), 10 s loop
# seed (x mm, y mm) of the lines shown, out of the 27 x 20 traced. +y is the camera side; tab spans x = -89.4 ... -81.4
NEAR = [(-100, 6), (-92.5, 6), (-87.5, 6), (-85, 6), (-82.5, 6), (-77.5, 6), (-70, 6), (-60, 6), (-50, 6)]
FAR = [(-87.5, -6), (-85, -6), (-82.5, -6)]
COL = dict(bg=(1, 1, 1), fins=(0.19, 0.34, 0.66), body=(0.56, 0.77, 0.90), aft=(0.93, 0.93, 0.93), tab=(0.66, 0.67, 0.68), edge=(0.05, 0.07, 0.12),
           line=(0.90, 0.33, 0.13))
CAM = dict(focal=(-0.076, -0.004, 0.022), dir=(-0.34, 0.52, -0.78), dist=0.215, up=(0, 1, 0), angle=30)   # dir: focal -> camera


def read_tracks(path):
    s = Path(path).read_text()
    def arr(name, dt):
        raw = base64.b64decode(re.search(r"Name='%s'[^>]*>\s*([A-Za-z0-9+/=]+)" % name, s).group(1))
        return np.frombuffer(raw[8:8 + int(np.frombuffer(raw[:8], '<u8')[0])], dt)
    pts, off, con = arr('Points', '<f4').reshape(-1, 3).astype(float), arr('offsets', '<i4'), arr('connectivity', '<i4')
    return [pts[con[a:b]] for a, b in zip(np.r_[0, off[:-1]], off)]


def load_lines(out):
    """[angle, line, station, xyz] for the selected seeds, each track resampled at STATIONS (x, y interpolated in z)."""
    want = [(x, y) for x, y in NEAR + FAR]
    lines = np.zeros((len(ANGLES), len(want), len(STATIONS), 3))
    for a, tag in enumerate(TAGS):
        tracks = read_tracks(out / 'sources' / f'{tag}.vtp')
        seeds = np.array([t[0, :2] for t in tracks]) * 1000
        for k, (x, y) in enumerate(want):
            t = tracks[int(np.argmin(np.hypot(seeds[:, 0] - x, seeds[:, 1] - y)))]
            assert np.hypot(*(t[0, :2] * 1000 - (x, y))) < 0.01, f'{tag}: no track seeded at {x}, {y}'
            assert (np.diff(t[:, 2]) < 1e-7).all() and t[-1, 2] < STATIONS[-1] + 1e-4, f'{tag} seed {x},{y}: track not monotone or short'
            z = t[::-1, 2]
            lines[a, k] = np.c_[np.interp(STATIONS, z, t[::-1, 0]), np.interp(STATIONS, z, t[::-1, 1]), STATIONS]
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
    def __init__(self, lines, width=None):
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
        # streamlines: one polyline each, plain colour, fading in over the first stations so they do not start abruptly in mid-air
        n, m = lines.shape[1], lines.shape[2]
        self.pts = vtk.vtkPoints(); self.pts.SetNumberOfPoints(n * m)
        cells, rgba = vtk.vtkCellArray(), vtk.vtkUnsignedCharArray(); rgba.SetNumberOfComponents(4)
        fade = np.clip((0.150 - STATIONS) / 0.035, 0, 1) * np.clip((STATIONS + 0.30) / 0.06, 0, 1)
        for k in range(n):
            cells.InsertNextCell(m)
            for j in range(m):
                cells.InsertCellPoint(k * m + j); rgba.InsertNextTuple4(*(int(255 * c) for c in COL['line']), int(255 * fade[j]))
        self.poly = vtk.vtkPolyData(); self.poly.SetPoints(self.pts); self.poly.SetLines(cells); self.poly.GetPointData().SetScalars(rgba)
        lm = vtk.vtkPolyDataMapper(); lm.SetInputData(self.poly); lm.SetColorModeToDirectScalars()
        la = vtk.vtkActor(); la.SetMapper(lm); la.GetProperty().SetLineWidth((width or 3.0) * SS); la.GetProperty().LightingOff(); la.ForceTranslucentOn()
        self.ren.AddActor(la)
        cam = self.ren.GetActiveCamera(); d = np.array(CAM['dir'], float); d /= np.linalg.norm(d)
        cam.SetFocalPoint(*CAM['focal']); cam.SetPosition(*(np.array(CAM['focal']) + CAM['dist'] * d)); cam.SetViewUp(*CAM['up']); cam.SetViewAngle(CAM['angle'])
        self.ren.ResetCameraClippingRange()
        self.ren.RemoveAllLights()
        for pos, inten in (((0.2, 1.0, -0.6), 0.75), ((-1.0, 0.5, -0.2), 0.35), ((0.3, -0.6, -1.0), 0.25)):
            l = vtk.vtkLight(); l.SetLightTypeToSceneLight(); l.SetPositional(False); l.SetPosition(*pos); l.SetFocalPoint(0, 0, 0); l.SetIntensity(inten); self.ren.AddLight(l)

    def set(self, angle):
        t = vtk.vtkTransform(); t.Translate(*HINGE['point']); t.RotateWXYZ(angle, *HINGE['axis']); t.Translate(*(-np.array(HINGE['point'])))
        for a in self.tab: a.SetUserTransform(t)
        p = blend(self.lines, angle).reshape(-1, 3)
        for i, q in enumerate(p): self.pts.SetPoint(i, *q)
        self.pts.Modified(); self.poly.Modified()

    def save(self, path):
        self.win.Render()
        w = vtk.vtkWindowToImageFilter(); w.SetInput(self.win); w.SetInputBufferTypeToRGB(); w.ReadFrontBufferOff(); w.Update()
        o = vtk.vtkPNGWriter(); o.SetFileName(str(path)); o.SetInputData(w.GetOutput()); o.Write()


def check(lines):
    """Rotated 0 deg tab against the exported tabs, and blended lines against the rotated tab box (5 mm half-thickness)."""
    v0 = np.array([stl(HERE / 'models_v4/d00/rocket_tab.stl').GetPoint(i) for i in range(stl(HERE / 'models_v4/d00/rocket_tab.stl').GetNumberOfPoints())])
    lo0, hi0 = tab_local(v0, 0).min(0), tab_local(v0, 0).max(0)
    for ang, tag in zip(ANGLES, TAGS):
        p = stl(HERE / f'models_v4/{tag}/rocket_tab.stl'); v = tab_local(np.array([p.GetPoint(i) for i in range(p.GetNumberOfPoints())]), ang)
        print(f'{tag}: exported tab vs rotated 0 deg tab, bounding-box mismatch {1000 * max(abs(v.min(0) - lo0).max(), abs(v.max(0) - hi0).max()):.3f} mm')
    worst = 1e9
    for ang in np.arange(-6, 15.01, 0.25):
        q = tab_local(blend(lines, ang), ang)
        inside = (q[..., 0] > lo0[0]) & (q[..., 0] < hi0[0]) & (q[..., 2] > lo0[2]) & (q[..., 2] < hi0[2])
        if inside.any(): worst = min(worst, (np.abs(q[..., 1][inside]) - hi0[1]).min())
    print(f'closest any blended line comes to the tab faces over the sweep: {1000 * worst:+.2f} mm (negative = inside the tab)')
    step = np.abs(np.diff(lines, axis=0)).max(axis=(1, 2, 3)) * 1000
    n = int(round(sum(d for d, _ in TIMELINE) * FPS)); f = np.array([blend(lines, angle_at(i / FPS)) for i in range(n + 1)])
    d = np.abs(np.diff(f, axis=0)).max(axis=(1, 2, 3)) * 1000
    print(f'largest line movement between consecutive frames: {d.max():.2f} mm (median of moving frames {np.median(d[d > 0]):.2f} mm); loop seam {1000 * np.abs(f[-1] - f[0]).max():.3f} mm')
    print('largest line movement between neighbouring CFD angles (mm):', ' '.join(f'{a}->{b}: {s:.1f}' for a, b, s in zip(ANGLES, ANGLES[1:], step)))


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--mach', default='M0.90'); ap.add_argument('--preview', nargs='*', type=float)
    ap.add_argument('--check', action='store_true'); ap.add_argument('--gif', action='store_true'); a = ap.parse_args()
    out = HERE / f'results/anim/tab_streamlines_3d_{a.mach}'; lines = load_lines(out)
    if a.check: return check(lines)
    sc = Scene(lines)
    scale = ['-vf', f'scale={SIZE[0]}:{SIZE[1]}:flags=lanczos']
    if a.preview is not None:
        for ang in a.preview or [0.0]:
            sc.set(ang); raw = out / f'preview_{ang:+05.1f}_raw.png'; sc.save(raw)
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(raw), *scale, str(out / f'preview_{ang:+05.1f}.png')], check=True); raw.unlink()
        return
    frames = out / 'frames'; frames.mkdir(exist_ok=True); n = int(round(sum(d for d, _ in TIMELINE) * FPS)); t0 = time.time()
    for i in range(n):
        sc.set(angle_at(i / FPS)); sc.save(frames / f'f{i:04d}.png')
    mp4 = out / f'tab_streamlines_3d_{a.mach}.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-framerate', str(FPS), '-i', str(frames / 'f%04d.png'), *scale, '-c:v', 'libx264', '-crf', '17', '-pix_fmt', 'yuv420p', str(mp4)], check=True)
    if a.gif:
        vf = f'fps=20,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=256:stats_mode=full:reserve_transparent=0[p];[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(mp4), '-vf', vf, '-loop', '0', str(mp4.with_suffix('.gif'))], check=True)
    for f in frames.glob('f*.png'): f.unlink()
    frames.rmdir()
    (out / 'provenance.json').write_text(json.dumps(dict(
        what='CAD-style 3D view of the tab sweeping 0 -> +15 -> -6 -> 0 deg with sparse streamlines, lines only',
        real_cfd=f'streamlines traced by OpenFOAM streamLine in the final field of the 8 steady {a.mach} sealedcad_fine_opensides cases ({", ".join(TAGS)}), same seeds in each',
        interpolated='between those 8 angles each line is a linear blend of its two neighbouring shapes at fixed axial stations; the tab is the 0 deg STL rotated about models_v4/hinge.json',
        not_modelled='no transient solve: unsteady shedding and servo-rate effects are absent; geometry is the sealed CFD surface (no servo pocket or linkage)',
        seeds_mm=dict(camera_side=NEAR, far_side=FAR, plane_z=160), timeline=TIMELINE, fps=FPS, frames=n, size=SIZE, camera=CAM,
        scripts=['sample_streamlines_3d.sh', 'render_tab_streamlines_3d.py'], rendered_in_s=round(time.time() - t0, 1)), indent=1))
    print(mp4, f'{mp4.stat().st_size / 1e6:.1f} MB')


if __name__ == '__main__':
    main()
