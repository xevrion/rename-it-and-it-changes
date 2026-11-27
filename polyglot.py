#!/usr/bin/env python3
"""rename-it-and-it-changes: one file that is a PNG, an HTML page, a ZIP, a PDF,
a TAR, a shell script and an ISO disk image, all at once, same bytes.

usage:
  python3 polyglot.py                         # build index.html with every face
  python3 polyglot.py -o out.png              # same thing, different name (it's the same bytes anyway)
  python3 polyglot.py --faces png,zip         # build an earlier stage, only some faces
  python3 polyglot.py --map                   # print the byte map the builder recorded, as json
  python3 polyglot.py --expect-sh             # print what the shell face should print

standard library only. every face is its own small function below, and they
all write into one Layout, which is just a bytearray plus a cursor plus notes
about which format owns which bytes.
"""
import argparse, calendar, json, math, os, struct, sys, textwrap, zlib

FACES = ['png', 'html', 'zip', 'pdf', 'tar', 'sh', 'iso']
COLORS = {'png': '#e3ae1f', 'html': '#cf4f93', 'zip': '#3d8a5c', 'pdf': '#c8432f',
          'tar': '#8b5e3c', 'sh': '#2f6db5', 'iso': '#6c4fa6'}
FOLDER = 'rename-it-and-it-changes'
TITLE = 'rename it and it changes'
EPOCH = calendar.timegm((2026, 11, 27, 0, 0, 0))
HERE = os.path.dirname(os.path.abspath(__file__))
PAYLOAD = ['polyglot.py', 'README.md', 'BUILDING.md', 'verify.sh']
PNG_SIG = b'\x89PNG\r\n\x1a\n'
ISO_BASE = 16 * 2048          # volume descriptors start at sector 16, byte 32768
ISO_SECTORS = 9               # pvd, joliet svd, terminator, 4 path tables, 2 root dirs
IMG_SLOT = 16384               # bytes reserved for PLTE + IDAT + padding
JS_OPEN, JS_CLOSE = b'/*@' + b'js{*/', b'/*}js' + b'@*/'

# bytes that would break bash on line 3 (the IHDR line), or open a tag in html
SH_BAD = set(b'\n\'"`()<>;&|#\\$!{}[]*?~')
SH_OPEN = b" 2>/dev/null;:<<'EOT'\n"


# ---------------------------------------------------------------- the layout

class Layout:
    def __init__(self):
        self.buf = bytearray()
        self.cur = 0
        self.marks = []          # (face, start, end, kind, role)
        self.chunks = []         # [type, header_offset]
        self.fixups = []         # run after chunk lengths are known

    def at(self, pos, data):
        end = pos + len(data)
        if end > len(self.buf):
            self.buf.extend(bytes(end - len(self.buf)))
        self.buf[pos:end] = data

    def put(self, data, face=None, role=None, kind='read'):
        start = self.cur
        self.at(start, data)
        self.cur += len(data)
        if face:
            self.mark(face, start, self.cur, role, kind)
        return start

    def pad_to(self, pos):
        # only moves the cursor: fields written ahead of it (tar header, zip header) must survive
        assert pos >= self.cur, f'layout overflow: need {self.cur} <= {pos}'
        if pos > len(self.buf):
            self.buf.extend(bytes(pos - len(self.buf)))
        self.cur = pos

    def mark(self, face, start, end, role, kind='read'):
        if end > start:
            self.marks.append((face, start, end, kind, role))

    def boundary(self, ctype, safe_len=False):
        """end the current png chunk and start a new one: crc(4) + length(4) + type(4).
        it can land anywhere the other formats don't look."""
        if safe_len:  # heAd's length bytes sit on bash line 3, nudge until they're harmless
            while SH_BAD & set(struct.pack('>I', self.cur - (self.chunks[-1][1] + 8))):
                self.put(b'\0')
        self.chunks.append([ctype, self.cur + 4])
        self.put(bytes(12))
        return self.cur


def png_chunk_ranges(L):
    out = []
    for i, (t, h) in enumerate(L.chunks):
        end = L.chunks[i + 1][1] - 4 if i + 1 < len(L.chunks) else h + 8
        out.append((t, h, h + 8, end))
    return out


def finalize(L):
    ranges = png_chunk_ranges(L)
    for t, h, ds, de in ranges:
        L.at(h, struct.pack('>I', de - ds) + t.encode())

    def crcs():
        for t, h, ds, de in ranges:
            L.at(de, struct.pack('>I', zlib.crc32(bytes(L.buf[h + 4:de])) & 0xffffffff))
    crcs()
    for fn in L.fixups:
        fn()
    crcs()   # tar checksums changed bytes inside chunks, so the crcs go last
    L.mark('png', 0, 8, 'signature')
    for t, h, ds, de in ranges:
        L.mark('png', h, ds, f'chunk header, {t}, {de - ds} bytes')
        if t[0].isupper():
            L.mark('png', ds, de, f'{t} data')
        L.mark('png', de, de + 4, f'{t} crc')
    return bytes(L.buf)


# ---------------------------------------------------------------- png face

def ihdr_bytes(w, h):
    data = struct.pack('>IIBBBBB', w, h, 8, 3, 0, 0, 0)   # 8 bit, palette
    body = b'IHDR' + data
    return struct.pack('>I', 13) + body + struct.pack('>I', zlib.crc32(body) & 0xffffffff)


def find_shell_safe_size(w0, h0):
    """walk image sizes until no byte of the IHDR chunk can upset bash"""
    tries = 0
    for dw in range(64):
        for dh in range(64):
            tries += 1
            if not SH_BAD & set(ihdr_bytes(w0 + dw, h0 + dh)):
                return w0 + dw, h0 + dh, tries
    raise SystemExit('no shell safe ihdr found')


def png_start(L, w, h):
    L.put(PNG_SIG)
    L.chunks.append(['IHDR', 8])
    L.put(ihdr_bytes(w, h)[:-4])
    return L.boundary('heAd')          # data of the first private chunk starts at 41


def png_image(L, img):
    palette, pixels = img
    L.boundary('PLTE')
    L.put(palette)
    L.boundary('IDAT')
    L.put(pixels)


# ---------------------------------------------------------------- the picture

def _font():
    raw = ("0e11111f111111 1e11111e11111e 0e11101010110e 1c12111111121c 1f10101e10101f "
           "1f10101e101010 0e11101711110f 1111111f111111 0e04040404040e 0702020202120c "
           "11121418141211 1010101010101f 111b1515111111 11111915131111 0e11111111110e "
           "1e11111e101010 0e11111115120d 1e11111e141211 0f10100e01011e 1f040404040404 "
           "1111111111110e 11111111110a04 1111111515150a 11110a040a1111 1111110a040404 "
           "1f01020408101f 0e11131519110e 040c040404040e 0e11010204081f 1f02040201110e "
           "02060a121f0202 1f101e0101110e 0608101e11110e 1f010204080808 0e11110e11110e "
           "0e11110f01020c 00000000000000 00000000000c0c 000000000c0408 0000001f000000 "
           "00010204081000 000c0c000c0c00 0c040800000000 02040808080402 08040202020408 "
           "0004041f040400 00001f001f0000 08040201020408 0000000000001f").split()
    chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,-/:'()+=>_"
    out = {}
    for c, h in zip(chars, raw):
        out[c] = [int(h[i:i + 2], 16) for i in range(0, 14, 2)]
    return out


FONT = _font()


def hexrgb(s):
    return tuple(int(s[i:i + 2], 16) for i in (1, 3, 5))


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


PAPER, INK, RULE, SOFT = (244, 242, 236), (27, 29, 26), (217, 213, 201), (150, 146, 136)


