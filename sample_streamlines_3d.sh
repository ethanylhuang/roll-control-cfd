#!/bin/zsh
# sample_streamlines_3d.sh [mach_tag]: trace 3D streamlines past the tabbed fin in the finished steady case at every deflection,
# from the SAME seed points, for render_tab_streamlines_3d.py. No solver run: OpenFOAM's streamLine function object through
# postProcess, on a throwaway case directory of symlinks under /tmp, so nothing is written into runs_v4.
# Seeds: a plane 20 mm upstream of the fin root leading edge (z = 0.16 m), x across the tab fin's span, y either side of the fin,
# plus a near-surface rake on both faces just aft of the leading edge (z = 0.078 m) ahead of the tab.
# Output: results/anim/tab_streamlines_3d_<mach_tag>/sources/<tag>.vtp (one polyline per seed, with U) and seeds.txt
cd ${0:A:h}; M=${1:-M0.90}; OUT=results/anim/tab_streamlines_3d_$M/sources; TMP=/tmp/rocket-streamlines-3d; mkdir -p $OUT
FOAM=/Applications/OpenFOAM-v2606.app/Contents/Resources/etc/openfoam
python3 - > $OUT/seeds.txt <<'EOF'
xs = [round(-0.1100 + 0.0025 * i, 4) for i in range(27)]                      # -110 ... -45 mm (tab spans -89.4 ... -81.4)
ys = [s * y for y in (0.0060, 0.0065, 0.0070, 0.0075, 0.0080, 0.0090, 0.0100, 0.0120, 0.0150, 0.0200) for s in (-1, 1)]
far = [f"({x} {y} 0.16)" for x in xs for y in sorted(ys)]
# near-surface rake just aft of the leading edge, ahead of the tab: lines seeded far upstream are lifted ~5 mm off the fin by
# the blunt leading edge, so these start 1-4 mm above each face (fin faces are at y = +/-5 mm) at z = 78 mm
rake = [f"({round(-0.1000 + 0.0025 * i, 4)} {s * (0.005 + h)} 0.078)" for i in range(13) for h in (0.001, 0.0015, 0.002, 0.003, 0.004) for s in (-1, 1)]
print(" ".join(far + rake))
EOF
one() {
  tag=$1; C=$PWD/runs_v4/$tag/${M}_sealedcad_fine_opensides; T=$TMP/$tag
  t=$(ls $C | grep -E '^[0-9.]+$' | sort -g | tail -1)
  [[ $t == 0 || -z $t ]] && { echo "$tag: no final fields in $C"; return 1; }
  rm -rf $T; mkdir -p $T; ln -s $C/constant $T/constant; ln -s $C/$t $T/$t; cp -R $C/system $T/system
  awk '/^functions/{exit} {print}' $C/system/controlDict > $T/system/slViz
  cat >> $T/system/slViz <<EOF
functions
{
    tabStreamlines
    {
        type            streamLine;
        libs            (fieldFunctionObjects);
        writeControl    writeTime;
        setFormat       vtk;
        U               U;
        direction       forward;
        fields          (U);
        lifeTime        20000;
        nSubCycle       5;
        cloud           particleTracks;
        bounds          (-0.25 -0.15 -0.30) (0.10 0.15 0.20);
        seedSampleSet   { type cloud; axis xyz; points ( $(cat $OUT/seeds.txt) ); }
    }
}
EOF
  $FOAM -c "cd $T && postProcess -dict system/slViz -time $t -fields '(U)'" > $OUT/${tag}_streamlines.log 2>&1 \
    && cp $T/postProcessing/sets/tabStreamlines/$t/track0.vtp $OUT/$tag.vtp \
    && echo "$tag: ok (time $t, $(grep -E 'Tracks:' $OUT/${tag}_streamlines.log | tr -d ' '), $(du -h $OUT/$tag.vtp | cut -f1))" || echo "$tag: FAILED, see $OUT/${tag}_streamlines.log"
  rm -rf $T
}
for pair in "dm06 d00" "d03 d06" "d09 d10" "d12 d15"; do for tag in ${=pair}; do one $tag & done; wait; done
