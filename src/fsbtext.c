/*
 * fsbtext - extracts and reinserts the text of the .fsb scripts of
 * 999: Nine Hours, Nine Persons, Nine Doors (Nintendo DS).
 *
 * .fsb layout (SIR0 container):
 *
 *   0x00  "SIR0"
 *   0x04  pointer to the sub-header
 *   0x08  pointer to the relocation list
 *   ....  script bytecode (refers to strings by their INDEX in the table)
 *   ....  string pool (Shift-JIS, NUL-terminated, packed back to back in
 *         table order), padded with 0xAA up to a 4-byte boundary
 *   tab   string pointer table: cnt * u32, one per string
 *   ....  other structures (label tables, file name, ...)
 *   sub   sub-header: [?, ?, cnt, tab, ?, ?]
 *   rel   SIR0 relocation list: the position of EVERY pointer in the file,
 *         stored as deltas in 7-bit varints, terminated by 0x00 and padded
 *         with 0xAA up to a 16-byte boundary.
 *
 * On insertion the pool is rebuilt with the new texts. Everything after it
 * moves by "delta" bytes, and the relocation list says exactly which u32
 * values are pointers that must be fixed.
 */

#include <ctype.h>
#include <dirent.h>
#include <stdarg.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define END_MARK_0 0x81
#define END_MARK_1 0xA5

typedef struct {
    uint8_t *data;
    size_t len, cap;
} Buf;

static void die(const char *fmt, ...) __attribute__((noreturn, format(printf, 1, 2)));
static void die(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "error: ");
    vfprintf(stderr, fmt, ap);
    fprintf(stderr, "\n");
    va_end(ap);
    exit(1);
}

static void buf_put(Buf *b, const void *p, size_t n) {
    if (b->len + n > b->cap) {
        size_t cap = b->cap ? b->cap : 256;
        while (cap < b->len + n) cap *= 2;
        b->data = realloc(b->data, cap);
        if (!b->data) die("out of memory");
        b->cap = cap;
    }
    memcpy(b->data + b->len, p, n);
    b->len += n;
}

static void buf_byte(Buf *b, uint8_t c) { buf_put(b, &c, 1); }

static void buf_str(Buf *b, const char *s) { buf_put(b, s, strlen(s)); }

