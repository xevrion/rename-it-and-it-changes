# building one yourself

this is the guide i wish i had, from an empty file to one that's seven formats. every stage below is a checkpoint you can stop at, and each one is real: `polyglot.py --faces` builds exactly that stage and `verify.sh` checks exactly those faces.

```sh
python3 polyglot.py --faces png,zip -o stage2.png && ./verify.sh stage2.png png,zip
```

the stages are in the order i actually added them. the order matters more than you'd think, cuz every format you add takes away space from the ones already there, and the later ones (tar, the shell script, the iso) only fit cuz of decisions made for the earlier ones.

the one idea you need before any of it: **most formats have places where they promise to ignore bytes**. a png skips chunks it doesn't know, a zip ignores everything before its first file and calls everything after its last record a comment, tar throws away pax comments, bash ignores a heredoc, html shows text and css can hide text, iso leaves its first 32 KB alone. a polyglot is just a file where every format's "ignored" area is exactly where the others put their stuff.

the builder is one class, `Layout`: a bytearray, a cursor, and a list of notes saying "format X reads bytes a to b". every format is a small function that puts bytes at the cursor or at a fixed offset. the notes are what draw the map later.

```python
class Layout:
    def __init__(self):
        self.buf = bytearray()
        self.cur = 0
        self.marks = []          # (face, start, end, kind, role)
        self.chunks = []         # [type, header_offset]
        self.fixups = []         # run after chunk lengths are known
```

---

## stage 1: a png

### the rule

a png is the 8 byte signature `89 50 4E 47 0D 0A 1A 0A`, then chunks. a chunk is a 4 byte big endian length, a 4 letter type, the data, and a crc32 of type + data. IHDR has to be first, IEND has to be last, IDAT holds the zlib compressed pixels.

the type's letters are bit flags (bit 5 of each letter is the case). first letter lowercase = ancillary, "safe to skip if you don't know me". second lowercase = private. third must be uppercase, it's reserved. so `heAd` is a private, skippable chunk, and a decoder walks past it without a word. that's where everything else is going to live.

### the bytes after this stage

```
0 - 7        signature
8 - 32       IHDR, 13 bytes of data + crc (1200 x 630, 8 bit palette)
33 - 44      heAd, empty for now (it gets the tar header and the page later)
45 - ...     PLTE (32 colours), IDAT (the picture), paDd (pads the picture to a fixed 16 KB)
16429 - ...  fiLe chunks, one per file (polyglot.py, README, BUILDING, verify.sh), just sitting there
...          IEND
```

the files are in there already even though nothing can read them yet. the next stage turns them into a zip without moving a byte.

### the code

chunks are written as a *boundary*: the crc of the chunk that's ending, then the length and type of the one that's starting. lengths and crcs are placeholders until the very end, cuz later stages edit bytes inside chunks.

```python
def boundary(self, ctype):
    self.chunks.append([ctype, self.cur + 4])
    self.put(bytes(12))
    return self.cur
```

```python
def finalize(L):
    ranges = png_chunk_ranges(L)
    for t, h, ds, de in ranges:
        L.at(h, struct.pack('>I', de - ds) + t.encode())
    ...
    L.at(de, struct.pack('>I', zlib.crc32(bytes(L.buf[h + 4:de])) & 0xffffffff))
```