def pattern(face, x, y):
    """lithology patterns, the way a geologist draws rock types in a core log"""
    if face == 'png':  return (x % 6 == 1 and y % 6 == 1) or (x % 6 == 4 and y % 6 == 4)
    if face == 'html': return (x - abs(y % 8 - 4)) % 10 == 0
    if face == 'zip':  return y % 6 == 2 and (x // 5 + y // 6) % 2 == 0
    if face == 'pdf':  return y % 8 == 0 or (x + (6 if (y // 8) % 2 else 0)) % 12 == 0
    if face == 'tar':  return (x + y) % 7 == 0
    if face == 'sh':   return (x + y) % 9 == 0 or (x - y) % 9 == 0
    if face == 'iso':  return y % 10 < 3 and (x % 10 == 5 - y % 10 or x % 10 == 5 + y % 10)
    return False


def weights(segs):
    return [1 + int(math.log2(b - a + 1)) for a, b, on in segs]


def render_image(w, h, segs, faces):
    pal = [PAPER, INK, RULE, SOFT]
    idx = {}
    for f in FACES:
        c = hexrgb(COLORS[f])
        idx[f] = len(pal)
        pal += [c, mix(c, INK, 0.45), mix(c, PAPER, 0.72), mix(c, PAPER, 0.55)]
    rows = [bytearray(w) for _ in range(h)]

    def rect(x0, y0, x1, y1, c):
        for y in range(max(0, y0), min(h, y1)):
            rows[y][max(0, x0):min(w, x1)] = bytes([c]) * (min(w, x1) - max(0, x0))

    def text(x, y, s, scale, c):
        for ch in s.upper():
            g = FONT.get(ch, FONT[' '])
            for r, bits in enumerate(g):
                for col in range(5):
                    if bits & (16 >> col):
                        rect(x + col * scale, y + r * scale, x + (col + 1) * scale, y + (r + 1) * scale, c)
            x += 6 * scale

    text(40, 34, TITLE, 6, 1)
    text(42, 92, 'this picture is a map of the file it lives in', 2, 3)
    x0, x1 = 150, w - 40
    wt = weights(segs)
    total = sum(wt) or 1
    xs, acc = [], 0
    for v in wt:
        xs.append(x0 + round(acc * (x1 - x0) / total))
        acc += v
    xs.append(x1)
    shown = [f for f in FACES if f in faces]
    th, gap, y = 46, 12, 140
    for f in shown:
        text(40, y + 13, f, 3, 1)
        base = idx[f]
        rect(x0, y, x1, y + th, 0)
        for i, (a, b, on) in enumerate(segs):
            k = on.get(f)
            if not k:
                continue
            fill, ink = (base, base + 1) if k == 'read' else (base + 2, base + 3)
            for yy in range(y, y + th):
                row = rows[yy]
                for xx in range(xs[i], xs[i + 1]):
                    row[xx] = ink if pattern(f, xx, yy) else fill
        for xx in xs:
            rect(xx, y, xx + 1, y + th, 2)
        rect(x0, y - 1, x1, y, 1); rect(x0, y + th, x1, y + th + 1, 1)
        rect(x0 - 1, y - 1, x0, y + th + 1, 1); rect(x1, y - 1, x1 + 1, y + th + 1, 1)
        y += th + gap
    text(x0, y + 6, 'byte 0', 2, 3)
    text(x1 - 6 * 2 * 8, y + 6, 'last byte', 2, 3)
    text(40, h - 40, 'rename me: .png .html .zip .pdf .tar .sh .iso', 2, 1)
    raw = b''.join(b'\0' + bytes(r) for r in rows)
    return b''.join(bytes(c) for c in pal), zlib.compress(raw, 9)


# ---------------------------------------------------------------- tar face

def paxrec(key, value):
    body = b' %s=%s\n' % (key, value)
    n = len(body) + 1
    while len(str(n)) + len(body) != n:
        n += 1
    return str(n).encode() + body


def tar_fields(L, pos, size, typeflag, name=None):
    if name is not None:
        L.at(pos, name.encode()[:100].ljust(100, b'\0'))
    L.at(pos + 100, b'0000644\0' b'0000000\0' b'0000000\0' + b'%011o\0' % size + b'%011o\0' % EPOCH)
    L.at(pos + 148, b' ' * 8)
    L.at(pos + 156, typeflag)
    L.at(pos + 257, b'ustar\x0000')
    L.at(pos + 265, b'polyglot'.ljust(32, b'\0') + b'polyglot'.ljust(32, b'\0'))

    def checksum():
        L.at(pos + 148, b' ' * 8)
        L.at(pos + 148, b'%06o\0 ' % sum(L.buf[pos:pos + 512]))
    L.fixups.append(checksum)


def tar_comment_open(L):
    """a pax 'comment' record with a fixed 6 digit length (leading zeros are legal),
    so it can be opened now and closed after everything inside it is placed"""
    rs = L.put(b'000000 comment=')
    L.mark('tar', rs, L.cur, 'pax record, comment= (tar parses it and throws the value away)')
    return rs


def tar_comment_close(L, rs, path_rec, align):
    data = roundup(L.cur + 1 + len(path_rec) + 512, align)
    L.pad_to(data - 512 - len(path_rec) - 1)
    L.put(b'\n')
    L.at(rs, b'%06d' % (L.cur - rs))
    L.mark('tar', rs + 15, L.cur, 'comment value, discarded by tar', 'raw')
    L.put(path_rec, 'tar', 'pax record, path= (the real name of the next file)')
    return data


def roundup(n, k):
    return -(-n // k) * k


# ---------------------------------------------------------------- zip face

DOS_TIME, DOS_DATE = 0, ((2026 - 1980) << 9) | (11 << 5) | 27


def zip_local_header(f, extra):
    name = f['zipname'].encode()
    ext = b''
    if extra:
        ext = struct.pack('<HH', 0x7970, extra - 4) + bytes(extra - 4)  # unknown id, readers skip it
    return struct.pack('<IHHHHHIIIHH', 0x04034b50, 10, 0, 0, DOS_TIME, DOS_DATE,
                       f['crc'], f['size'], f['size'], len(name), len(ext)) + name + ext


def zip_central(L, files, trailer, sector_pad=False):
    cd = L.cur
    for f in files:
        name = f['zipname'].encode()
        L.put(struct.pack('<IHHHHHHIIIHHHHHII', 0x02014b50, 0x031e, 10, 0, 0, DOS_TIME, DOS_DATE,
                          f['crc'], f['size'], f['size'], len(name), 0, 0, 0, 0,
                          0o100644 << 16, f['lfh']) + name,
              'zip', f'central directory entry, {f["zipname"]}')
    eocd = L.cur
    tail = len(trailer) + 16            # the pdf trailer, then the IEND chunk's crc + 12 byte chunk
    pad = -(eocd + 22 + tail) % 2048 if sector_pad else 0   # hdiutil wants whole sectors
    comment = pad + tail
    L.put(struct.pack('<IHHHHIIH', 0x06054b50, 0, 0, len(files), len(files), eocd - cd, cd, comment),
          'zip', 'end of central directory, comment length covers the rest of the file')
    L.mark('zip', L.cur, L.cur + comment, 'zip comment, ignored', 'raw')
    L.pad_to(L.cur + pad)
    return eocd


# ---------------------------------------------------------------- pdf face

PDF_HEADER = b'%PDF-1.7\n'

FACE_TEXT = {
    'png': ("PNG", "rename it .png, Preview shows a picture",
            "the file starts with the 8 byte png signature and an IHDR chunk, like every png. after that "
            "a png is just chunks: a 4 byte length, a 4 letter type, the data, and a crc. if the first "
            "letter of the type is lowercase the chunk is ancillary, so a decoder that doesn't know it "
            "skips it, and the third letter has to be uppercase (reserved bit). every other format lives "
            "inside chunks called heAd, scRp, isOv, fiLe, pdFb and ziPd, which Preview walks past without "
            "a word. the only chunks it decodes are IHDR, PLTE, IDAT and IEND."),
    'html': ("HTML", "rename it .html, the browser runs a page",
             "browsers parse html from byte 0 and never give up, so the png signature and the tar header "
             "turn into text, and css hides it. the real markup starts a few hundred bytes in and ends with "
             "<plaintext>, a tag so old it's deprecated, which turns everything after it into raw text, so "
             "no later byte can ever be read as a tag. the script that draws the page is stored in that "
             "raw text and gets pulled back out and run."),
    'zip': ("ZIP", "rename it .zip, Archive Utility unpacks a folder",
            "zip readers start at the END. they look for the end of central directory record, which says "
            "where the central directory is, which says where each file's local header is, by absolute "
            "offset. so whatever comes before doesn't matter. the eocd also has a comment length, and i set "
            "it to cover everything after the record, the pdf trailer and the png IEND, so the zip ends "
            "exactly where the file does. the files are stored uncompressed, and their local headers hide "
            "inside the tar headers."),
    'pdf': ("PDF", "rename it .pdf, Preview shows these pages",
            "pdf readers accept the %PDF- header anywhere in the first 1024 bytes, so it sits at byte 158, "
            "inside the linkname field of the first tar header. then they read from the end: startxref "
            "points at the xref table, and the table points at every object. startxref lives inside the "
            "zip comment. the catch is that Preview counts xref offsets from where %PDF- is, not from byte "
            "0, so every offset in the table is 158 less than the real one."),
    'tar': ("TAR", "rename it .tar, tar -xf gives you the folder",
            "a tar is a row of 512 byte blocks and the first one is a header. this file's first header has "
            "the png signature and the IHDR sitting in its name field, which would be an awful filename, so "
            "that header is a pax extended header (typeflag x), whose name nobody uses. its first record is "
            "a comment= that swallows the page, the script, the iso and the picture, and its second record "
            "is path=, the real name of the first file. the checksums get fixed up last."),
    'sh': ("SH", "run bash on it, it prints its own map",
           "bash only refuses a file as binary if its first line has a NUL in it, and the png signature's "
           "first line (89 50 4E 47 0D) has none. lines 1 and 2 fail as unknown commands. line 3 is the "
           "IHDR chunk, and its width and height were searched until none of its bytes is a quote, a paren "
           "or a backtick, then it ends with 2>/dev/null and opens a heredoc that swallows the tar header "
           "and the page. the script runs and exits before bash ever sees the binary part."),
    'iso': ("ISO", "rename it .iso, Finder mounts it as a disk",
            "iso 9660 ignores the first 32 KB of a disc (the system area) and starts its volume descriptors "
            "at byte 32768, so a png chunk was placed to start its data exactly there. iso addresses files "
            "by 2048 byte sectors, so every file in here starts on a 2048 boundary, which is also a 512 "
            "boundary for tar, and the iso points at the same bytes the tar and the zip point at. each file "
            "is stored once and three archives list it."),
}


def pdf_escape(s):
    return s.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')


class Page:
    def __init__(self):
        self.ops = []

    def rect(self, x, y, w, h, rgb):
        r, g, b = (c / 255 for c in rgb)
        self.ops.append(f'{r:.3f} {g:.3f} {b:.3f} rg {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f')

    def text(self, x, y, font, size, s, rgb=INK):
        r, g, b = (c / 255 for c in rgb)
        self.ops.append(f'{r:.3f} {g:.3f} {b:.3f} rg BT /{font} {size} Tf {x} {y} Td ({pdf_escape(s)}) Tj ET')

    def bytes(self):
        return '\n'.join(self.ops).encode('latin-1')


def pdf_strip(p, segs, faces, y, hl=None):
    x0, x1 = 110, 744
    wt = weights(segs)
    total = sum(wt) or 1
    th = 30 if hl is None else 22
    for f in [f for f in FACES if f in faces]:
        p.text(48, y + th / 2 - 4, 'F2', 11, f.upper(), INK if hl in (None, f) else SOFT)
        p.rect(x0, y, x1 - x0, th, (255, 255, 255))
        acc = 0
        c = hexrgb(COLORS[f]) if hl in (None, f) else (190, 186, 176)
        runs = []                       # merge neighbours of the same kind, or the joins show as hairlines
        for (a, b, on), v in zip(segs, wt):
            k = on.get(f)
            if runs and runs[-1][0] == k:
                runs[-1][2] = acc + v
            else:
                runs.append([k, acc, acc + v])
            acc += v
        for k, ra, rb in runs:
            if k:
                xa, xb = x0 + ra * (x1 - x0) / total, x0 + rb * (x1 - x0) / total
                p.rect(xa, y, xb - xa, th, c if k == 'read' else mix(c, (255, 255, 255), 0.65))
        y -= th + 6
    return y


def pdf_pages(segs, faces):
    pages = []
    p = Page()
    p.rect(0, 0, 792, 612, PAPER)
    p.text(48, 540, 'F2', 40, TITLE)
    p.text(48, 512, 'F1', 14, 'one file, seven formats. this pdf is one of them, and these are all of them:')
    y = pdf_strip(p, segs, faces, 450)
    p.text(110, y + 10, 'F1', 9, 'byte 0', SOFT)
    p.text(700, y + 10, 'F1', 9, 'last byte', SOFT)
    p.text(48, 60, 'F3', 10, 'same bytes, other names: .png .html .zip .tar .sh .iso', INK)
    p.text(48, 44, 'F3', 10, 'every strip is the whole file. colour = that format reads those bytes.', SOFT)
    pages.append(p)
    for f in [f for f in FACES if f in faces]:
        name, how, rule = FACE_TEXT[f]
        p = Page()
        p.rect(0, 0, 792, 612, PAPER)
        p.rect(0, 572, 792, 40, hexrgb(COLORS[f]))
        p.text(48, 490, 'F2', 72, name, hexrgb(COLORS[f]))
        p.text(48, 462, 'F1', 15, how)
        y = 420
        for line in textwrap.wrap(rule, 100):
            p.text(48, y, 'F1', 12, line)
            y -= 17
        pdf_strip(p, segs, faces, 196, hl=f)
        pages.append(p)
    return pages


def pdf_body(L, H, segs, faces):
    """objects + classic xref table + trailer. offsets in the table count from the
    %PDF- header, cuz that's what Preview (and qpdf) do when the header isn't at 0"""
    pages = pdf_pages(segs, faces)
    n_fixed = 5
    objs = {1: b'<</Type/Catalog/Pages 2 0 R>>',
            3: b'<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>',
            4: b'<</Type/Font/Subtype/Type1/BaseFont/Helvetica-Bold>>',
            5: b'<</Type/Font/Subtype/Type1/BaseFont/Courier>>'}
    kids = []
    for i, p in enumerate(pages):
        po, co = n_fixed + 1 + 2 * i, n_fixed + 2 + 2 * i
        kids.append(b'%d 0 R' % po)
        objs[po] = (b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 792 612]/Resources<</Font<</F1 3 0 R/F2 4 0 R'
                    b'/F3 5 0 R>>>>/Contents %d 0 R>>' % co)
        c = p.bytes()
        objs[co] = b'<</Length %d>>stream\n' % len(c) + c + b'\nendstream'
    objs[2] = b'<</Type/Pages/Kids[%s]/Count %d>>' % (b' '.join(kids), len(pages))
    info = n_fixed + 2 * len(pages) + 1
    objs[info] = b'<</Title(%s)/Creator(polyglot.py)>>' % TITLE.encode()
    offsets = {}
    for num in sorted(objs):
        s = L.put(b'%d 0 obj\n' % num + objs[num] + b'\nendobj\n', 'pdf', f'object {num}')
        offsets[num] = s - H
    x = L.cur
    xref = b'xref\n0 %d\n0000000000 65535 f \n' % (info + 1)
    xref += b''.join(b'%010d 00000 n \n' % offsets[i] for i in range(1, info + 1))
    xref += b'trailer\n<</Size %d/Root 1 0 R/Info %d 0 R>>\n' % (info + 1, info)
    L.put(xref, 'pdf', 'xref table + trailer, offsets relative to %PDF-')
    return b'startxref\n%d\n%%%%EOF\n' % (x - H)


# ---------------------------------------------------------------- iso face

def b16(n): return struct.pack('<H', n) + struct.pack('>H', n)
def b32(n): return struct.pack('<I', n) + struct.pack('>I', n)


ISO_DATE7 = bytes([2026 - 1900, 11, 27, 0, 0, 0, 0])
ISO_DATE17 = b'2026112700000000\0'


def dir_record(lba, size, flags, name):
    n = len(name)
    ln = 33 + n + (1 - n % 2)
    r = bytes([ln, 0]) + b32(lba) + b32(size) + ISO_DATE7 + bytes([flags, 0, 0]) + b16(1) + bytes([n]) + name
    return r.ljust(ln, b'\0')


def iso_name(path, joliet):
    base = os.path.basename(path)
    if joliet:
        return (base + ';1').encode('utf-16-be')
    stem, ext = os.path.splitext(base)
    clean = lambda s: ''.join(c if c.isalnum() else '_' for c in s.upper())
    return (clean(stem)[:8] + '.' + clean(ext[1:])[:3] + ';1').encode()


def iso_structures(files, total_sectors):
    s = ISO_BASE // 2048
    pvd_s, svd_s, term_s = s, s + 1, s + 2
    lpt, mpt, jlpt, jmpt = s + 3, s + 4, s + 5, s + 6
    root, jroot = s + 7, s + 8

    def path_table(lba, big):
        return bytes([1, 0]) + struct.pack('>I' if big else '<I', lba) + struct.pack('>H' if big else '<H', 1) + b'\0\0'

    def directory(lba, joliet):
        recs = dir_record(lba, 2048, 2, b'\0') + dir_record(lba, 2048, 2, b'\1')
        for f in sorted(files, key=lambda f: iso_name(f['path'], joliet)):
            recs += dir_record(f['data'] // 2048, f['size'], 0, iso_name(f['path'], joliet))
        assert len(recs) <= 2048
        return recs.ljust(2048, b'\0')

    def vd(kind, joliet):
        v = bytearray(2048)
        v[0] = kind; v[1:6] = b'CD001'; v[6] = 1
        txt = (lambda t, n: t.encode('utf-16-be').ljust(n, b'\0')[:n]) if joliet else \
              (lambda t, n: t.upper().encode().ljust(n, b' ')[:n])
        v[8:40] = b' ' * 32 if not joliet else ' '.join([''] * 17).encode('utf-16-be')[:32]
        v[40:72] = txt('RENAME_IT' if not joliet else 'rename-it', 32)
        v[80:88] = b32(total_sectors)
        if joliet:
            v[88:91] = b'%/E'
        v[120:124] = b16(1); v[124:128] = b16(1); v[128:132] = b16(2048)
        v[132:140] = b32(10)
        v[140:144] = struct.pack('<I', jlpt if joliet else lpt)
        v[148:152] = struct.pack('>I', jmpt if joliet else mpt)
        r = jroot if joliet else root
        v[156:190] = dir_record(r, 2048, 2, b'\0')
        for a, b in ((190, 318), (318, 446), (446, 574), (574, 702), (702, 739), (739, 776), (776, 813)):
            v[a:b] = b' ' * (b - a)
        v[318:318 + 9] = b'XEVRION  '
        v[574:574 + 11] = b'POLYGLOT.PY'
        v[813:830] = ISO_DATE17; v[830:847] = ISO_DATE17
        v[847:864] = b'0' * 16 + b'\0'; v[864:881] = b'0' * 16 + b'\0'
        v[881] = 1
        return bytes(v)

    term = bytearray(2048); term[0] = 255; term[1:6] = b'CD001'; term[6] = 1
    sectors = [vd(1, False), vd(2, True), bytes(term),
               path_table(root, False).ljust(2048, b'\0'), path_table(root, True).ljust(2048, b'\0'),
               path_table(jroot, False).ljust(2048, b'\0'), path_table(jroot, True).ljust(2048, b'\0'),
               directory(root, False), directory(jroot, True)]
    roles = ['primary volume descriptor', 'joliet volume descriptor (long names)', 'volume descriptor set terminator',
             'path table, little endian', 'path table, big endian', 'joliet path table, little endian',
             'joliet path table, big endian', 'root directory', 'joliet root directory']
    sizes = [2048, 2048, 2048, 10, 10, 10, 10, 2048, 2048]
    return b''.join(sectors), list(zip(roles, sizes))


# ---------------------------------------------------------------- shell face

def shell_map(segs, faces, cols=56, color=False):
    wt = weights(segs)
    total = sum(wt) or 1
    edges, acc = [], 0
    for v in wt:
        edges.append(round(acc * cols / total)); acc += v
    edges.append(cols)
    lines = []
    for f in [f for f in FACES if f in faces]:
        cells = [' '] * cols
        for i, (a, b, on) in enumerate(segs):
            k = on.get(f)
            for c in range(edges[i], max(edges[i + 1], edges[i] + 1) if k else edges[i + 1]):
                if c < cols and k:
                    cells[c] = '#' if k == 'read' else ('.' if cells[c] != '#' else '#')
        row = ''.join(cells)
        if color:
            r, g, b = hexrgb(COLORS[f])
            row = f'\033[38;2;{r};{g};{b}m' + row.replace('#', '█').replace('.', '░') + '\033[0m'
        lines.append(f'  {f:>4}  {row}')
    return lines


def shell_output(segs, faces, color=False):
    others = ' '.join('.' + f for f in FACES if f in faces and f != 'sh')
    out = [TITLE, '',
           'you just ran a picture as a shell script. bash tripped over the first two',
           'lines (that is the png signature, nothing inside the file can stop that, so',
           'the script wiped those two errors off your terminal) and everything after',
           'that was planned. this is the whole file, byte 0 on the left:', '']
    out += shell_map(segs, faces, color=color)
    out += ['', '  # = this format reads these bytes   . = reads them and throws them away', '',
            f'same bytes, other names: {others}',
            'try it: cp this-file x.zip && unzip x.zip', '']
    return '\n'.join(out) + '\n'


def shell_script(segs, faces):
    plain = shell_output(segs, faces).encode()
    color = shell_output(segs, faces, color=True).encode()
    return (b"[ -t 2 ] && printf '\\033[2A\\033[J' >&2\n"
            b"if [ -t 1 ]; then cat <<'MAP'\n" + color + b"MAP\nelse cat <<'MAP'\n" + plain + b"MAP\nfi\nexit 0\n")


# ---------------------------------------------------------------- html face

HTML_HEAD = b'''<html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>rename it and it changes</title>
<link rel=preconnect href="https://fonts.googleapis.com"><link rel=preconnect href="https://fonts.gstatic.com" crossorigin>
<link rel=stylesheet href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,400..800&family=Spline+Sans+Mono:wght@400;500&display=swap">
<style>html,body{margin:0;background:#f4f2ec}body{font-size:0;color:transparent}plaintext{display:none!important}#app{font-size:16px;color:#1b1d1a}</style>
</head><body><div id=app></div>
<script>addEventListener("DOMContentLoaded",function(){var t=document.querySelector("plaintext").textContent;(0,eval)(t.slice(t.indexOf("/*@"+"js{*/"),t.indexOf("/*}js"+"@*/")))})</script>
<plaintext>'''


def page_js():
    return JS_OPEN + PAGE_JS.encode() + JS_CLOSE


# ---------------------------------------------------------------- the build

def load_files():
    files = []
    for name in PAYLOAD:
        p = os.path.join(HERE, name)
        if os.path.exists(p):
            data = open(p, 'rb').read()
            files.append({'path': name, 'zipname': f'{FOLDER}/{name}', 'body': data,
                          'size': len(data), 'crc': zlib.crc32(data) & 0xffffffff})
    return files


def build(files, faces, size, img, segs):
    has = lambda f: f in faces
    L = Layout()
    w, h = size
    png_start(L, w, h)                                    # cursor at 41

    if has('sh'):
        L.put(SH_OPEN)
    if has('tar'):
        tar_fields(L, 0, 0, b'x')                           # name field keeps the png bytes
        if has('pdf'):
            H = 157                                         # inside the linkname field
            L.at(H, PDF_HEADER)
        L.pad_to(512)
        rs = tar_comment_open(L)
    elif has('pdf'):
        H = L.put(PDF_HEADER)
    if has('pdf'):
        L.mark('pdf', H, H + len(PDF_HEADER), '%PDF- header, inside the first 1024 bytes')

    if has('html'):
        hs = L.put(HTML_HEAD, 'html', 'the page markup, it ends with <plaintext>')
        L.mark('html', 0, hs, 'text before the page, hidden by css', 'raw')
    if has('sh'):
        eot = L.put(b'\nEOT\n')
        L.mark('sh', 0, 6, 'line 1, the png signature, command not found')
        L.mark('sh', 6, 8, 'line 2, command not found')
        L.mark('sh', 8, 41 + len(SH_OPEN), 'line 3, the IHDR, errors silenced, opens a heredoc')
        L.mark('sh', 41 + len(SH_OPEN), L.cur, 'heredoc body, read and ignored', 'raw')
        L.put(shell_script(segs, faces), 'sh', 'the script, it ends with exit 0')

    # the system area of the iso (first 32 KB) gets filled with whatever fits
    later = []
    floating = []
    if has('html'):
        floating.append(('scRp', page_js()))
    floating.append(('img', None))
    first = True
    for kind, blob in floating:
        size_needed = (12 + len(blob)) if blob else IMG_SLOT
        if has('iso') and L.cur + size_needed + 12 > ISO_BASE:
            later.append((kind, blob)); continue
        place_floating(L, kind, blob, img, first and has('sh'))
        first = False

    if has('iso'):
        L.pad_to(ISO_BASE - 12)
        L.boundary('isOv', first and has('sh'))
        first = False
        iso_at = L.cur
        assert iso_at == ISO_BASE, 'the iso volume has to start at byte 32768'
        L.put(bytes(ISO_SECTORS * 2048))
    for kind, blob in later:
        place_floating(L, kind, blob, img, first and has('sh'))
        first = False

    align = 2048 if has('iso') else 512
    for i, f in enumerate(files):
        if has('tar'):
            prec = paxrec(b'path', f['zipname'].encode())
            if i > 0:
                hp = L.cur
                tar_fields(L, hp, 0, b'x', 'PaxHeader')
                L.pad_to(hp + 512)
                rs = tar_comment_open(L)
            L.boundary('fiLe', first and has('sh'))
            first = False
            data = tar_comment_close(L, rs, prec, align)
            hdr_pos = 0 if i == 0 else hp
            tar_fix_size(L, hdr_pos, data - 512 - (hdr_pos + 512))
            L.mark('tar', hdr_pos, hdr_pos + 512,
                   'pax extended header block (typeflag x), name field = png signature + IHDR' if i == 0
                   else 'pax extended header block (typeflag x)')
            tar_fields(L, data - 512, f['size'], b'0', f['zipname'])
            L.mark('tar', data - 512, data, f'ustar header, {f["zipname"]}')
            if has('zip'):
                lfh = zip_local_header(f, 167 - 30 - len(f['zipname'].encode()))
                f['lfh'] = data - len(lfh)          # it sits in the tar header's prefix field
                L.at(f['lfh'], lfh)
            L.pad_to(data)
        else:
            L.boundary('fiLe', first and has('sh'))
            first = False
            if has('zip'):
                n = 30 + len(f['zipname'].encode())
                data = roundup(L.cur + n + 4, align) if has('iso') else L.cur + n
                lfh = zip_local_header(f, data - L.cur - n)
                f['lfh'] = L.put(lfh)
            else:
                data = roundup(L.cur, align) if has('iso') else L.cur
                L.pad_to(data)
        if has('zip'):
            L.mark('zip', f['lfh'], data, f'local file header, {f["zipname"]}')
        f['data'] = L.put(f['body'])
        for face, ok in (('tar', has('tar')), ('zip', has('zip')), ('iso', has('iso'))):
            if ok:
                L.mark(face, data, L.cur, f'file data, {f["path"]} (stored once, shared)')
        if has('tar'):
            L.pad_to(roundup(L.cur, 512))
    if has('tar'):
        L.put(bytes(1024), 'tar', 'end of archive, two zero blocks')

    if has('iso'):
        end_sector = roundup(L.cur, 2048) // 2048
        blob, roles = iso_structures(files, end_sector)
        L.at(iso_at, blob)
        for k, (role, sz) in enumerate(roles):
            L.mark('iso', iso_at + k * 2048, iso_at + k * 2048 + sz, role)

    trailer = b''
    if has('pdf'):
        L.boundary('pdFb', first and has('sh'))
        first = False
        trailer = pdf_body(L, H, segs, faces)
        if not has('zip'):
            if has('iso'):
                L.pad_to(L.cur - (L.cur + len(trailer) + 16) % 2048 + 2048)
            L.put(trailer, 'pdf', 'startxref + %%EOF')
    if has('zip'):
        L.boundary('ziPd', first and has('sh'))
        first = False
        zip_central(L, files, trailer, has('iso'))
        if trailer:
            L.put(trailer, 'pdf', 'startxref + %%EOF, inside the zip comment')
    elif has('iso') and not has('pdf'):
        L.pad_to(L.cur - (L.cur + 16) % 2048 + 2048)
    L.boundary('IEND', first and has('sh'))
    L.put(bytes(4))
    if has('html'):   # after <plaintext> the browser reads every byte as text, except the script it runs
        js = [(s, e) for f, s, e, k, r in L.marks if f == 'html' and r.startswith('the page script')]
        a = hs + len(HTML_HEAD)
        for s, e in js + [(L.cur, L.cur)]:
            L.mark('html', a, s, 'raw text inside <plaintext>, hidden', 'raw')
            a = e
    assert not has('iso') or len(L.buf) % 2048 == 0
    return finalize(L), L.marks


def tar_fix_size(L, pos, size):
    L.at(pos + 124, b'%011o\0' % size)


def place_floating(L, kind, blob, img, safe):
    if kind == 'scRp':
        L.boundary('scRp', safe)
        L.put(blob, 'html', 'the page script, read back out of the <plaintext> text')
    else:
        # the picture is a map of the file, so its size can't be allowed to move the file
        # around (it did, and the layout flip-flopped forever). a fixed slot, filled with paDd.
        start = L.cur
        L.boundary('PLTE', safe)
        L.put(img[0])
        L.boundary('IDAT')
        L.put(img[1])
        L.boundary('paDd')
        assert L.cur <= start + IMG_SLOT, 'picture outgrew its slot'
        L.pad_to(start + IMG_SLOT)


def segments(marks, total):
    cuts = sorted({0, total} | {m[1] for m in marks} | {m[2] for m in marks})
    segs = []
    for a, b in zip(cuts, cuts[1:]):
        on = {}
        for f, s, e, k, r in marks:
            if s <= a and e >= b and on.get(f) != 'read':
                on[f] = k
        segs.append((a, b, on))
    return segs


def make(faces):
    files = load_files()
    w, h, tries = find_shell_safe_size(1200, 630) if 'sh' in faces else (1200, 630, 0)
    segs = [(0, 1, {})]
    prev = None
    for rounds in range(1, 12):
        img = render_image(w, h, segs, faces)
        data, marks = build(files, faces, (w, h), img, segs)
        segs = segments(marks, len(data))
        if data == prev:
            break
        prev = data
    else:
        raise SystemExit('layout did not settle')
    return data, marks, {'width': w, 'height': h, 'ihdr_tries': tries, 'rounds': rounds}, segs


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('-o', '--out', default=os.path.join(HERE, 'index.html'))
    ap.add_argument('--faces', default=','.join(FACES))
    ap.add_argument('--map', action='store_true', help='print the recorded byte map as json')
    ap.add_argument('--expect-sh', action='store_true', help='print what the shell face prints')
    a = ap.parse_args()
    faces = [f for f in a.faces.split(',') if f]
    bad = set(faces) - set(FACES)
    if bad or 'png' not in faces:
        raise SystemExit(f'faces must include png, unknown: {bad}')
    data, marks, info, segs = make(faces)
    if a.map:
        print(json.dumps(sorted([f, s, e, k] for f, s, e, k, r in marks)))
        return
    if a.expect_sh:
        sys.stdout.write(shell_output(segs, faces))
        return
    open(a.out, 'wb').write(data)
    print(f'{a.out}: {len(data)} bytes, faces {",".join(faces)}, image {info["width"]}x{info["height"]}'
          f' ({info["ihdr_tries"]} ihdr tries), settled in {info["rounds"]} rounds')


PAGE_JS = r'''
(() => {
const app = document.getElementById('app');
for (const n of [...document.body.childNodes]) if (n.nodeType === 3) n.remove();
const FACES = [['png','PNG','#e3ae1f'],['html','HTML','#cf4f93'],['zip','ZIP','#3d8a5c'],['pdf','PDF','#c8432f'],
               ['tar','TAR','#8b5e3c'],['sh','SH','#2f6db5'],['iso','ISO','#6c4fa6']];
const COLOR = Object.fromEntries(FACES.map(f => [f[0], f[2]]));

// lithology patterns, one per format, the same ones the png face draws
const PAT = {
  png: c => `<circle cx='1.5' cy='1.5' r='.95' fill='${c}'/><circle cx='4.5' cy='4.5' r='.95' fill='${c}'/>`,
  html: c => `<path d='M0 1 L5 5 L10 1' stroke='${c}' fill='none' stroke-width='1.1'/>`,
  zip: c => `<path d='M0 2.5 H5 M5 5.5 H10' stroke='${c}' stroke-width='1.1'/>`,
  pdf: c => `<path d='M0 .5 H12 M0 8.5 H12 M.5 0 V8 M6.5 8 V16' stroke='${c}' stroke-width='1'/>`,
  tar: c => `<path d='M-1 8 L8 -1 M6 8 L8 6' stroke='${c}' stroke-width='1'/>`,
  sh: c => `<path d='M0 0 L9 9 M9 0 L0 9' stroke='${c}' stroke-width='.9'/>`,
  iso: c => `<path d='M2 1.5 L5 5 L8 1.5' stroke='${c}' fill='none' stroke-width='1.1'/>`,
};
const TILE = {png:[6,6], html:[10,6], zip:[10,8], pdf:[12,16], tar:[7,7], sh:[9,9], iso:[10,10]};
const mixc = (a, b, t) => '#' + [1,3,5].map(i => Math.round(parseInt(a.substr(i,2),16)*(1-t) + parseInt(b.substr(i,2),16)*t).toString(16).padStart(2,'0')).join('');
function bg(face, kind) {
  const base = COLOR[face], [w, h] = TILE[face];
  const fill = kind === 'read' ? base : mixc(base, '#f4f2ec', .74);
  const ink = kind === 'read' ? mixc(base, '#1b1d1a', .45) : mixc(base, '#f4f2ec', .45);
  const svg = `<svg xmlns='http://www.w3.org/2000/svg' width='${w}' height='${h}'><rect width='${w}' height='${h}' fill='${fill}'/>${PAT[face](ink)}</svg>`;
  return `url('data:image/svg+xml,${encodeURIComponent(svg).replace(/'/g, '%27')}')`;
}

const css = `
:root{--paper:#f4f2ec;--ink:#1b1d1a;--rule:#d9d5c9;--soft:#77746b;--depth:76px;--side:340px}
*{box-sizing:border-box}
html{scrollbar-width:thin;scrollbar-color:#b9b4a6 transparent}
::-webkit-scrollbar{width:8px;height:8px}::-webkit-scrollbar-thumb{background:#b9b4a6;border-radius:4px}
#app{font-family:Archivo,system-ui,sans-serif;max-width:1360px;margin:0 auto;padding:44px 32px 72px;-webkit-font-smoothing:antialiased}
.mono{font-family:"Spline Sans Mono",ui-monospace,monospace}
.top{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,520px);gap:40px;align-items:end;margin-bottom:40px}
h1{font-size:clamp(46px,8.4vw,128px);font-weight:800;font-stretch:62%;letter-spacing:-.025em;line-height:.84;margin:0;text-transform:uppercase}
h1 span{display:block}
.sub{font-size:17px;font-stretch:85%;margin:20px 0 0;color:var(--soft);max-width:34ch;line-height:1.35}
.sub b{color:var(--ink);font-weight:600}
.core{margin:0}
.core img{display:block;width:100%;height:auto;aspect-ratio:1200/630;background:#fff;border:1px solid var(--ink);box-shadow:0 22px 44px -26px rgba(27,29,26,.5)}
.core figcaption{font-size:12.5px;font-stretch:85%;color:var(--soft);margin-top:9px}
.faces{display:grid;grid-template-columns:var(--depth) repeat(7,minmax(0,1fr)) var(--side);border-top:2px solid var(--ink)}
.face{padding:14px 10px 16px;border-left:1px solid var(--rule);display:flex;flex-direction:column;gap:8px;min-width:0;transition:background-color .2s}
.face:hover{background:#fff}
.face .sw{height:10px;border:1px solid var(--ink)}
.face b{font-size:30px;font-weight:800;font-stretch:62%;line-height:1}
.face .info{font-size:12.5px;font-stretch:85%;line-height:1.3;color:var(--soft);min-height:2.6em}
.face .info i{font-style:normal;color:var(--ink);display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dl{appearance:none;border:1.5px solid var(--ink);background:var(--paper);color:var(--ink);font:600 13px/1 Archivo,sans-serif;font-stretch:85%;padding:9px 6px;text-align:center;text-decoration:none;cursor:pointer;transition:transform .12s,background-color .12s,color .12s;user-select:none}
.dl:hover{background:var(--ink);color:var(--paper)}
.dl:active{transform:translateY(1px) scale(.98)}
.sha{font-size:9.5px;line-height:1.35;color:var(--soft);word-break:break-all}
.note{padding:14px 0 16px 20px;font-size:13px;font-stretch:85%;color:var(--soft);line-height:1.4;border-left:1px solid var(--rule)}
.note b{display:block;color:var(--ink);font-size:15px;font-weight:600;margin-bottom:4px}
.well{display:grid;grid-template-columns:minmax(0,1fr) var(--side);align-items:start;border-top:2px solid var(--ink)}
.trk{position:sticky;top:0;z-index:2;display:grid;grid-template-columns:var(--depth) repeat(7,minmax(0,1fr));background:var(--paper);border-bottom:1px solid var(--ink)}
.trk div{font:700 11px/1 Archivo,sans-serif;font-stretch:75%;letter-spacing:.06em;padding:8px 10px;border-left:1px solid var(--rule)}
.trk div:first-child{border-left:0;color:var(--soft);font-weight:500}
.row{display:grid;grid-template-columns:var(--depth) repeat(7,minmax(0,1fr));border-bottom:1px solid rgba(27,29,26,.12);cursor:crosshair;position:relative}
.row .d{font-size:10.5px;color:var(--soft);padding:3px 8px 0 0;text-align:right;line-height:1;overflow:hidden}
.row .c{border-left:1px solid var(--rule);transition:opacity .2s}
.row.sel{outline:2px solid var(--ink);outline-offset:-1px;z-index:1}
.row.sel .d{color:var(--ink);font-weight:500}
.log.focus .c:not(.t-focus){opacity:.15}
.detail{position:sticky;top:0;padding:18px 0 18px 20px;border-left:1px solid var(--rule);max-height:100vh;overflow:auto}
.detail .rng{font-size:28px;font-weight:800;font-stretch:62%;line-height:1}
.detail .len{font-size:12px;color:var(--soft);margin:7px 0 14px}
.detail ul{list-style:none;margin:0 0 14px;padding:0}
.detail li{display:grid;grid-template-columns:20px 44px minmax(0,1fr);gap:4px;font-size:13.5px;font-stretch:90%;line-height:1.35;padding:7px 0;border-top:1px solid var(--rule)}
.detail li .s{width:14px;height:14px;border:1px solid var(--ink);margin-top:2px}
.detail li b{font-weight:700;font-stretch:70%;font-size:14px}
.detail li.raw{color:var(--soft)}
.detail .none{font-size:12.5px;color:var(--soft);margin:0 0 14px;line-height:1.4}
.hex{font-size:10.5px;line-height:1.55;margin:0;white-space:pre;color:#3b3d39;background:#fff;border:1px solid var(--rule);padding:10px;overflow:hidden}
.hex em{font-style:normal;color:#a19d92}
.foot{display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px 20px;margin-top:28px;font-size:13px;font-stretch:85%;color:var(--soft)}
.foot a{color:var(--ink)}
.make{margin-top:56px;border-top:2px solid var(--ink);padding-top:20px}
.make h2{font-size:clamp(34px,5vw,56px);font-weight:800;font-stretch:62%;text-transform:uppercase;margin:0 0 16px;line-height:.9}
.make .in{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.make .dl{display:inline-block;padding:11px 14px}
.make .dl[disabled]{opacity:.35;cursor:default}.make .dl[disabled]:hover{background:var(--paper);color:var(--ink)}
.make .dl.go{background:var(--ink);color:var(--paper)}
.make input[type=file]{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}
.make .st{font-size:14px;font-stretch:85%;color:var(--soft);line-height:1.4;flex:1 1 260px}
.make .out{margin-top:16px;display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;font-size:13.5px;font-stretch:85%}
.make .out code{font-size:10.5px;color:var(--soft);word-break:break-all}
.drop{border:2px dashed var(--ink);padding:40px;text-align:center;font-size:18px;font-stretch:85%;line-height:1.4;margin:20px 0}
@media (max-width:1100px){
  :root{--depth:58px}
  .top{grid-template-columns:1fr;gap:26px}
  .faces{grid-template-columns:repeat(auto-fill,minmax(150px,1fr))}
  .faces .lead{display:none}
  .face,.note{border-bottom:1px solid var(--rule)}
  .well{grid-template-columns:minmax(0,1fr)}
  .detail{position:sticky;bottom:0;top:auto;background:var(--paper);border-left:0;border-top:2px solid var(--ink);padding:12px 0;max-height:40vh;z-index:3}
  .detail .hex{display:none}
}
@media (max-width:520px){
  #app{padding:28px 16px 60px}
  .faces{grid-template-columns:1fr 1fr}
  .note{grid-column:1/-1;padding-left:10px}
  .trk div{padding:8px 2px;font-size:9px;letter-spacing:0;text-align:center}
  .row .d{font-size:8.5px;padding-right:4px}
}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
`;
const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

app.innerHTML = `<header class=top><div><h1><span>rename it</span><span>and it</span><span>changes</span></h1>
<p class=sub>one file, seven formats, the exact same bytes. <b id=size></b></p></div>
<figure class=core><img id=self alt="this file, decoded as a png"><figcaption>this file, opened as a png.</figcaption></figure></header>
<div id=body><p class=sub>reading my own bytes...</p></div>`;

const str = (b, a, e) => { let s = ''; for (let i = a; i < e; i++) s += String.fromCharCode(b[i]); return s; };
const be32 = (b, o) => b[o] * 16777216 + (b[o+1] << 16) + (b[o+2] << 8) + b[o+3];
const le32 = (b, o) => b[o] + (b[o+1] << 8) + (b[o+2] << 16) + b[o+3] * 16777216;
const le16 = (b, o) => b[o] | b[o+1] << 8;

// read the file the way each format's reader would, and note every range it touches
function dissect(b) {
  const T = new TextDecoder('latin1').decode(b), M = [], info = {};
  const mk = (f, a, e, k, r) => { if (e > a) M.push({f, a, e, k, r}); };

  mk('png', 0, 8, 'read', 'png signature, 89 50 4E 47 0D 0A 1A 0A');
  let p = 8; info.chunks = [];
  while (p + 8 <= b.length) {
    const n = be32(b, p), t = str(b, p + 4, p + 8);
    info.chunks.push(t);
    mk('png', p, p + 8, 'read', `chunk header: type ${t}, ${n} bytes` + (t.charCodeAt(0) > 96 ? '. lowercase first letter, so the decoder skips the data' : ''));
    if (t.charCodeAt(0) < 97) mk('png', p + 8, p + 8 + n, 'read', t === 'IHDR' ? `IHDR: ${be32(b, p+8)} x ${be32(b, p+12)}, 8 bit palette` : `${t} data`);
    if (t === 'IHDR') info.size = [be32(b, p + 8), be32(b, p + 12)];
    mk('png', p + 8 + n, p + 12 + n, 'read', `${t} crc32`);
    p += 12 + n;
    if (t === 'IEND') break;
  }

  if (T.indexOf("<<'EOT'\n") > 0) {
    const l3 = T.indexOf('\n', 8) + 1, eot = T.indexOf('\nEOT\n', l3) + 5, ex = T.indexOf('\nexit 0\n', eot) + 8;
    mk('sh', 0, 6, 'read', 'line 1 is "\\x89PNG\\r", command not found');
    mk('sh', 6, 8, 'read', 'line 2 is "\\x1a", command not found');
    mk('sh', 8, l3, 'read', "line 3 is the IHDR, then 2>/dev/null;:<<'EOT' hides its error and opens a heredoc");
    mk('sh', l3, eot, 'raw', 'heredoc body, bash feeds it to : and throws it away');
    mk('sh', eot, ex, 'read', 'the actual script. it ends with exit 0, so bash never reaches the binary');
    info.shLines = T.slice(eot, ex).split('\n').length - 1;
  }

  const hs = T.indexOf('<html');
  if (hs >= 0) {
    const pe = T.indexOf('>', T.indexOf('<plaintext', hs)) + 1;
    const O = '/*@' + 'js{*/', C = '/*}js' + '@*/';
    const js = T.indexOf(O), je = T.indexOf(C) + C.length;
    mk('html', 0, hs, 'raw', 'text before <html>. the browser shows it as text, css hides it');
    mk('html', hs, pe, 'read', 'the page markup, it ends with <plaintext>');
    mk('html', pe, js, 'raw', 'raw text inside <plaintext>, hidden');
    mk('html', js, je, 'read', "this page's script, read back out of the <plaintext> text and run");
    mk('html', je, b.length, 'raw', 'raw text inside <plaintext>, hidden');
  }

  if (str(b, 257, 262) === 'ustar') {
    let q = 0, path = null; info.tar = [];
    for (;;) {
      if (q + 512 > b.length) break;
      let zero = true; for (let i = 0; i < 512; i++) if (b[q + i]) { zero = false; break; }
      if (zero) { mk('tar', q, q + 1024, 'read', 'end of archive, two zero blocks'); break; }
      const size = parseInt(str(b, q + 124, q + 136).replace(/\0.*$/s, '').trim() || '0', 8);
      const ty = String.fromCharCode(b[q + 156]);
      if (ty === 'x') {
        mk('tar', q, q + 512, 'read', q === 0 ? 'pax header block, typeflag x. its name field is the png signature and IHDR, and nobody uses the name of a pax header' : 'pax header block, typeflag x');
        let r = q + 512; const end = r + size;
        while (r < end) {
          const sp = T.indexOf(' ', r), n = parseInt(T.slice(r, sp), 10), eq = T.indexOf('=', sp), key = T.slice(sp + 1, eq);
          if (key === 'comment') { mk('tar', r, eq + 1, 'read', 'pax record "comment=", its value is thrown away'); mk('tar', eq + 1, r + n, 'raw', `comment value, ${n - (eq + 1 - r)} bytes tar parses and discards`); }
          else { mk('tar', r, r + n, 'read', `pax record ${key}=${T.slice(eq + 1, r + n - 1)}`); if (key === 'path') path = T.slice(eq + 1, r + n - 1); }
          r += n;
        }
      } else {
        const name = path || str(b, q, q + 100).replace(/\0.*$/s, '');
        mk('tar', q, q + 512, 'read', `ustar header for ${name}. its prefix field holds a zip local header`);
        mk('tar', q + 512, q + 512 + size, 'read', `file data, ${name}`);
        info.tar.push([name, size]); path = null;
      }
      q += 512 + Math.ceil(size / 512) * 512;
    }
  }

  const e = T.lastIndexOf('PK\x05\x06');
  if (e >= 0) {
    const cnt = le16(b, e + 10), cdo = le32(b, e + 16), cl = le16(b, e + 20);
    mk('zip', e, e + 22, 'read', `end of central directory: ${cnt} files, central directory at ${cdo}, comment ${cl} bytes`);
    mk('zip', e + 22, e + 22 + cl, 'raw', 'zip comment. the pdf trailer and the png IEND live in here');
    let c = cdo; info.zip = [];
    for (let i = 0; i < cnt; i++) {
      const n = le16(b, c + 28), m = le16(b, c + 30), k = le16(b, c + 32), cs = le32(b, c + 20), off = le32(b, c + 42), name = str(b, c + 46, c + 46 + n);
      mk('zip', c, c + 46 + n + m + k, 'read', `central directory entry, ${name}, local header at ${off}`);
      const ln = le16(b, off + 26), lx = le16(b, off + 28);
      mk('zip', off, off + 30 + ln + lx, 'read', `local file header, ${name}, padded with an extra field so the data lands on a sector`);
      mk('zip', off + 30 + ln + lx, off + 30 + ln + lx + cs, 'read', `stored data, ${name}`);
      info.zip.push([name, cs]); c += 46 + n + m + k;
    }
  }

  const H = T.indexOf('%PDF-');
  if (H >= 0 && H < 1024) {
    mk('pdf', H, T.indexOf('\n', H) + 1, 'read', `%PDF- header at byte ${H}, readers look in the first 1024 bytes`);
    const sx = T.lastIndexOf('startxref'), xo = parseInt(T.slice(sx + 10), 10), X = H + xo;
    mk('pdf', sx, T.indexOf('%%EOF', sx) + 6, 'read', `startxref ${xo}, counted from the %PDF- header, so the real offset is ${X}`);
    const l2 = T.indexOf('\n', X + 5), [s0, cnt] = T.slice(X + 5, l2).split(' ').map(Number);
    let q = l2 + 1; const objs = {};
    for (let i = 0; i < cnt; i++, q += 20) {
      if (T[q + 17] !== 'n') continue;
      const a = H + parseInt(T.slice(q, q + 10), 10), z = T.indexOf('endobj', a) + 7;
      objs[s0 + i] = T.slice(a, z);
      const head = T.slice(a, Math.min(z, a + 90)), kind = (head.match(/\/Type\s*\/(\w+)/) || [])[1];
      mk('pdf', a, z, 'read', `object ${s0 + i}` + (kind ? `, a ${kind}` : head.includes('stream') ? ", a page's drawing commands" : ''));
    }
    const tr = T.indexOf('trailer', q);
    mk('pdf', X, T.indexOf('>>', tr) + 3, 'read', 'xref table and trailer. every offset is relative to %PDF-');
    const root = (T.slice(tr, tr + 80).match(/\/Root (\d+)/) || [])[1];
    const pages = root && (objs[root].match(/\/Pages (\d+)/) || [])[1];
    info.pages = pages ? +(objs[pages].match(/\/Count (\d+)/) || [])[1] : 0;
  }

  if (b.length > 34816 && str(b, 32769, 32774) === 'CD001') {
    const seen = new Set(); info.iso = [];
    const once = (a, z, r) => { if (!seen.has(a)) { seen.add(a); mk('iso', a, z, 'read', r); } };
    for (let s = 16; ; s++) {
      const o = s * 2048, ty = b[o], jol = ty === 2;
      once(o, o + 2048, ty === 1 ? 'primary volume descriptor, sector 16, byte 32768' : jol ? 'joliet volume descriptor, the one with real file names' : ty === 255 ? 'volume descriptor set terminator' : 'volume descriptor');
      if (ty === 255) break;
      if (ty === 1) info.vol = str(b, o + 40, o + 72).trim();
      const ps = le32(b, o + 132), j = jol ? 'joliet ' : '';
      once(le32(b, o + 140) * 2048, le32(b, o + 140) * 2048 + ps, j + 'path table, little endian');
      once(be32(b, o + 148) * 2048, be32(b, o + 148) * 2048 + ps, j + 'path table, big endian');
      const rl = le32(b, o + 158), rs = le32(b, o + 166);
      once(rl * 2048, rl * 2048 + rs, j + 'root directory');
      for (let q = rl * 2048; q < rl * 2048 + rs && b[q];) {
        const L = b[q], lba = le32(b, q + 2), sz = le32(b, q + 10), nl = b[q + 32];
        if (!(b[q + 25] & 2)) {
          once(lba * 2048, lba * 2048 + sz, `file extent at sector ${lba}, the same bytes the tar and the zip point at`);
          if (jol) info.iso.push([new TextDecoder('utf-16be').decode(b.slice(q + 33, q + 33 + nl)).replace(/;1$/, ''), sz]);
        }
        q += L;
      }
    }
  }
  return {M, info};
}

function segments(M, total) {
  const cuts = [...new Set([0, total, ...M.flatMap(m => [m.a, m.e])])].sort((x, y) => x - y);
  const segs = [];
  for (let i = 0; i + 1 < cuts.length; i++) {
    const a = cuts[i], e = cuts[i + 1], on = {};
    for (const m of M) if (m.a <= a && m.e >= e && (!on[m.f] || on[m.f].k !== 'read')) on[m.f] = m;
    segs.push({a, e, on});
  }
  return segs;
}

const fmt = n => n.toLocaleString('en-US');
const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;');
const hexdump = (b, a, e) => {
  let out = '';
  const stop = Math.min(e, a + 64);
  for (let o = a; o < stop; o += 16) {
    let h = '', s = '';
    for (let i = o; i < o + 16; i++) {
      if (i < stop) { h += b[i].toString(16).padStart(2, '0') + ' '; s += b[i] > 31 && b[i] < 127 ? String.fromCharCode(b[i]) : '.'; }
      else h += '   ';
    }
    out += `<em>${o.toString(16).padStart(6, '0')}</em> ${h}${esc(s)}\n`;
  }
  return out + (e - a > 64 ? `<em>... ${fmt(e - a - 64)} more bytes</em>` : '');
};


// ---- make your own: a port of polyglot.py's layout, for any picture and any files
const MK = (() => {
const A = s => Uint8Array.from(s, c => c.charCodeAt(0) & 255);
const U = s => new TextEncoder().encode(s);
const Z = n => new Uint8Array(n);
const cat = (...a) => { const o = Z(a.reduce((n, x) => n + x.length, 0)); let p = 0; for (const x of a) { o.set(x, p); p += x.length; } return o; };
function pack(fmt, ...v) {
  const le = fmt[0] === '<', f = fmt.slice(1), sz = {B: 1, H: 2, I: 4};
  const dv = new DataView(new ArrayBuffer([...f].reduce((n, c) => n + sz[c], 0)));
  let o = 0;
  [...f].forEach((c, i) => { if (c === 'B') dv.setUint8(o, v[i]); else if (c === 'H') dv.setUint16(o, v[i], le); else dv.setUint32(o, v[i], le); o += sz[c]; });
  return new Uint8Array(dv.buffer);
}
const b16 = n => cat(pack('<H', n), pack('>H', n)), b32 = n => cat(pack('<I', n), pack('>I', n));
const CRC = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
const crc32 = (b, a = 0, e = b.length) => { let c = 0xffffffff; for (let i = a; i < e; i++) c = CRC[(c ^ b[i]) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const BAD = new Set(A('\n\'"`()<>;&|#\\$!{}[]*?~'));
const bad = b => [...b].some(x => BAD.has(x));
const deflate = async b => new Uint8Array(await new Response(new Blob([b]).stream().pipeThrough(new CompressionStream('deflate'))).arrayBuffer());
const roundup = (n, k) => Math.ceil(n / k) * k;

class Lay {
  constructor() { this.b = Z(1 << 20); this.n = 0; this.cur = 0; this.chunks = []; this.fix = []; }
  grow(n) { if (n > this.b.length) { const nb = Z(Math.max(n, this.b.length * 2)); nb.set(this.b); this.b = nb; } if (n > this.n) this.n = n; }
  at(p, d) { this.grow(p + d.length); this.b.set(d, p); }
  put(d) { const s = this.cur; this.at(s, d); this.cur += d.length; return s; }
  padTo(p) { if (p < this.cur) throw Error('layout overflow'); this.grow(p); this.cur = p; }
  boundary(t, safe) {
    if (safe) while (bad(pack('>I', this.cur - (this.chunks[this.chunks.length - 1][1] + 8)))) this.put(Z(1));
    this.chunks.push([t, this.cur + 4]); this.put(Z(12));
  }
}
const ihdr = (w, h) => { const body = cat(A('IHDR'), pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)); return cat(pack('>I', 13), body, pack('>I', crc32(body))); };
function safeSize(w, h) {
  for (let dw = 0; dw < 64; dw++) for (let dh = 0; dh < 64; dh++) if (!bad(ihdr(w + dw, h + dh))) return [w + dw, h + dh];
  throw Error('no shell safe size');
}
function paxrec(k, v) { const body = cat(A(` ${k}=`), v, A('\n')); let n = body.length + 1; while (String(n).length + body.length !== n) n++; return cat(A(String(n)), body); }
function tarFields(L, pos, size, type, name, now) {
  if (name != null) { const f = Z(100); f.set(U(name).slice(0, 100)); L.at(pos, f); }
  L.at(pos + 100, A('0000644\0' + '0000000\0' + '0000000\0' + size.toString(8).padStart(11, '0') + '\0' + now.toString(8).padStart(11, '0') + '\0'));
  L.at(pos + 148, A('        ')); L.at(pos + 156, A(type)); L.at(pos + 257, A('ustar\x0000'));
  const owner = Z(32); owner.set(A('polyglot')); L.at(pos + 265, owner); L.at(pos + 297, owner);
  L.fix.push(() => { L.at(pos + 148, A('        ')); let s = 0; for (let i = pos; i < pos + 512; i++) s += L.b[i]; L.at(pos + 148, A(s.toString(8).padStart(6, '0') + '\0 ')); });
}
const date7 = d => Uint8Array.from([d.getUTCFullYear() - 1900, d.getUTCMonth() + 1, d.getUTCDate(), d.getUTCHours(), d.getUTCMinutes(), d.getUTCSeconds(), 0]);
function dirRec(lba, size, flags, name, d) {
  const n = name.length, ln = 33 + n + (1 - n % 2), r = Z(ln);
  r.set(cat(Uint8Array.from([ln, 0]), b32(lba), b32(size), date7(d), Uint8Array.from([flags, 0, 0]), b16(1), Uint8Array.from([n]), name));
  return r;
}
function isoNames(files) {
  const used = new Set();
  return files.map(f => {
    const dot = f.name.lastIndexOf('.'), clean = s => s.toUpperCase().replace(/[^A-Z0-9]/g, '_');
    let stem = clean(dot > 0 ? f.name.slice(0, dot) : f.name).slice(0, 8) || 'FILE', ext = clean(dot > 0 ? f.name.slice(dot + 1) : '').slice(0, 3);
    let nm = stem + '.' + ext, i = 1;
    while (used.has(nm)) nm = stem.slice(0, 6) + '~' + (i++) + '.' + ext;
    used.add(nm);
    // joliet names are utf-16 big endian
    const s = f.name.slice(0, 100) + ';1', ju = Z(s.length * 2);
    for (let k = 0; k < s.length; k++) { ju[2 * k] = s.charCodeAt(k) >> 8; ju[2 * k + 1] = s.charCodeAt(k) & 255; }
    return [A(nm + ';1'), ju];
  });
}
const cmp = (a, b) => { for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) return a[i] - b[i]; return a.length - b.length; };
function isoStructs(files, names, total, d) {
  const s = 16, root = s + 7, jroot = s + 8, sec = x => { const o = Z(2048); o.set(x); return o; };
  const pt = (lba, big) => cat(Uint8Array.from([1, 0]), pack(big ? '>I' : '<I', lba), pack(big ? '>H' : '<H', 1), Z(2));
  const dir = (lba, jol) => {
    const items = files.map((f, i) => [names[i][jol ? 1 : 0], f]).sort((x, y) => cmp(x[0], y[0]));
    const recs = cat(dirRec(lba, 2048, 2, Z(1), d), dirRec(lba, 2048, 2, Uint8Array.from([1]), d), ...items.map(([nm, f]) => dirRec(f.data / 2048, f.bytes.length, 0, nm, d)));
    if (recs.length > 2048) throw Error('too many files for one directory sector');
    return sec(recs);
  };
  const stamp = A(d.toISOString().replace(/\D/g, '').slice(0, 14) + '00\0');
  const vd = (kind, jol) => {
    const v = Z(2048); v[0] = kind; v.set(A('CD001'), 1); v[6] = 1;
    v.fill(32, 8, 72);
    if (jol) { const id = 'my-polyglot'; for (let k = 0; k < id.length; k++) v[41 + 2 * k] = id.charCodeAt(k); for (let k = 40 + 2 * id.length; k < 72; k += 2) { v[k] = 0; v[k + 1] = 32; } }
    else v.set(A('MY_POLYGLOT'), 40);
    v.set(b32(total), 80); if (jol) v.set(A('%/E'), 88);
    v.set(b16(1), 120); v.set(b16(1), 124); v.set(b16(2048), 128); v.set(b32(10), 132);
    v.set(pack('<I', jol ? s + 5 : s + 3), 140); v.set(pack('>I', jol ? s + 6 : s + 4), 148);
    v.set(dirRec(jol ? jroot : root, 2048, 2, Z(1), d), 156);
    v.fill(32, 190, 813);
    v.set(stamp, 813); v.set(stamp, 830); v.set(A('0'.repeat(16) + '\0'), 847); v.set(A('0'.repeat(16) + '\0'), 864); v[881] = 1;
    return v;
  };
  const term = Z(2048); term[0] = 255; term.set(A('CD001'), 1); term[6] = 1;
  return cat(vd(1, false), vd(2, true), term, sec(pt(root, false)), sec(pt(root, true)), sec(pt(jroot, false)), sec(pt(jroot, true)), dir(root, false), dir(jroot, true));
}
const pdfStr = s => s.replace(/[^\x20-\x7e]/g, '?').replace(/[\\()]/g, m => '\\' + m);

async function build(img, files, viewer) {
  const now = new Date(), secs = Math.floor(now / 1000);
  const dosT = (now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1);
  const dosD = ((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
  const {w, h, rgba} = img;
  const raw = Z(h * (w * 4 + 1));
  for (let y = 0; y < h; y++) raw.set(rgba.subarray(y * w * 4, (y + 1) * w * 4), y * (w * 4 + 1) + 1);
  const idat = await deflate(raw);
  const rgb = Z(w * h * 3);
  for (let i = 0, j = 0; i < rgba.length; i += 4, j += 3) { const a = rgba[i + 3] / 255; for (let k = 0; k < 3; k++) rgb[j + k] = Math.round(rgba[i + k] * a + 255 * (1 - a)); }
  const pdfImg = await deflate(rgb);
  files = files.map(f => ({name: f.name.replace(/[\x00-\x1f/\\]/g, '_'), bytes: f.bytes}));
  for (const f of files) { f.zipname = 'my-polyglot/' + f.name; f.crc = crc32(f.bytes); if (U(f.zipname).length > 133) throw Error('file name too long: ' + f.name); }

  const L = new Lay(), H = 157;
  L.put(A('\x89PNG\r\n\x1a\n')); L.chunks.push(['IHDR', 8]); L.put(ihdr(w, h).slice(0, 21));
  L.boundary('heAd');
  L.put(A(" 2>/dev/null;:<<'EOT'\n"));
  tarFields(L, 0, 0, 'x', null, secs);
  L.at(H, A('%PDF-1.7\n'));
  L.padTo(512);
  let rs = L.put(A('000000 comment='));
  L.put(viewer.head);
  const list = files.map(f => `  ${f.name}  (${f.bytes.length} bytes)`).join('\n');
  const msg = `a polyglot, made in the browser by rename-it-and-it-changes\n\nthis file is a png, a web page, a zip, a pdf, a tar, a shell script and an iso\ndisk image, all at once. inside the zip, the tar and the iso:\n\n${list}\n\nrename it: .png .html .zip .pdf .tar .sh .iso\n`;
  L.put(cat(A('\nEOT\n'), U(`[ -t 2 ] && printf '\\033[2A\\033[J' >&2\ncat <<'MAP'\n${msg}MAP\nexit 0\n`)));
  let first = true;
  const js = L.cur + 12 + viewer.js.length <= 32768 - 24;
  if (js) { L.boundary('scRp', first); first = false; L.put(viewer.js); }
  L.padTo(32768 - 12); L.boundary('isOv', first); first = false;
  const isoAt = L.cur; L.put(Z(9 * 2048));
  if (!js) { L.boundary('scRp'); L.put(viewer.js); }
  L.boundary('IDAT'); L.put(idat);
  let hp = 0;
  files.forEach((f, i) => {
    const prec = paxrec('path', U(f.zipname));
    if (i > 0) { hp = L.cur; tarFields(L, hp, 0, 'x', 'PaxHeader', secs); L.padTo(hp + 512); rs = L.put(A('000000 comment=')); }
    L.boundary('fiLe');
    const data = roundup(L.cur + 1 + prec.length + 512, 2048);
    L.padTo(data - 512 - prec.length - 1); L.put(A('\n')); L.at(rs, A(String(L.cur - rs).padStart(6, '0'))); L.put(prec);
    L.at(hp + 124, A((data - 512 - (hp + 512)).toString(8).padStart(11, '0') + '\0'));
    tarFields(L, data - 512, f.bytes.length, '0', f.zipname, secs);
    const nm = U(f.zipname), ex = 167 - 30 - nm.length;
    const lfh = cat(pack('<IHHHHHIIIHH', 0x04034b50, 10, 0x800, 0, dosT, dosD, f.crc, f.bytes.length, f.bytes.length, nm.length, ex), nm, pack('<HH', 0x7970, ex - 4), Z(ex - 4));
    f.lfh = data - 167; L.at(f.lfh, lfh);
    L.padTo(data); f.data = L.put(f.bytes); L.padTo(roundup(L.cur, 512));
  });
  L.put(Z(1024));
  L.at(isoAt, isoStructs(files, isoNames(files), roundup(L.cur, 2048) / 2048, now));

  // pdf: one page, the picture and the list
  L.boundary('pdFb');
  const pw = 612, iw = 516, ih = Math.min(500, Math.round(iw * h / w)), iw2 = Math.round(ih * w / h);
  let content = `q ${iw2} 0 0 ${ih} 48 ${740 - ih} cm /Im1 Do Q\nBT /F1 20 Tf 48 ${712 - ih} Td (a polyglot) Tj ET\n`;
  let y = 690 - ih;
  for (const line of ['png, web page, zip, pdf, tar, shell script and iso, one file.', '', ...files.map(f => `${f.name}  ${f.bytes.length} bytes`)].slice(0, 40)) {
    content += `BT /F2 10 Tf 48 ${y} Td (${pdfStr(line)}) Tj ET\n`; y -= 14; if (y < 40) break;
  }
  const objs = {
    1: A('<</Type/Catalog/Pages 2 0 R>>'), 2: A('<</Type/Pages/Kids[3 0 R]/Count 1>>'),
    3: A(`<</Type/Page/Parent 2 0 R/MediaBox[0 0 ${pw} 792]/Resources<</Font<</F1 5 0 R/F2 6 0 R>>/XObject<</Im1 7 0 R>>>>/Contents 4 0 R>>`),
    4: cat(A(`<</Length ${content.length}>>stream\n`), A(content), A('\nendstream')),
    5: A('<</Type/Font/Subtype/Type1/BaseFont/Helvetica-Bold>>'), 6: A('<</Type/Font/Subtype/Type1/BaseFont/Courier>>'),
    7: cat(A(`<</Type/XObject/Subtype/Image/Width ${w}/Height ${h}/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/FlateDecode/Length ${pdfImg.length}>>stream\n`), pdfImg, A('\nendstream')),
    8: A('<</Title(a polyglot)/Creator(rename-it-and-it-changes)>>'),
  };
  const off = {};
  for (let k = 1; k <= 8; k++) off[k] = L.put(cat(A(`${k} 0 obj\n`), objs[k], A('\nendobj\n'))) - H;
  const x = L.cur;
  let xr = 'xref\n0 9\n0000000000 65535 f \n';
  for (let k = 1; k <= 8; k++) xr += String(off[k]).padStart(10, '0') + ' 00000 n \n';
  L.put(A(xr + 'trailer\n<</Size 9/Root 1 0 R/Info 8 0 R>>\n'));
  const trailer = A(`startxref\n${x - H}\n%%EOF\n`);

  L.boundary('ziPd');
  const cd = L.cur;
  for (const f of files) {
    const nm = U(f.zipname);
    L.put(cat(pack('<IHHHHHHIIIHHHHHII', 0x02014b50, 0x031e, 10, 0x800, 0, dosT, dosD, f.crc, f.bytes.length, f.bytes.length, nm.length, 0, 0, 0, 0, (0o100644 << 16) >>> 0, f.lfh), nm));
  }
  const eocd = L.cur, tail = trailer.length + 16, pad = (2048 - (eocd + 22 + tail) % 2048) % 2048;
  if (pad + tail > 65535) throw Error('zip comment too long');
  L.put(pack('<IHHHHIIH', 0x06054b50, 0, 0, files.length, files.length, eocd - cd, cd, pad + tail));
  L.padTo(L.cur + pad); L.put(trailer);
  L.boundary('IEND'); L.put(Z(4));

  const out = L.b.slice(0, L.n), ranges = L.chunks.map(([t, hd], i) => [t, hd, hd + 8, i + 1 < L.chunks.length ? L.chunks[i + 1][1] - 4 : hd + 8]);
  for (const [t, hd, ds, de] of ranges) { out.set(pack('>I', de - ds), hd); out.set(A(t), hd + 4); }
  const crcs = () => { for (const [t, hd, ds, de] of ranges) out.set(pack('>I', crc32(out, hd + 4, de)), de); };
  crcs(); L.b = out; for (const f of L.fix) f(); crcs();
  return out;
}

async function decode(file) {
  const bmp = await createImageBitmap(file);
  const k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
  const w0 = Math.max(1, Math.round(bmp.width * k)), h0 = Math.max(1, Math.round(bmp.height * k));
  const [w, h] = safeSize(w0, h0);           // a transparent edge of a few pixels keeps bash happy
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const g = c.getContext('2d'); g.drawImage(bmp, 0, 0, w0, h0);
  return {w, h, rgba: new Uint8Array(g.getImageData(0, 0, w, h).data.buffer)};
}
return {build, decode};
})();

async function show(buf) {
  const b = new Uint8Array(buf), {M, info} = dissect(b), segs = segments(M, b.length);
  const url = URL.createObjectURL(new Blob([b], {type: 'application/octet-stream'}));
  document.getElementById('self').src = URL.createObjectURL(new Blob([b], {type: 'image/png'}));
  let sha = 'sha256 needs https';
  try { sha = [...new Uint8Array(await crypto.subtle.digest('SHA-256', b))].map(x => x.toString(16).padStart(2, '0')).join(''); } catch (err) {}
  document.getElementById('size').textContent = `${fmt(b.length)} bytes.`;
  const present = FACES.filter(f => M.some(m => m.f === f[0]));
  const list = a => a.map(([n, s]) => `<i title="${esc(n)}, ${fmt(s)} bytes">${esc(n.split('/').pop())}</i>`).join('');
  const infoFor = {
    png: () => info.size ? `${info.size[0]} x ${info.size[1]}, ${info.chunks.length} chunks` : '',
    html: () => 'you are looking at it',
    zip: () => list(info.zip || []),
    pdf: () => `${info.pages} page${info.pages === 1 ? '' : 's'}`,
    tar: () => list(info.tar || []),
    sh: () => `run it with bash, ${info.shLines} lines`,
    iso: () => `mounts as ${esc(info.vol || 'a disk')}`,
  };
  const cols = `var(--depth) repeat(${present.length},minmax(0,1fr))`;
  const body = document.getElementById('body');
  body.innerHTML = `<section class=faces style="--n:${present.length}"><div class=lead></div>${present.map(([f, n]) => `
    <div class=face data-f=${f}><div class=sw style="background-image:${bg(f, 'read')}"></div><b>${n}</b>
    <span class=info>${infoFor[f]()}</span>
    <a class=dl href="${url}" download="rename-it.${f}">save as .${f}</a>
    <code class="sha mono" title="sha256">${sha}</code></div>`).join('')}
    <div class=note><b>same sha256 under every button.</b>it's one file. the name you save it under decides which format you get.</div></section>
    <section class=well><div class=log><div class=trk style="grid-template-columns:${cols}"><div>BYTE</div>${present.map(([f, n]) => `<div>${n}</div>`).join('')}</div>
    ${segs.map((s, i) => {
      const w = 1 + Math.floor(Math.log2(s.e - s.a + 1));
      return `<div class=row data-i=${i} style="height:${Math.round(6 + w * 3.3)}px;grid-template-columns:${cols}"><div class="d mono">${fmt(s.a)}</div>${present.map(([f]) => {
        const m = s.on[f];
        return `<div class="c t-${f}"${m ? ` style="background-image:${bg(f, m.k)}"` : ''}></div>`;
      }).join('')}</div>`;
    }).join('')}</div><aside class=detail id=detail></aside></section>
    <section class=make><h2>make your own</h2><div class=in>
      <label class=dl>pick a picture<input type=file accept="image/*" id=mki></label>
      <label class=dl>pick some files<input type=file multiple id=mkf></label>
      <button class="dl go" id=mkb disabled>build it</button>
      <span class=st id=mks>your picture becomes the png face, your files go in the zip, the tar and the iso. nothing leaves your browser.</span></div>
      <div class=out id=mko></div></section>
    <footer class=foot><span class=mono>${fmt(b.length)} bytes, ${segs.length} ranges, ${M.length} things the readers look at</span><a href="https://github.com/xevrion/rename-it-and-it-changes">how it works, and the builder</a></footer>
    <pre id=marks hidden>${JSON.stringify(M.map(m => [m.f, m.a, m.e, m.k]))}</pre>`;
  if (present.length < 7) body.querySelector('.faces').style.gridTemplateColumns = `${cols} var(--side)`;
  const det = document.getElementById('detail'), log = body.querySelector('.log');
  let sel = null;
  const pick = i => {
    const s = segs[i];
    if (!s) return;
    if (sel) sel.classList.remove('sel');
    sel = log.querySelector(`.row[data-i="${i}"]`); sel.classList.add('sel');
    const on = present.filter(([f]) => s.on[f]), off = present.filter(([f]) => !s.on[f]);
    det.innerHTML = `<div class=rng>bytes ${fmt(s.a)} to ${fmt(s.e - 1)}</div><div class="len mono">${fmt(s.e - s.a)} bytes, starting at 0x${s.a.toString(16)}</div>
      <ul>${on.map(([f, n]) => `<li class=${s.on[f].k}><span class=s style="background-image:${bg(f, s.on[f].k)}"></span><b>${n}</b><span>${esc(s.on[f].r)}</span></li>`).join('')}</ul>
      ${off.length ? `<p class=none>${on.length ? 'never looked at by' : 'nobody reads these bytes, not even'} ${off.map(f => f[1]).join(', ')}</p>` : ''}
      <pre class="hex mono">${hexdump(b, s.a, s.e)}</pre>`;
  };
  log.addEventListener('pointerover', ev => { const r = ev.target.closest('.row'); if (r && ev.pointerType === 'mouse') pick(+r.dataset.i); });
  log.addEventListener('pointerdown', ev => { const r = ev.target.closest('.row'); if (r) pick(+r.dataset.i); });
  pick(0);
  const T = new TextDecoder('latin1').decode(b), hs = T.indexOf('<html'), pe = T.indexOf('>', T.indexOf('<plaintext', hs)) + 1;
  const js0 = T.indexOf('/*@' + 'js{*/'), js1 = T.indexOf('/*}js' + '@*/') + 9;
  const viewer = {head: b.slice(hs, pe), js: b.slice(js0, js1)};
  const $ = id => document.getElementById(id), mst = $('mks');
  let pic = null, extra = [];
  $('mki').addEventListener('change', e => { pic = e.target.files[0] || null; $('mkb').disabled = !pic; mst.textContent = pic ? `picture: ${pic.name}. ${extra.length ? extra.length + ' files picked.' : 'pick some files too, or it carries just the picture.'}` : mst.textContent; });
  $('mkf').addEventListener('change', e => { extra = [...e.target.files]; mst.textContent = `${extra.length} files picked.` + (pic ? '' : ' now a picture.'); });
  $('mkb').addEventListener('click', async () => {
    $('mkb').disabled = true; mst.textContent = 'building...';
    try {
      const img = await MK.decode(pic);
      const list = await Promise.all((extra.length ? extra : [pic]).map(async f => ({name: f.name, bytes: new Uint8Array(await f.arrayBuffer())})));
      const out = await MK.build(img, list, viewer);
      window.lastPolyglot = out;
      const h = [...new Uint8Array(await crypto.subtle.digest('SHA-256', out))].map(x => x.toString(16).padStart(2, '0')).join('');
      const u = URL.createObjectURL(new Blob([out], {type: 'application/octet-stream'}));
      mst.textContent = `done, ${fmt(out.length)} bytes, ${img.w} x ${img.h}. same file under every name:`;
      $('mko').innerHTML = ['png', 'html', 'zip', 'pdf', 'tar', 'sh', 'iso'].map(x => `<a class=dl href="${u}" download="my-polyglot.${x}">.${x}</a>`).join('') + `<code class=mono>${h}</code>`;
    } catch (err) { mst.textContent = 'that broke: ' + err.message; }
    $('mkb').disabled = false;
  });
  for (const card of body.querySelectorAll('.face')) {
    card.addEventListener('pointerenter', () => { log.classList.add('focus'); log.querySelectorAll('.t-' + card.dataset.f).forEach(c => c.classList.add('t-focus')); });
    card.addEventListener('pointerleave', () => { log.classList.remove('focus'); log.querySelectorAll('.t-focus').forEach(c => c.classList.remove('t-focus')); });
  }
}

addEventListener('dragover', e => e.preventDefault());
addEventListener('drop', e => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) f.arrayBuffer().then(show); });
fetch(location.href.split('#')[0], {cache: 'no-store'}).then(r => r.arrayBuffer()).then(show).catch(() => {
  document.getElementById('body').innerHTML = `<div class=drop>this page reads its own bytes, and browsers don't let a file:// page do that.<br>serve it over http (python3 -m http.server) or drop this same file here.</div>`;
});
})();
'''

if __name__ == '__main__':
    main()
