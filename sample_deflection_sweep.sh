#!/bin/zsh
# sample_deflection_sweep.sh [mach_tag]: cut the tab mid-span plane (x = -85.4 mm) out of the finished steady case at every
# deflection, for render_deflection_sweep.py. No solver run. Each case is sampled through a throwaway case directory of
# symlinks under /tmp, so nothing is written into runs_v4. Output: results/anim/deflection_sweep_<mach_tag>/sources/<tag>.vtp
cd ${0:A:h}; M=${1:-M0.90}; OUT=results/anim/deflection_sweep_$M/sources; TMP=/tmp/rocket-sweep-sampling; mkdir -p $OUT
FOAM=/Applications/OpenFOAM-v2606.app/Contents/Resources/etc/openfoam
one() {
  tag=$1; C=$PWD/runs_v4/$tag/${M}_sealedcad_fine_opensides; T=$TMP/$tag
  t=$(ls $C | grep -E '^[0-9.]+$' | sort -g | tail -1)
  [[ $t == 0 || -z $t ]] && { echo "$tag: no final fields in $C"; return 1; }
  rm -rf $T; mkdir -p $T; ln -s $C/constant $T/constant; ln -s $C/$t $T/$t; cp -R $C/system $T/system
  awk '/^functions/{exit} {print}' $C/system/controlDict > $T/system/sweepViz
  cat >> $T/system/sweepViz <<'EOF'
functions
{
    sweepSlices
    {
        type            surfaces;
        libs            (sampling);
        writeControl    writeTime;
        surfaceFormat   vtk;
        formatOptions   { vtk { format ascii; } }
        interpolationScheme cellPoint;
        fields          (p U rho);
        surfaces
        {
            tabPlane { type cuttingPlane; planeType pointAndNormal; pointAndNormalDict { point (-0.0854 0 0); normal (1 0 0); } interpolate true; bounds (-0.2 -0.075 -0.06) (0.2 0.075 0.15); }
        }
    }
}
EOF
  $FOAM -c "cd $T && postProcess -dict system/sweepViz -time $t -fields '(p U rho)'" > $OUT/${tag}_sampling.log 2>&1 \
    && cp $T/postProcessing/sweepSlices/$t/tabPlane.vtp $OUT/$tag.vtp && echo "$tag: ok (time $t, $(du -h $OUT/$tag.vtp | cut -f1))" || echo "$tag: FAILED, see $OUT/${tag}_sampling.log"
  rm -rf $T
}
for pair in "dm06 d00" "d03 d06" "d09 d10" "d12 d15"; do for tag in ${=pair}; do one $tag & done; wait; done