the picture is drawn by hand into a palette bitmap (there's a tiny 5 x 7 pixel font in the builder for the letters), each row gets a filter byte of 0, and `zlib.compress` does the rest.

### prove it

```sh
python3 polyglot.py --faces png -o stage1.png && ./verify.sh stage1.png png
pngcheck -v stage1.png         # every chunk, every crc, "No errors detected"
sips -g pixelWidth stage1.png  # 1200
```

### the bug

the picture is a map of the file, so it depends on the layout, and the layout depends on how big the picture is. the builder just runs the layout again until the bytes stop changing. that worked fine until the page script got big, then it never settled: the compressed IDAT went 6978, 7000, 6978, 7000 forever, each size moving everything after it just enough to change one strip in the picture, which changed the size back. the fix was to stop the picture's size mattering at all. PLTE + IDAT + a `paDd` filler chunk always take exactly 16 KB. now it settles in 3 or 4 rounds.

---

## stage 2: + zip

### the rule

a zip is read from the END. the reader searches backwards from the last byte for the end of central directory record (signature `PK\5\6`, 22 bytes plus a comment). that record says how many files there are and where the central directory starts. each central directory entry says where that file's local header is. the local header is followed by the file data. all offsets are absolute from byte 0.

so a zip has no opinion about what's before its first local header. but it does want its EOCD to be the last thing in the file, and the png needs IEND to be last. the EOCD has a 2 byte comment length, and whatever's after the record, up to that length, is the comment. so: make the comment length cover the rest of the file.

### the bytes after this stage

```
0 - ...      png signature, IHDR, heAd, the picture slot
16429 - ...  fiLe: zip local header + polyglot.py   (stored, not compressed)
...          fiLe: local header + README.md, BUILDING.md, verify.sh
...          ziPd: central directory (4 entries), EOCD
last 16      IEND crc and the 12 byte IEND chunk = the zip comment
```

### the code

```python
def zip_local_header(f, extra):
    name = f['zipname'].encode()
    ...
    return struct.pack('<IHHHHHIIIHH', 0x04034b50, 10, 0, 0, DOS_TIME, DOS_DATE,
                       f['crc'], f['size'], f['size'], len(name), len(ext)) + name + ext
```

```python
eocd = L.cur
tail = len(trailer) + 16            # the pdf trailer, then the IEND chunk's crc + 12 byte chunk
pad = -(eocd + 22 + tail) % 2048 if sector_pad else 0
comment = pad + tail
L.put(struct.pack('<IHHHHIIH', 0x06054b50, 0, 0, len(files), len(files), eocd - cd, cd, comment))
```

method 0 (stored) on purpose. a stored zip entry is the raw file, which means later the tar and the iso can point at the very same bytes.

### prove it

```sh
python3 polyglot.py --faces png,zip -o stage2.png && ./verify.sh stage2.png png,zip
unzip -t stage2.png
python3 -m zipfile -t stage2.png
```

### the bug

none at this stage, honestly, the offsets were right first time cuz the layout knows where everything is. the zip's bug came later, at the tar stage, where `unzip -t` started saying `bad zipfile offset (local header sig): 53081`. that one was a tar bug wearing a zip costume, see stage 4.

---

## stage 3: + pdf

### the rule

a pdf reader looks for `%PDF-` in the first 1024 bytes (not just at 0). then it goes to the end, finds `startxref` and `%%EOF` in roughly the last kilobyte, reads the number after `startxref`, jumps to the xref table there, and the table gives it the offset of every object. the trailer after the table says which object is the catalog.

so the header has to be early, the trailer has to be late, and the objects can be anywhere in between. the late part already belongs to the zip, but the zip comment is free space, so `startxref ... %%EOF` goes in there.

### the bytes after this stage

```
33 - 50      heAd: "%PDF-1.7"   (at byte 41 now, later it moves into the tar header at 157)
...          picture slot, fiLe chunks
...          pdFb: 22 objects (catalog, pages, 3 fonts, 8 pages + 8 drawings, info), xref table, trailer
...          ziPd: central directory, EOCD
last ~50     zip comment = "startxref N\n%%EOF\n" + IEND
```

### the code

```python
offsets = {}
for num in sorted(objs):
    s = L.put(b'%d 0 obj\n' % num + objs[num] + b'\nendobj\n', 'pdf', f'object {num}')
    offsets[num] = s - H                       # H is where %PDF- is, not 0
x = L.cur
xref = b'xref\n0 %d\n0000000000 65535 f \n' % (info + 1)
xref += b''.join(b'%010d 00000 n \n' % offsets[i] for i in range(1, info + 1))
xref += b'trailer\n<</Size %d/Root 1 0 R/Info %d 0 R>>\n' % (info + 1, info)
return b'startxref\n%d\n%%%%EOF\n' % (x - H)
```

each xref entry is exactly 20 bytes (`0000012345 00000 n ` plus a newline), which is why a classic table is nice to read in a hex editor. the pages are plain uncompressed drawing commands, `re f` for rectangles and `Tj` for text in the built in Helvetica.

### prove it

```sh
python3 polyglot.py --faces png,zip,pdf -o stage3.png && ./verify.sh stage3.png png,zip,pdf
qpdf --check stage3.png
CG_PDF_VERBOSE=1 swift -e 'import PDFKit; print(PDFDocument(url: URL(fileURLWithPath: "stage3.png"))!.pageCount)'
```

### the bug

i wrote the xref with absolute offsets and Preview opened it fine. but with `CG_PDF_VERBOSE=1` CoreGraphics was printing `missing or invalid cross-reference stream` and quietly rebuilding the whole table by scanning the file. turns out when the header isn't at byte 0, CoreGraphics (and qpdf) count every offset **from the header**. so subtract H from everything, and the warnings go away. if verify.sh only checked "does it open", i'd never have found that, which is why the pdf check greps the verbose log for any repair.

---

## stage 4: + tar

### the rule

this is the one that forces the whole layout. a tar is 512 byte blocks. an entry is a header block then the data rounded up to 512. the header has the name at 0 to 99, mode/uid/gid/size/mtime as octal text, a checksum at 148 (sum of all 512 bytes with the checksum field counted as spaces), the typeflag at 156, the linkname at 157 to 256, `ustar\0` at 257, owner names, and a `prefix` at 345 to 499. the archive ends with two zero blocks.

the problem: the first header starts at byte 0, and bytes 0 to 40 are the png signature, the IHDR and the heAd chunk header. those land in the name field. the answer is to make that first entry a **pax extended header**, typeflag `x`. nobody uses the name of a pax header. its data is records like `27 path=some/file\n` (length in decimal, including the length's own digits) that apply to the next real entry.

everything that needs to be early (the pdf header, and later the script and the page) goes inside the png's heAd chunk, which is now inside the tar header and its pax data:

- the `%PDF-` header moves to byte 157, the linkname field, which a pax header doesn't use either
- the pax data starts with a `comment=` record. tar parses it and throws the value away, so its value can swallow anything: later the page, the script, the iso volume, the picture
- then a `path=` record with the first file's real name, then a normal ustar header, then the file

and the zip local header? it has to sit right before the file data, and so does the ustar header. but the ustar header ends with the prefix field, which the pax `path=` overrides, so the zip local header goes there, padded with an unknown extra field so it ends exactly on the block boundary. one 512 byte block, two headers.

### the bytes after this stage

```
0 - 511      tar block 0, a pax header (typeflag x):
  0 - 40       name field = png signature + IHDR + heAd chunk header
  100 - 156    mode, size, checksum, typeflag 'x'
  157 - 165    linkname = "%PDF-1.7\n"
  257 - 264    "ustar\0" "00"
512 - ...    pax data: "000000 comment=" + (picture slot, chunk boundaries) + "\n" + "NN path=.../polyglot.py\n"
D-512 - D    ustar header for polyglot.py, a zip local header in its last 167 bytes
D - ...      polyglot.py, stored once, read by both tar and zip
...          pax header + comment + path, ustar header, data, for every other file
...          two zero blocks, end of archive
...          pdFb, ziPd, IEND as before
```

png chunk boundaries can now only go where tar doesn't look: inside comment values. that's why each file after the first gets its own little pax header with a comment, so the next `fiLe` chunk boundary has somewhere to live.

### the code

```python
def tar_comment_open(L):
    rs = L.put(b'000000 comment=')     # length patched once we know it
    return rs

def tar_comment_close(L, rs, path_rec, align):
    data = roundup(L.cur + 1 + len(path_rec) + 512, align)
    L.pad_to(data - 512 - len(path_rec) - 1)
    L.put(b'\n')
    L.at(rs, b'%06d' % (L.cur - rs))
    L.put(path_rec)
    return data
```

the checksum can only be computed after everything in the block is final, including the png chunk length at bytes 33 to 36. and the png crcs can only be computed after the tar checksums, cuz the checksums are inside png chunks. so `finalize` does: chunk lengths, crcs, tar checksums, crcs again.

### prove it

```sh
python3 polyglot.py --faces png,zip,pdf,tar -o stage4.png && ./verify.sh stage4.png png,zip,pdf,tar
tar -tvf stage4.png                  # only the real files, no junk entry
python3 -c "import tarfile; print(tarfile.open('stage4.png').getnames())"
```

### the bugs

two, and the second one was the worst moment of the build.

first: my first try had the comment in one pax header and the path in a second one right after. bsdtar said `Ignoring malformed pax extended attribute` and exited 1, python was happy. bsdtar doesn't like two `x` headers in a row, so they had to be merged into one.

second: i built everything, ran verify, and **tar, zip and pdf all broke at once**. bsdtar: `Archive entry has empty or unreadable filename ... skipping. Damaged tar archive`. unzip: `bad zipfile offset (local header sig)`. qpdf: `can't find PDF header`. three unrelated formats, one bug: my `pad_to(pos)` (move the cursor forward) was writing zeros as it moved. the tar header fields, the `%PDF-` at 157 and the zip local headers are all written *ahead* of the cursor at fixed offsets, so moving the cursor over them erased them. `pad_to` now only moves the cursor. it makes sense that they died together, they all live in the same 512 bytes.

---

## stage 5: + the shell script

### the rule

bash checks if a script is binary by looking for a NUL in the first line. the png signature's first line is `89 50 4E 47 0D 0A` and has no NUL, so bash runs it, a line at a time, and NULs on later lines get dropped. (i checked this before relying on it, on the bash 3.2 macOS ships.)

- line 1 is `\x89PNG\r`, not a command, an error, bash keeps going
- line 2 is `\x1a`, same
- line 3 starts at byte 8: the IHDR chunk, then heAd's length and type, then bytes i control at 41

so at byte 41, in the tar name field, goes ` 2>/dev/null;:<<'EOT'` and a newline. line 3 becomes "run some junk word, send its error to /dev/null, then start a heredoc into `:`". the heredoc eats every line until one that says exactly `EOT`: the tar header, the pdf header, the comment record, and later the whole page. then the real script, then `exit 0`, and bash never reads the binary part.

the junk word on line 3 is made of the IHDR bytes, and a quote, a paren, a backtick (or `;`, `|`, `<`, `#`, `\`, ...) in there is a syntax error, which kills the script before anything runs. those bytes are the width, height and crc, so:

```python
SH_BAD = set(b'\n\'"`()<>;&|#\\$!{}[]*?~')

def find_shell_safe_size(w0, h0):
    for dw in range(64):
        for dh in range(64):
            if not SH_BAD & set(ihdr_bytes(w0 + dw, h0 + dh)):
                return w0 + dw, h0 + dh
```

heAd's length (bytes 33 to 36) is on line 3 too, so the chunk boundary that ends heAd nudges itself forward a byte at a time until its length has no bad bytes.

### the bytes after this stage

```
0 - 5        line 1: "\x89PNG\r", command not found
6 - 7        line 2: "\x1a", command not found
8 - 62       line 3: IHDR + heAd header + " 2>/dev/null;:<<'EOT'\n"
63 - ...     heredoc body (tar header fields, %PDF-, the pax comment record start)
...          "\nEOT\n", then the script, ending "exit 0\n"
...          everything else, never read by bash
```

### the code

the script prints a map of the file in the terminal (coloured if stdout is a terminal) and its first command wipes the two errors bash printed for lines 1 and 2, since nothing inside the file can stop those:

```sh
[ -t 2 ] && printf '\033[2A\033[J' >&2
if [ -t 1 ]; then cat <<'MAP'
...
fi
exit 0
```

### prove it

```sh
python3 polyglot.py --faces png,zip,pdf,tar,sh -o stage5.png && ./verify.sh stage5.png png,zip,pdf,tar,sh
bash stage5.png; echo "exit $?"
bash stage5.png 2>&1 >/dev/null | cat -v    # the two errors, and nothing else
```

### the bug

this one was in my test, not the file. verify said stderr had 3 lines when i could see 2. python's `splitlines()` splits on `\r` too, and the first error message contains `\x89PNG\r`. split on `\n` only.

---

## stage 6: + iso

### the rule

iso 9660 is sectors of 2048 bytes. sectors 0 to 15 (the first 32 KB) are the system area and the format doesn't care what's in them. sector 16 (byte 32768) is the primary volume descriptor, then any others, then a terminator. the descriptor points at a path table and a root directory, and the directory has a record per file: the file's starting sector and its size.

so: pad heAd's region to 32756, end the chunk there, and start a chunk called `isOv` whose data begins at exactly 32768. nine sectors go in: primary descriptor, joliet descriptor (so names are `polyglot.py` and not `POLYGLOT.PY;1`), terminator, four path tables (little and big endian, for each of the two), two root directories.

files are addressed by sector, so every file has to start on a 2048 boundary. 2048 is a multiple of 512, so the tar is happy too, and the iso directory records just point at the same bytes the tar and zip already use. the alignment comes for free from the pax comment, which can be any length, so it gets as long as it needs to be to push the next file onto a sector.

### the bytes after this stage

```
0 - 32755        everything from before (the iso system area, so the iso ignores it)
32756 - 32767    crc + "isOv" chunk header
32768 - 51199    sectors 16 to 24: descriptors, path tables, root directories
51200 - ...      the picture slot
...              files, each one starting on a 2048 boundary, read by tar, zip AND iso
...              zip comment padded so the file is a whole number of 2048 sectors
```

### prove it

```sh
python3 polyglot.py --faces png,zip,pdf,tar,sh,iso -o stage6.iso && ./verify.sh stage6.iso png,zip,pdf,tar,sh,iso
hdiutil attach -readonly stage6.iso
```

### the bug

hdiutil said `attach failed - image not recognised` (and the newer `diskutil image attach` said `The disk image is corrupted`) even though `file` said `ISO 9660 CD-ROM filesystem data 'RENAME_IT'`. the structures were right. a raw disk image has to be a whole number of sectors and the file was 174511 bytes. i padded a copy to the next 2048 and it mounted straight away, so now the zip comment carries a little padding to round the file up.

---

## stage 7: + html

### the rule

browsers parse html from byte 0 and never refuse anything. so the png signature, the IHDR, the tar header and the shell line all become text in the body. css hides it, and the script removes those text nodes. the page starts at `<html>` around byte 527, inside the pax comment, inside the heredoc.

the page must end in a way that stops the rest of the file from being parsed as markup, cuz the binary part is full of `<` bytes. `<plaintext>` does that: everything after it is raw text, there's no end tag, nothing can close it. style it `display:none` and the whole rest of the file is invisible text.

the head has to stay small, cuz it's in the first 32 KB with the script and everything else. so the page's real javascript (38 KB with the make your own builder in it) is stored later in the file, inside that raw text, between two markers, and the head's one line loader pulls it back out of `plaintext.textContent`:

```html
<script>addEventListener("DOMContentLoaded",function(){var t=document.querySelector("plaintext").textContent;
(0,eval)(t.slice(t.indexOf("/*@"+"js{*/"),t.indexOf("/*}js"+"@*/")))})</script>
<plaintext>
```

(the markers are split with `+` in the loader so the loader doesn't find itself.)

### the bytes after this stage

```
0 - 526       junk text, hidden (png, tar header, shell line, %PDF-, pax record start)
527 - 1340    <html> head, the loader, <plaintext>
1341 - ...    the script for bash (raw text to the browser)
...           the picture slot, the iso: raw text to the browser
51200 - ...   scRp: the page's javascript, read back out of the raw text and run
...           the files, the pdf, the zip: all raw text to the browser
```

### prove it

```sh
python3 polyglot.py -o index.html && ./verify.sh
python3 -m http.server 8000    # then open localhost:8000
```

verify.sh loads it in headless Chrome and compares the byte map the page computed (by parsing its own bytes) with the byte map the builder wrote down while building. they have to match range for range.

### the bugs

the page loaded and every pattern in the core log was blank. the patterns are svg data urls, and i put `url("data:...")` inside a `style="..."` attribute, so the first inner quote ended the attribute. single quotes plus escaping `'` as `%27`.

and a browser won't let a `file://` page fetch itself, so double clicking the `.html` shows a box asking you to serve it or drop the file onto it. over http (GitHub Pages) it just reads itself.

---

## make your own

change `PAYLOAD` in `polyglot.py` to your files, run it, run `./verify.sh`. things that will bite you:

- files are stored uncompressed, three archives share one copy, so big files make a big polyglot
- the iso root directory is one sector, about 40 files
- the head, the script and the page script share the first 32 KB, the page script moves after the iso if it doesn't fit
- if you change the image size, the shell safe search picks the nearest safe one
