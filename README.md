# 999-tools

A toolkit for translating **999: Nine Hours, Nine Persons, Nine Doors** (Nintendo DS):
extract the game text to plain `.txt` files, edit them, and build a patched ROM with
your translation, including accented letters in the game font and new labels on the
title screen buttons.

This repository contains **only tools**. It ships no game files, no ROM and no
translation. You need your own legally obtained copy of the game. Everything was
developed and tested against the **US release** (`Nine Hours, Nine Persons, Nine Doors (USA).nds`).

## Requirements

- A C compiler and `make` (for `fsbtext`)
- Python 3.8+ (no extra packages; [Pillow](https://pypi.org/project/pillow/) only for
  the optional button preview)
- A POSIX shell for the helper scripts (Linux, macOS, WSL or MSYS2 on Windows)

## Quick start

```sh
make                                                  # builds ./fsbtext

# 1. extract every text from your ROM
sh scripts/extract_texts.sh "999 (USA).nds" texts

# 2. translate the files in texts/ (see "Text format" below)

# 3. build a new ROM; the original is never modified
sh scripts/build_rom.sh "999 (USA).nds" "999 (translated).nds" texts examples/title_buttons.tsv
```

`build_rom.sh` unpacks the files it needs from the ROM into `build/`, adds accented
letters to the fonts, inserts the scripts and menu texts, optionally redraws the title
screen buttons, and writes them all into a new ROM.

To test in an emulator before you care about accents, keep the original fonts and
write accented letters as plain ones:

```sh
CHARMAP=charmaps/strip_accents.txt sh scripts/build_rom.sh "999 (USA).nds" test.nds texts
```

## What gets translated

| Game files | Contents | Tool | Text files |
|---|---|---|---|
| `scr/*.fsb` | story scripts: dialogue, narration, choices | `fsbtext` | `texts/<script>.txt` |
| `etc/sysmes.dat`, `item.dat`, `file.dat`, `camera.dat`, `room.dat` | system messages, items, files, room and camera names | `tools/sir0text.py` | `texts/etc_<name>.txt` |
| `etc/kanji_{n,b,i,s}.dat` | the 4 fonts | `tools/font_glyphs.py` | (adds glyphs) |
| `bg/minigame/start/resource/*.dat` | title screen buttons (images) | `tools/title_buttons.py` | `buttons.tsv` |

Scripts named `test*`, `debug`, `start`, `op` and `memory` are debug or menu scaffolding
and do not need translating.

**Not covered yet:** text drawn inside other images (calculator, map, save, menus,
Yes/Back/Combine...). They use the same AT6P compression, so `tools/at6p.py` can unpack
them, but there is no redraw tool for them.

## Text format

### Scripts (`fsbtext`)

```
# a01b.fsb

# Narration: --and stopped.
[0046]
--and stopped.
```

- `[NNNN]` is the string index; translate the single line below it.
- The `# Speaker: original` line above each block is a comment with who speaks and the
  original text. It is ignored on insertion. Lines are listed in story order.
- You can delete blocks you don't want to change. A script without a `.txt` is copied
  unchanged.
- Translations may be longer or shorter than the original: the string pool is rebuilt
  and every pointer is fixed.

### Menu and data files (`sir0text.py`)

```
[000196,0013D7,00177C]
screwdriver
screwdriver
```

The header lists the offset(s) where the text is used; the first line is the original
(do not change it, it is checked) and the second is the translation. A block whose
translation equals the original is left alone.

### Codes

| In the txt | In the game | Meaning |
|---|---|---|
| `'` / `"` | `0x8272` / `0x8263` | apostrophe / quotes (the English font maps them to these glyphs) |
| `\` | `0x8753` | start of a game command, e.g. `\f1.word\f0.`, `\n`, `\N`, `\w30.`, `\C5`: keep them |
| `{br}` | `0x8752` | break/pause inside a line |
| `{XXXX}` | any other Shift-JIS character | e.g. `{8179}` = 【 |
| `{XX}` | a single byte ≥ 0x80 | |

The `▼` that ends each line is added back automatically. Files are UTF-8.

### Charmaps

The game font only has ASCII Latin letters. Any other character needs a **charmap**
line `character=code` telling which font glyph to use (`2` hex digits = 1 byte,
`4` = a Shift-JIS code):

```
á=8540
ç=854C
```

`tools/font_glyphs.py` draws the new glyphs and writes the matching charmap. It
currently adds `á à â ã é ê í ó ô õ ú ü ç Á À Â Ã É Ê Í Ó Ô Õ Ú Ç º ª`; to support
another language, append entries to its `LETTERS` list.

## Tools reference

All tools print their usage when run without arguments.

### `fsbtext` (C)

```sh
./fsbtext extract <file.fsb|dir> [out_dir]
./fsbtext insert [-m charmap.txt] <original.fsb> <translation.txt> <out.fsb>
./fsbtext insert [-m charmap.txt] <fsb_dir> <txt_dir> <out_dir>
```

### `tools/ndsrom.py`: ROM file system

```sh
python3 tools/ndsrom.py list    rom.nds [prefix ...]          # e.g. list rom.nds scr/
python3 tools/ndsrom.py extract rom.nds out_dir [prefix ...]  # writes out_dir/<rom path>
python3 tools/ndsrom.py patch   rom.nds out.nds dir[:rom_dir/] ...
```

`patch` replaces each file in `dir` by name. When a name exists in several ROM folders
(there are three `file.dat`), target a folder with `dir:rom_dir/`, e.g. `build/etc:etc/`.
Files that fit are rewritten in place; bigger ones are appended, and the FAT, used size
and header CRC are updated.

### `tools/sir0text.py`: menu and data texts

```sh
python3 tools/sir0text.py extract etc/item.dat etc_item.txt
python3 tools/sir0text.py insert [-m charmap.txt] etc/item.dat etc_item.txt out/item.dat
```

### `tools/font_glyphs.py`: accented letters

```sh
python3 tools/font_glyphs.py <original_fonts_dir> <out_dir> [-c charmap.txt] [--preview[=kanji_s]]
```

`--preview` prints each new glyph as ASCII art so you can check it.

### `tools/title_buttons.py`: title screen buttons

```sh
python3 tools/title_buttons.py rom.nds <fonts_dir> buttons.tsv out_dir [-m charmap.txt] [--preview=sheet.png]
```

`buttons.tsv` has one `button<TAB>label` per line (template in
`examples/title_buttons.tsv`). The old label is painted over with the button's
background and the new one is drawn with the game font, outlined, in every variant
(normal, disabled, pressed). Labels that do not fit are rejected.

### `tools/at6p.py`: image compression

```sh
python3 tools/at6p.py d image.dat image.bin   # decompress
python3 tools/at6p.py c image.bin image.dat   # compress
```

## File formats

Brief notes; the details are in the comments at the top of each tool.

- **SIR0**: container used by the scripts, data files and fonts. Header `SIR0`, a
  pointer to a sub-header (0x04) and to a relocation list (0x08) that lists, as 7-bit
  varint deltas, the position of every pointer in the file. That list makes it possible
  to move data around and fix all pointers.
- **`.fsb` scripts**: bytecode, then the string pool (Shift-JIS, NUL-terminated,
  alphabetical), then a table of string pointers. The bytecode refers to strings by
  index; a spoken line is `28 <u16 speaker> 2F <u16 text>`, with the speaker an internal
  `&NAME` string (`&NOVEL` = narration, `&HERO` = Junpei's thoughts).
- **Fonts**: a table of glyphs sorted by code, each with position, advance and one
  16-bit mask per row.
- **AT6P**: an adaptive delta/bit-prefix compression used for images, reversed from the
  game's ARM9 code (routine `0x0200B108`).

## Contributing

Issues and pull requests are welcome, especially support for the remaining images,
other releases of the game, or more languages in `font_glyphs.py`.

## License

MIT (see [LICENSE](LICENSE)). This is a non-commercial fan project with no relation to
Spike Chunsoft or Aksys Games. 999 and its assets belong to their owners. Do not share
ROMs or game files.