static uint32_t rd32(const uint8_t *p) {
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void wr32(uint8_t *p, uint32_t v) {
    p[0] = v;
    p[1] = v >> 8;
    p[2] = v >> 16;
    p[3] = v >> 24;
}

static uint8_t *read_file(const char *path, size_t *len) {
    FILE *f = fopen(path, "rb");
    if (!f) die("cannot open %s: %s", path, strerror(errno));
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *d = malloc(n + 1);
    if (!d || fread(d, 1, n, f) != (size_t)n) die("failed to read %s", path);
    d[n] = 0;
    fclose(f);
    *len = n;
    return d;
}

static void write_file(const char *path, const void *d, size_t len) {
    FILE *f = fopen(path, "wb");
    if (!f) die("cannot create %s: %s", path, strerror(errno));
    if (fwrite(d, 1, len, f) != len) die("failed to write %s", path);
    fclose(f);
}

static int is_dir(const char *path) {
    struct stat st;
    return stat(path, &st) == 0 && S_ISDIR(st.st_mode);
}

static int ends_with(const char *s, const char *suf) {
    size_t a = strlen(s), b = strlen(suf);
    return a >= b && strcmp(s + a - b, suf) == 0;
}

static void base_name(const char *path, char *out, size_t outsz) {
    const char *b = strrchr(path, '/');
    b = b ? b + 1 : path;
    snprintf(out, outsz, "%s", b);
    char *dot = strrchr(out, '.');
    if (dot) *dot = 0;
}

static int cmp_str(const void *a, const void *b) {
    return strcmp(*(char *const *)a, *(char *const *)b);
}

static char **list_dir(const char *dir, const char *ext, int *count) {
    DIR *dp = opendir(dir);
    if (!dp) die("cannot open directory %s", dir);
    char **names = NULL;
    int n = 0;
    struct dirent *e;
    while ((e = readdir(dp))) {
        if (e->d_name[0] == '.' || !ends_with(e->d_name, ext)) continue;
        names = realloc(names, sizeof(char *) * (n + 1));
        names[n++] = strdup(e->d_name);
    }
    closedir(dp);
    qsort(names, n, sizeof(char *), cmp_str);
    *count = n;
    return names;
}

typedef struct {
    uint8_t *data;
    size_t len;
    uint32_t sub, rel, cnt, tab;
    uint32_t pool_start;
    uint32_t *ptrs;
    uint32_t *locs;        /* positions of every pointer (relocation list) */
    int nlocs;
} Fsb;

static void fsb_load(Fsb *f, const char *path) {
    memset(f, 0, sizeof *f);
    f->data = read_file(path, &f->len);
    const uint8_t *d = f->data;

    if (f->len < 16 || memcmp(d, "SIR0", 4) != 0) die("%s: not a SIR0 file", path);
    f->sub = rd32(d + 4);
    f->rel = rd32(d + 8);
    if (f->sub + 16 > f->len || f->rel >= f->len) die("%s: invalid header", path);
    f->cnt = rd32(d + f->sub + 8);
    f->tab = rd32(d + f->sub + 12);
    if (f->cnt == 0 || f->tab + 4 * f->cnt > f->len) die("%s: invalid string table", path);

    f->ptrs = malloc(sizeof(uint32_t) * f->cnt);
    for (uint32_t i = 0; i < f->cnt; i++) f->ptrs[i] = rd32(d + f->tab + 4 * i);
    f->pool_start = f->ptrs[0];

    /* rebuilding assumes a contiguous pool in table order */
    uint32_t pos = f->pool_start;
    for (uint32_t i = 0; i < f->cnt; i++) {
        if (f->ptrs[i] != pos) die("%s: string %u out of order in the pool", path, i);
        const uint8_t *z = memchr(d + pos, 0, f->tab - pos);
        if (!z) die("%s: string %u has no terminator", path, i);
        pos = (uint32_t)(z - d) + 1;
    }
    for (; pos < f->tab; pos++)
        if (d[pos] != 0xAA) die("%s: unexpected data between the pool and the table", path);

    uint32_t p = f->rel, cur = 0;
    for (;;) {
        uint32_t v = 0;
        uint8_t b;
        do {
            if (p >= f->len) die("%s: truncated relocation list", path);
            b = d[p++];
            v = (v << 7) | (b & 0x7F);
        } while (b & 0x80);
        if (v == 0) break;
        cur += v;
        f->locs = realloc(f->locs, sizeof(uint32_t) * (f->nlocs + 1));
        f->locs[f->nlocs++] = cur;
    }
}

static void fsb_free(Fsb *f) {
    free(f->data);
    free(f->ptrs);
    free(f->locs);
}

static const uint8_t *fsb_str(const Fsb *f, uint32_t i, size_t *len) {
    const uint8_t *s = f->data + f->ptrs[i];
    *len = strlen((const char *)s);
    return s;
}

static int is_sjis_lead(uint8_t c) { return (c >= 0x81 && c <= 0x9F) || (c >= 0xE0 && c <= 0xFC); }

/* only dialogue lines (ending in ▼) and menu choices (starting with \C5)
 * are text; everything else is function names, labels, file names etc.
 * and must not change */
static int is_translatable(const uint8_t *s, size_t n) {
    if (n >= 2 && s[n - 2] == END_MARK_0 && s[n - 1] == END_MARK_1) return 1;
    if (n >= 4 && s[0] == 0x87 && s[1] == 0x53 && s[2] == 'C' && s[3] == '5') return 1;
    return 0;
}

static void encode_line(Buf *out, const uint8_t *s, size_t n) {
    if (n >= 2 && s[n - 2] == END_MARK_0 && s[n - 1] == END_MARK_1) n -= 2;
    char tmp[16];
    for (size_t i = 0; i < n;) {
        uint8_t c = s[i];
        if (is_sjis_lead(c) && i + 1 < n) {
            uint16_t w = (c << 8) | s[i + 1];
            switch (w) {
            case 0x8272: buf_byte(out, '\''); break;
            case 0x8263: buf_byte(out, '"'); break;
            case 0x8753: buf_byte(out, '\\'); break;
            case 0x8752: buf_str(out, "{br}"); break;
            default:
                snprintf(tmp, sizeof tmp, "{%04X}", w);
                buf_str(out, tmp);
            }
            i += 2;
        } else if (c >= 0x80 || c < 0x20 || c == '{' || c == '}' || c == '\\' || c == '\'' || c == '"') {
            snprintf(tmp, sizeof tmp, "{%02X}", c);
            buf_str(out, tmp);
            i++;
        } else {
            buf_byte(out, c);
            i++;
        }
    }
}

/* Who is speaking: the bytecode shows a line as  28 <u16 speaker> 2F <u16 text>,
 * where the speaker is a string "&NAME" (internal names from the Japanese
 * version). Nicknames used before the codenames map to the US codename. */
static const struct { const char *sjis, *name; } SPEAKERS[] = {
    {"&NOVEL", "Narration"},
    {"&HERO", "Junpei (thinking)"},
    {"&\x8f\x7e\x95\xbd", "Junpei"},                       /* 淳平 */
    {"&\x83\x5a\x83\x75\x83\x93", "Seven"},                /* セブン */
    {"&\x8a\xe2\x92\x6a", "Seven"},                        /* 岩男 */
    {"&\x8e\x6c\x97\x74", "Clover"},                       /* 四葉 */
    {"&\x93\x8d\x90\x46\x94\xaf", "Clover"},               /* 桃色髪 */
    {"&\x94\xaa\x91\xe3", "Lotus"},                        /* 八代 */
    {"&\x97\x78\x82\xe8\x8e\x71", "Lotus"},                /* 踊り子 */
    {"&\x97\x78\x82\xe8\x8e\x71\x82\x51", "Lotus"},        /* 踊り子２ */
    {"&\x83\x54\x83\x93\x83\x5e", "Santa"},                /* サンタ */
    {"&\x8b\xe2\x94\xaf", "Santa"},                        /* 銀髪 */
    {"&\x88\xea\x8b\x7b", "Ace"},                          /* 一宮 */
    {"&\x8e\x82\x8e\x71\x89\xa5", "Ace"},                  /* 獅子翁 */
    {"&\x96\x7b\x8b\xbd", "Ace (Hongou)"},                 /* 本郷 */
    {"&\x8e\x87", "June"},                                 /* 紫 */
    {"&\x88\xa9", "June (Akane)"},                         /* 茜 */
    {"&\x88\xa9\x82\x51", "June"},                         /* 茜２ */
    {"&\x83\x6a\x83\x8b\x83\x58", "Snake"},                /* ニルス */
    {"&\x83\x6a\x83\x8b\x83\x58\x82\x51", "Snake"},        /* ニルス２ */
    {"&\x89\xa4\x8e\x71", "Snake"},                        /* 王子 */
    {"&\x92\xb9\x82\xcc\x91\x83", "9th Man"},              /* 鳥の巣 */
    {"&\x82\x58\x82\xcc\x92\x6a", "9th Man"},              /* ９の男 */
    {"&\x83\x5b\x83\x8d", "Zero"},                         /* ゼロ */
    {"&\x95\xfa\x91\x97", "Loudspeaker"},                  /* 放送 */
    {"&\x81\x48\x81\x48\x81\x48", "???"},                  /* ？？？ */
    {"&\x81\x48\x81\x48\x81\x48\x82\x50", "???"},          /* ？？？１ */
    {"&\x81\x7c\x81\x7c\x81\x7c", "---"},                  /* －－－ */
    {"&\x83\x66\x83\x6f", "debug"},                        /* デバ */
    {"&Q", "debug"},
};

static const char *speaker_name(const Fsb *f, uint32_t idx) {
    size_t len;
    const char *s = (const char *)fsb_str(f, idx, &len);
    for (size_t i = 0; i < sizeof SPEAKERS / sizeof *SPEAKERS; i++)
        if (strcmp(s, SPEAKERS[i].sjis) == 0) return SPEAKERS[i].name;
    return s[0] == '&' ? "?" : NULL;
}

typedef struct { uint32_t idx, pos; const char *who; } Ref;

static int cmp_ref(const void *a, const void *b) {
    const Ref *x = a, *y = b;
    return x->pos != y->pos ? (x->pos > y->pos) - (x->pos < y->pos) : (x->idx > y->idx) - (x->idx < y->idx);
}

static int extract_one(const char *fsb_path, const char *txt_path) {
    Fsb f;
    fsb_load(&f, fsb_path);
    Buf out = {0};
    char name[256], tmp[32];
    base_name(fsb_path, name, sizeof name);
    buf_str(&out, "# ");
    buf_str(&out, name);
    buf_str(&out, ".fsb\n");

    /* the pool is sorted alphabetically, so story order comes from the
     * first reference to each string in the bytecode */
    Ref *refs = calloc(f.cnt, sizeof(Ref));
    for (uint32_t i = 0; i < f.cnt; i++) { refs[i].idx = i; refs[i].pos = UINT32_MAX; }
    const uint8_t *d = f.data;
    for (uint32_t o = 0x10; o + 3 <= f.pool_start; o++) {
        if (d[o] != 0x2F) continue;
        uint32_t i = d[o + 1] | d[o + 2] << 8;
        if (i >= f.cnt || refs[i].pos != UINT32_MAX) continue;
        size_t len;
        const uint8_t *s = fsb_str(&f, i, &len);
        if (!is_translatable(s, len)) continue;
        refs[i].pos = o;
        if (o >= 3 && d[o - 3] == 0x28) {
            uint32_t k = d[o - 2] | d[o - 1] << 8;
            if (k < f.cnt) refs[i].who = speaker_name(&f, k);
        }
    }
    qsort(refs, f.cnt, sizeof(Ref), cmp_ref);

    int n = 0;
    for (uint32_t r = 0; r < f.cnt; r++) {
        uint32_t i = refs[r].idx;
        size_t len;
        const uint8_t *s = fsb_str(&f, i, &len);
        if (!is_translatable(s, len)) continue;
        buf_str(&out, "\n# ");
        buf_str(&out, refs[r].who ? refs[r].who : "-");
        buf_str(&out, ": ");
        encode_line(&out, s, len);
        snprintf(tmp, sizeof tmp, "\n[%04u]\n", i);
        buf_str(&out, tmp);
        encode_line(&out, s, len);
        buf_byte(&out, '\n');
        n++;
    }
    free(refs);
    write_file(txt_path, out.data, out.len);
    free(out.data);
    fsb_free(&f);
    printf("%s -> %s (%d texts)\n", fsb_path, txt_path, n);
    return n;
}

static void cmd_extract(const char *in, const char *outdir) {
    mkdir(outdir, 0755);
    char txt[1024], name[256], path[1024];
    if (!is_dir(in)) {
        base_name(in, name, sizeof name);
        snprintf(txt, sizeof txt, "%s/%s.txt", outdir, name);
        extract_one(in, txt);
        return;
    }
    int count, total = 0;
    char **files = list_dir(in, ".fsb", &count);
    for (int i = 0; i < count; i++) {
        snprintf(path, sizeof path, "%s/%s", in, files[i]);
        base_name(files[i], name, sizeof name);
        snprintf(txt, sizeof txt, "%s/%s.txt", outdir, name);
        total += extract_one(path, txt);
        free(files[i]);
    }
    free(files);
    printf("%d files, %d texts extracted.\n", count, total);
}

typedef struct {
    uint32_t cp;
    uint8_t bytes[2];
    int n;
} MapEntry;

static MapEntry *g_map;
static int g_nmap;

static int utf8_decode(const uint8_t *s, size_t n, uint32_t *cp) {
    if (s[0] < 0x80) { *cp = s[0]; return 1; }
    int len = (s[0] & 0xE0) == 0xC0 ? 2 : (s[0] & 0xF0) == 0xE0 ? 3 : (s[0] & 0xF8) == 0xF0 ? 4 : 0;
    if (!len || (size_t)len > n) return 0;
    uint32_t v = s[0] & (0x7F >> len);
    for (int i = 1; i < len; i++) {
        if ((s[i] & 0xC0) != 0x80) return 0;
        v = (v << 6) | (s[i] & 0x3F);
    }
    *cp = v;
    return len;
}

static int parse_hex(const char *s, size_t n, uint32_t *v) {
    if (n == 0 || n > 8) return 0;
    *v = 0;
    for (size_t i = 0; i < n; i++) {
        if (!isxdigit((unsigned char)s[i])) return 0;
        *v = *v * 16 + (isdigit((unsigned char)s[i]) ? s[i] - '0' : (tolower((unsigned char)s[i]) - 'a' + 10));
    }
    return 1;
}

static void load_charmap(const char *path) {
    size_t len;
    char *d = (char *)read_file(path, &len);
    int lineno = 0;
    for (char *line = strtok(d, "\n"); line; line = strtok(NULL, "\n")) {
        lineno++;
        line[strcspn(line, "\r")] = 0;
        if (!line[0] || line[0] == '#') continue;
        uint32_t cp;
        int cl = utf8_decode((uint8_t *)line, strlen(line), &cp);
        uint32_t v;
        char *hex = line + cl + 1;
        size_t hl = strlen(hex);
        if (!cl || line[cl] != '=' || !parse_hex(hex, hl, &v) || (hl != 2 && hl != 4))
            die("%s:%d: invalid line (expected  á=XXXX)", path, lineno);
        g_map = realloc(g_map, sizeof(MapEntry) * (g_nmap + 1));
        MapEntry *m = &g_map[g_nmap++];
        m->cp = cp;
        m->n = hl / 2;
        if (m->n == 2) { m->bytes[0] = v >> 8; m->bytes[1] = v; }
        else m->bytes[0] = v;
    }
    free(d);
}

static const MapEntry *map_find(uint32_t cp) {
    for (int i = 0; i < g_nmap; i++)
        if (g_map[i].cp == cp) return &g_map[i];
    return NULL;
}

static int decode_line(Buf *out, const char *line, const char *where) {
    const uint8_t *s = (const uint8_t *)line;
    size_t n = strlen(line);
    for (size_t i = 0; i < n;) {
        uint8_t c = s[i];
        if (c == '\'') { buf_byte(out, 0x82); buf_byte(out, 0x72); i++; }
        else if (c == '"') { buf_byte(out, 0x82); buf_byte(out, 0x63); i++; }
        else if (c == '\\') { buf_byte(out, 0x87); buf_byte(out, 0x53); i++; }
        else if (c == '{') {
            const char *close = strchr(line + i, '}');
            if (!close) { fprintf(stderr, "%s: '{' without '}'\n", where); return 0; }
            size_t tl = close - (line + i) - 1;
            const char *tok = line + i + 1;
            uint32_t v;
            if (tl == 2 && strncmp(tok, "br", 2) == 0) { buf_byte(out, 0x87); buf_byte(out, 0x52); }
            else if (tl == 4 && parse_hex(tok, 4, &v)) { buf_byte(out, v >> 8); buf_byte(out, v); }
            else if (tl == 2 && parse_hex(tok, 2, &v)) buf_byte(out, v);
            else { fprintf(stderr, "%s: unknown code {%.*s}\n", where, (int)tl, tok); return 0; }
            i += tl + 2;
        } else if (c < 0x80) {
            if (c < 0x20 && c != '\t') { fprintf(stderr, "%s: control character 0x%02X\n", where, c); return 0; }
            buf_byte(out, c);
            i++;
        } else {
            uint32_t cp;
            int cl = utf8_decode(s + i, n - i, &cp);
            if (!cl) { fprintf(stderr, "%s: text is not valid UTF-8\n", where); return 0; }
            const MapEntry *m = map_find(cp);
            if (!m) {
                fprintf(stderr, "%s: character '%.*s' (U+%04X) is not in the game font; "
                                "add it to the charmap (-m)\n", where, cl, line + i, cp);
                return 0;
            }
            buf_put(out, m->bytes, m->n);
            i += cl;
        }
    }
    return 1;
}

/* returns one Buf per string; data == NULL keeps the original */
static Buf *load_translation(const char *txt_path, const Fsb *f, int *errors, int *changed) {
    size_t len;
    char *d = (char *)read_file(txt_path, &len);
    Buf *tr = calloc(f->cnt, sizeof(Buf));
    long cur = -1;
    int lineno = 0;
    *errors = *changed = 0;

    /* walk the lines by hand (strtok would skip empty lines) */
    char *p = d;
    while (p && *p) {
        char *nl = strchr(p, '\n');
        if (nl) *nl = 0;
        lineno++;
        p[strcspn(p, "\r")] = 0;
        char *line = p;
        p = nl ? nl + 1 : NULL;

        if (lineno == 1 && (uint8_t)line[0] == 0xEF && (uint8_t)line[1] == 0xBB && (uint8_t)line[2] == 0xBF)
            line += 3;

        unsigned idx;
        if (line[0] == '[') {
            char *rb = strchr(line, ']');
            int ok = rb && rb[1] == 0 && rb - line > 1;
            for (char *q = line + 1; ok && q < rb; q++) ok = isdigit((unsigned char)*q);
            if (ok) {
                idx = (unsigned)strtoul(line + 1, NULL, 10);
                if (idx >= f->cnt) {
                    fprintf(stderr, "%s:%d: index [%u] does not exist (the file has %u strings)\n",
                            txt_path, lineno, idx, f->cnt);
                    (*errors)++;
                    cur = -2;
                } else {
                    size_t ol;
                    const uint8_t *os = fsb_str(f, idx, &ol);
                    if (!is_translatable(os, ol)) {
                        fprintf(stderr, "%s:%d: [%u] is not translatable text\n", txt_path, lineno, idx);
                        (*errors)++;
                        cur = -2;
                    } else {
                        cur = idx;
                    }
                }
                continue;
            }
        }
        if (cur == -2) { cur = -1; continue; }
        if (cur < 0) {
            if (line[0] && line[0] != '#')
                fprintf(stderr, "%s:%d: warning: line outside a [NNNN] block, ignored\n", txt_path, lineno);
            continue;
        }

        char where[1100];
        snprintf(where, sizeof where, "%s:%d [%04ld]", txt_path, lineno, cur);
        Buf b = {0};
        if (!decode_line(&b, line, where)) {
            (*errors)++;
            free(b.data);
        } else {
            size_t ol;
            const uint8_t *os = fsb_str(f, cur, &ol);
            if (ol >= 2 && os[ol - 2] == END_MARK_0 && os[ol - 1] == END_MARK_1) {
                buf_byte(&b, END_MARK_0);
                buf_byte(&b, END_MARK_1);
            }
            if (memchr(b.data, 0, b.len)) {
                fprintf(stderr, "%s: the text cannot contain byte 00\n", where);
                (*errors)++;
            }
            if (b.len != ol || memcmp(b.data, os, ol) != 0) (*changed)++;
            free(tr[cur].data);
            tr[cur] = b;
        }
        cur = -1;
    }
    free(d);
    return tr;
}

static void put_varint(Buf *b, uint32_t v) {
    uint8_t tmp[5];
    int n = 0;
    do { tmp[n++] = v & 0x7F; v >>= 7; } while (v);
    while (n > 1) buf_byte(b, tmp[--n] | 0x80);
    buf_byte(b, tmp[0]);
}

static void rebuild(const Fsb *f, Buf *tr, Buf *out) {
    const uint8_t *d = f->data;
    uint32_t *newptr = malloc(sizeof(uint32_t) * f->cnt);

    buf_put(out, d, f->pool_start);

    for (uint32_t i = 0; i < f->cnt; i++) {
        newptr[i] = (uint32_t)out->len;
        if (tr[i].data) buf_put(out, tr[i].data, tr[i].len);
        else { size_t l; const uint8_t *s = fsb_str(f, i, &l); buf_put(out, s, l); }
        buf_byte(out, 0);
    }
    while (out->len % 4) buf_byte(out, 0xAA);
    int64_t delta = (int64_t)out->len - f->tab;

    buf_put(out, d + f->tab, f->rel - f->tab);

    uint32_t *newlocs = malloc(sizeof(uint32_t) * f->nlocs);
    for (int k = 0; k < f->nlocs; k++) {
        uint32_t loc = f->locs[k];
        if (loc >= f->pool_start && loc < f->tab) die("pointer inside the string pool (unexpected layout)");
        uint32_t nloc = loc >= f->tab ? (uint32_t)(loc + delta) : loc;
        uint32_t v = rd32(d + loc), nv = v;
        if (v >= f->pool_start && v < f->tab) {
            uint32_t lo = 0, hi = f->cnt;
            while (lo < hi) {
                uint32_t mid = (lo + hi) / 2;
                if (f->ptrs[mid] < v) lo = mid + 1; else hi = mid;
            }
            if (lo >= f->cnt || f->ptrs[lo] != v) die("pointer into the middle of a string (0x%X)", v);
            nv = newptr[lo];
        } else if (v >= f->tab) {
            nv = (uint32_t)(v + delta);
        }
        wr32(out->data + nloc, nv);
        newlocs[k] = nloc;
    }

    uint32_t prev = 0;
    for (int k = 0; k < f->nlocs; k++) {
        put_varint(out, newlocs[k] - prev);
        prev = newlocs[k];
    }
    buf_byte(out, 0);
    while (out->len % 16) buf_byte(out, 0xAA);

    free(newptr);
    free(newlocs);
}

static int insert_one(const char *fsb_path, const char *txt_path, const char *out_path) {
    Fsb f;
    fsb_load(&f, fsb_path);
    int errors, changed;
    Buf *tr = load_translation(txt_path, &f, &errors, &changed);
    if (errors) {
        fprintf(stderr, "%s: %d error(s), file NOT written\n", txt_path, errors);
    } else {
        Buf out = {0};
        rebuild(&f, tr, &out);
        write_file(out_path, out.data, out.len);
        printf("%s + %s -> %s (%d texts changed, %zu -> %zu bytes)\n",
               fsb_path, txt_path, out_path, changed, f.len, out.len);
        free(out.data);
    }
    for (uint32_t i = 0; i < f.cnt; i++) free(tr[i].data);
    free(tr);
    fsb_free(&f);
    return errors == 0;
}

static void cmd_insert(const char *fsb_in, const char *txt_in, const char *out) {
    if (!is_dir(fsb_in)) {
        if (!insert_one(fsb_in, txt_in, out)) exit(1);
        return;
    }
    if (!is_dir(txt_in)) die("when the original is a directory, the txt must be a directory too");
    mkdir(out, 0755);
    int count, failed = 0, done = 0;
    char **files = list_dir(fsb_in, ".fsb", &count);
    char fsb[1024], txt[1024], dst[1024], name[256];
    for (int i = 0; i < count; i++) {
        base_name(files[i], name, sizeof name);
        snprintf(fsb, sizeof fsb, "%s/%s", fsb_in, files[i]);
        snprintf(txt, sizeof txt, "%s/%s.txt", txt_in, name);
        snprintf(dst, sizeof dst, "%s/%s", out, files[i]);
        struct stat st;
        if (stat(txt, &st) != 0) {
            size_t len;
            uint8_t *d = read_file(fsb, &len);
            write_file(dst, d, len);
            free(d);
        } else if (insert_one(fsb, txt, dst)) {
            done++;
        } else {
            failed++;
        }
        free(files[i]);
    }
    free(files);
    printf("%d translated files inserted, %d with errors.\n", done, failed);
    if (failed) exit(1);
}

static void usage(void) {
    printf("fsbtext - text of the .fsb scripts of 999 (NDS)\n\n"
           "  fsbtext extract <file.fsb|dir> [out_dir]\n"
           "      Writes one .txt per .fsb (default out_dir: 'texts').\n\n"
           "  fsbtext insert [-m charmap.txt] <original.fsb> <translation.txt> <out.fsb>\n"
           "  fsbtext insert [-m charmap.txt] <fsb_dir> <txt_dir> <out_dir>\n"
           "      Rebuilds the .fsb with the translated text, fixing every pointer.\n"
           "      In directory mode, a .fsb without a matching .txt is copied as-is.\n");
}

int main(int argc, char **argv) {
    if (argc < 2) { usage(); return 1; }
    if (strcmp(argv[1], "extract") == 0 && (argc == 3 || argc == 4)) {
        cmd_extract(argv[2], argc == 4 ? argv[3] : "texts");
        return 0;
    }
    if (strcmp(argv[1], "insert") == 0) {
        int a = 2;
        if (argc > 3 && strcmp(argv[a], "-m") == 0) { load_charmap(argv[a + 1]); a += 2; }
        if (argc - a == 3) { cmd_insert(argv[a], argv[a + 1], argv[a + 2]); return 0; }
    }
    usage();
    return 1;
}
