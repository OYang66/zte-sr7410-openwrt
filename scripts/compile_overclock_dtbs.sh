#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
INPUT=${1:?Usage: compile_overclock_dtbs.sh extracted-inputs dts-directory}
DTS=${2:?Usage: compile_overclock_dtbs.sh extracted-inputs dts-directory}
[ -f "$DTS/sr7410-overclock.dts" ] || exit 1
for profile in 6B3 7B4; do
    [ -f "$INPUT/baseline-$profile.dtb" ] || exit 1
    [ ! -e "$INPUT/overclock-$profile.dtb" ] || exit 1
    dtc -I dtb -O dts -o "$INPUT/baseline-$profile.dts" "$INPUT/baseline-$profile.dtb" 2> "$INPUT/stable-$profile-dtc.log"
    dtc -I dts -O dtb -o "$INPUT/baseline-$profile-roundtrip.dtb" "$INPUT/baseline-$profile.dts" 2> "$INPUT/baseline-$profile-dts-dtc.log"
    {
        printf '/include/ "baseline-%s.dts"\n' "$profile"
        tail -n +2 "$DTS/sr7410-overclock.dts"
    } > "$INPUT/overclock-$profile.dts"
    dtc -I dts -O dtb -i "$INPUT" -o "$INPUT/overclock-$profile.dtb" "$INPUT/overclock-$profile.dts" 2> "$INPUT/overclock-$profile-dtc.log"
done
printf '6B3 and 7B4 overclock DTBs compiled; original board data preserved.\n'
