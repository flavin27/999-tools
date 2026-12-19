#!/bin/sh
# usage: sh scripts/extract_texts.sh <rom.nds> <texts_dir>
set -e
[ $# -eq 2 ] || { sed -n '2p' "$0"; exit 1; }
ROM=$1
TEXTS=$2
TK=$(cd "$(dirname "$0")/.." && pwd)
BUILD=${BUILD:-build}

make -s -C "$TK" fsbtext
python3 "$TK/tools/ndsrom.py" extract "$ROM" "$BUILD/orig" scr/ etc/
"$TK/fsbtext" extract "$BUILD/orig/scr" "$TEXTS" | tail -1
for n in sysmes item file camera room; do
    python3 "$TK/tools/sir0text.py" extract "$BUILD/orig/etc/$n.dat" "$TEXTS/etc_$n.txt"
done
