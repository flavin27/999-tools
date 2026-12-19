#!/bin/sh
# usage: sh scripts/build_rom.sh <rom.nds> <out.nds> <texts_dir> [buttons.tsv]
# CHARMAP=file keeps the original fonts and uses that charmap instead of font_glyphs.py
set -e
[ $# -ge 3 ] && [ $# -le 4 ] || { sed -n '2,3p' "$0"; exit 1; }
ROM=$1
OUT=$2
TEXTS=$3
BUTTONS=$4
TK=$(cd "$(dirname "$0")/.." && pwd)
B=${BUILD:-build}

make -s -C "$TK" fsbtext
rm -rf "$B/orig" "$B/scr" "$B/etc" "$B/img"
mkdir -p "$B/scr" "$B/etc"
python3 "$TK/tools/ndsrom.py" extract "$ROM" "$B/orig" scr/ etc/ >/dev/null

if [ -n "$CHARMAP" ]; then
    FONTS=$B/orig/etc
else
    CHARMAP=$B/charmap.txt
    FONTS=$B/etc
    python3 "$TK/tools/font_glyphs.py" "$B/orig/etc" "$B/etc" -c "$CHARMAP" >/dev/null
fi

"$TK/fsbtext" insert -m "$CHARMAP" "$B/orig/scr" "$TEXTS" "$B/scr" | tail -1
for t in "$TEXTS"/etc_*.txt; do
    [ -e "$t" ] || continue
    n=$(basename "$t" .txt); n=${n#etc_}
    python3 "$TK/tools/sir0text.py" insert -m "$CHARMAP" "$B/orig/etc/$n.dat" "$t" "$B/etc/$n.dat"
done

set -- "$B/scr:scr/" "$B/etc:etc/"
if [ -n "$BUTTONS" ]; then
    T=bg/minigame/start/resource
    python3 "$TK/tools/title_buttons.py" "$ROM" "$FONTS" "$BUTTONS" "$B/img" -m "$CHARMAP"
    set -- "$@" "$B/img/$T:$T/"
fi
python3 "$TK/tools/ndsrom.py" patch "$ROM" "$OUT" "$@"
echo "ROM written: $OUT"
