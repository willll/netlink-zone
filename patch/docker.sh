#!/bin/sh
# Patches a disc with Docker alone: no Python, make or compiler to install. The original is only read.
#
#   docker.sh DISC LIBRARY OUT GAME [FIX_PATCH]
#
# DISC       your original disc: a .cue, or for a SegaNet game also a .zip with one
# LIBRARY    the folder netlink/h2h/library of Sega's DTS CD of November 1996
# OUT        the folder to make for the copy
# GAME       the game's number: 81 to 90 for SegaNet, 91 for Doom
# FIX_PATCH  Doom only: the .SSP of the fix patch v0.3
#
# IMAGE=... takes another Docker image. SegaNet games only need one with Python, Doom needs sh-elf-gcc too.
set -eu

fail() { echo "docker.sh: $*" >&2; exit 1; }

if [ "${1:-}" = --inside ]; then  # in the container: $2 the disc, $3 the copy's folder, $4 the game, $5 the fix patch
    cd /zone/patch
    export PYTHONDONTWRITEBYTECODE=1
    [ "$4" = 91 ] || exec python3 disc/patch_disc.py "/disc/$2" /library "/out/$3" "$4"
    python3 doom/tools/ssp_patch.py "/disc/$2" "/fix/$5" /tmp/fixed
    python3 doom/modem/build.py "/tmp/fixed/$2" "/out/$3" 91 /zone /library
    # for a real Saturn: track numbers with two digits, and the image, if it is a single file, called .bin
    cd "/out/$3"
    sed -E 's/(TRACK|INDEX) ([0-9]) /\1 0\2 /' "$2" > /tmp/new.cue
    if [ "$(grep -c FILE "$2")" = 1 ]; then
        mv "$(sed -n 's/.*FILE "\(.*\)".*/\1/p' "$2")" 'Doom modem.bin'
        sed -i 's/FILE ".*"/FILE "Doom modem.bin"/' /tmp/new.cue
    fi
    rm "$2"
    cp /tmp/new.cue 'Doom modem.cue'
    exit
fi

case $#:${4:-} in
    4:8[1-9] | 4:90) ;;
    5:91) case $1 in *.[cC][uU][eE]) ;; *) fail "Doom's disc must be a .cue: unpack the .zip first" ;; esac ;;
    *) sed -n '2,/^set/s/^# \{0,1\}//p' "$0" >&2; exit 2 ;;
esac
command -v docker > /dev/null || fail 'Docker is not installed'
for f in "$1" ${5:+"$5"}; do [ -f "$f" ] || fail "no such file: $f"; done
[ ! -e "$3" ] || fail "$3 exists already"
# The container sees only these folders, and can write only where the copy goes.
full() { CDPATH='' cd -- "$1" && pwd; }
name() { basename -- "$1"; }
zone=$(full "$(dirname -- "$0")/..")
disc=$(full "$(dirname -- "$1")")
library=$(full "$2")
out=$(full "$(dirname -- "$3")")
if [ $# = 5 ]; then fix=$(full "$(dirname -- "$5")"); fi
docker run --rm --user "$(id -u):$(id -g)" --entrypoint sh -v "$zone:/zone:ro" -v "$disc:/disc:ro" -v "$library:/library:ro" \
    ${fix:+-v "$fix:/fix:ro"} -v "$out:/out" "${IMAGE:-willll/saturn-docker:gcc_14.4.0}" \
    /zone/patch/docker.sh --inside "$(name "$1")" "$(name "$3")" "$4" ${5:+"$(name "$5")"}
echo "The copy is in $out/$(name "$3")"
