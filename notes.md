# notes

the learning log. what i measured, what broke, and what i believed that wasn't true.

### the one sentence

most file formats promise to ignore certain bytes (skippable png chunks, a zip comment, a pax comment, a heredoc, hidden text, the iso system area), so if every format's ignored region is exactly where the others put their stuff, one file is all of them.

### design direction (written before any css)

a geologist's core log. the file is a drill core, byte 0 at the top, and each format is a track running down beside it, filled with a USGS style lithology pattern where that format reads the rock (sandstone dots for png, brick for pdf, shale dashes for zip and so on). light paper, black ink, Archivo condensed for the big type, Spline Sans Mono for offsets and hex. the picture, the pdf pages and the shell output are the same log drawn three other ways.

### measured

every number here is from a real run on the M6, python 3.15.2, with the docs in the payload at the time of writing.

| stage (`--faces`) | file size | added | layout rounds | build time | ranges in the map |
|---|---|---|---|---|---|
| png | 121,957 | +121,957 | 3 | 21 ms | 29 |
| png,zip | 122,575 | +618 | 3 | 26 ms | 40 |
| png,zip,pdf | 132,418 | +9,843 | 4 | 42 ms | 59 |
| png,zip,pdf,tar | 145,743 | +13,325 | 4 | 51 ms | 87 |
| png,zip,pdf,tar,sh | 152,351 | +6,608 | 4 | 58 ms | 93 |
| png,zip,pdf,tar,sh,iso | 196,608 | +44,257 | 4 | 67 ms | 112 |
| all seven | 219,136 | +22,528 | 4 | 89 ms | 118 |

- payload (polyglot.py, README, BUILDING, verify.sh): 105,468 bytes, stored once, listed by tar, zip and iso
- so the polyglot overhead is about 114 KB on top of the files, and most of that is fixed costs:
  the picture slot (16 KB, the IDAT itself is 7.4 KB), the iso system area (the gap up to 32 KB) plus 18 KB of iso structures, the pdf (34.5 KB, 8 pages of uncompressed drawing commands), the page script (22 KB)
- zip is nearly free (+618 bytes): local headers, central directory, eocd. it reuses the bytes already there
- tar costs a 512 byte header per file, a pax header per file after the first, and padding to 512
- iso is the expensive one cuz of the 2048 alignment and the 32 KB it insists on owning at the start
- the shell safe IHDR search: 1 try. 1200 x 630 happened to be safe as is. over 80,000 sizes (1000 to 1399 wide, 500 to 699 tall) 55.8% are safe, checked in 0.06 s. the search is microseconds, not a "puzzle", the puzzle was realising it was needed
- `verify.sh`: 24 checks, all pass, 3.8 seconds wall clock (most of it Chrome and hdiutil)
- the strip merge in the pdf: drawing one rectangle per range per track made the pdf about 78 KB bigger than drawing runs. the whole file went from 247,808 to 169,984 bytes with just that change

### assumptions that turned out wrong

- **"pdf offsets are absolute."** they are in the spec's mind, but when the header isn't at byte 0, CoreGraphics and qpdf both count from the `%PDF-`. Preview still opened my absolute version, it just rebuilt the xref silently, which i only saw with `CG_PDF_VERBOSE=1`. so "it opens" is not "it's right", and verify.sh now greps for any repair message
- **"the first header can be pax x, and the next one can be another pax x."** bsdtar says no ("Ignoring malformed pax extended attribute", exit 1). python's tarfile doesn't mind. merged them into one
- **"bash will choke on NULs."** bash 3.2 (the one macOS ships) only cares about a NUL in the *first* line. after that it drops them. sh, zsh and dash all run the file too, which i didn't expect for zsh
- **"`file` will say PNG."** it says `POSIX tar archive`, cuz libmagic tries the ustar magic at 257 before png. `file -k` keeps going and lists png, iso 9660 and tar
- **"lines 1 and 2 can be silenced somehow."** they can't from inside the file. bash runs line 1 before it has read a single byte i control, and there's no way to make it start a multi line construct out of `\x89PNG\r`. the script erases them from the terminal with `\033[2A\033[J`, which is a cosmetic fix and i say so
- **"a raw iso just has to have the right descriptors."** hdiutil also wants the file size to be a whole number of 2048 byte sectors
- **"the picture can just be rendered at the end."** it's a map of the file, so it moves the file, see below

### the offset bugs, with symptoms

**everything died at once.** first full run, tar, zip and pdf all failed together:

```
bsdtar: Archive entry has empty or unreadable filename ... skipping.
bsdtar: Damaged tar archive
file #1:  bad zipfile offset (local header sig):  53081
qpdf: can't find PDF header
```

three unrelated formats, one cause: `Layout.pad_to()` wrote zeros while moving the cursor forward, and the tar header fields, the `%PDF-` at byte 157 and the zip local headers inside the tar prefix fields are all written ahead of the cursor. moving over them erased them. they died together cuz they all live in the same 512 byte blocks, which is a good way to see how tangled the layout is.

**the layout never settled.** the builder rebuilds until the bytes stop changing (the picture shows the layout, the layout depends on the picture). after the page script grew it ran forever, IDAT compressed to 6978, 7000, 6978, 7000... each size shifted everything after it by 22 bytes, which flipped one range's width in the picture (widths are `1 + floor(log2(size))`, so it only flips near a power of two), which changed the compressed size back. fix: a fixed 16 KB slot for PLTE + IDAT + a `paDd` filler chunk, so the picture's size can't move anything.

**hdiutil: image not recognised.** and `diskutil image attach` said `The disk image is corrupted`, while `file` was happily reporting `ISO 9660 CD-ROM filesystem data 'RENAME_IT'`. the file was 174,511 bytes, not a multiple of 2048. padded a copy, it mounted. the padding lives in the zip comment, before the pdf trailer, so `%%EOF` stays in the last few bytes.

**blank patterns on the page.** every cell of the core log was empty. the svg pattern is a data url inside `url("...")` inside `style="..."`, so the first inner `"` ended the attribute. single quotes, and `'` escaped as `%27` cuz `encodeURIComponent` leaves it alone.

**3 lines of stderr that were 2.** a bug in verify.sh, not the file: `splitlines()` also splits on `\r`, and the first error contains `\x89PNG\r`.

### make your own, the browser port

- the page carries a javascript port of the layout. it reuses the page's own head and script bytes for the new file's html face, so a polyglot made in the browser dissects itself the same way
- the user's picture is truecolor + alpha (colour type 6) instead of a palette, compressed with `CompressionStream('deflate')`, which is zlib format, exactly what IDAT wants
- shell safety for a picture you can't choose the size of: the canvas grows by a few transparent pixels until the IHDR bytes are safe. a 333 x 201 test picture came out 333 x 203
- the heAd chunk's length in the browser build is always 32,715 (it runs to the iso), bytes `00 00 7F CB`, safe, so no nudge needed there
- tested by setting the file inputs from a harness with `DataTransfer`, clicking build, and pulling the bytes back out base64 through the dom. 104,448 bytes, passes pngcheck, unzip, bsdtar, tarfile, qpdf, PDFKit, bash, hdiutil

### why the non obvious choices

- **fixed 6 digit pax length (`000000 comment=`).** a pax record starts with its own total length *including those digits*, and the comment is opened before i know what goes in it. leading zeros are legal for both bsdtar and tarfile, so the length is a fixed width placeholder patched at the end
- **the zip local header lives inside the tar header.** both have to be right before the file data. the ustar `prefix` field (345 to 499) plus the 12 spare bytes after it are 167 bytes, the pax `path=` overrides the prefix, so the zip header goes there with an unknown extra field (`0x7970`) padding it to end exactly on the 512 boundary
- **files are stored, not compressed.** so tar's data block, zip's entry and iso's extent can be the same bytes. compressing for zip would mean a second copy
- **classic xref table, not a cross reference stream.** readable in a hex editor, 20 bytes per entry, nothing to inflate. the page parses it in about ten lines
- **the page script lives in the raw text after `<plaintext>`.** the head has to fit in the first 32 KB with everything else. the script is pulled back out of `plaintext.textContent`, which also means it works the same whether the file is served or dropped
- **fixups in a specific order.** png chunk lengths, then crcs, then tar checksums (they cover the chunk length at bytes 33 to 36), then crcs again (the checksums are inside chunks)
- **joliet.** without it Finder shows `POLYGLOT.PY` and `README.MD`. with a second descriptor and a second directory tree in utf-16, it shows the real names. 4 KB for that
- **the picture is a map of itself.** the alternative was some unrelated image, and then the faces wouldn't be about each other

### what made it click

reading the formats as "where does each one promise not to look". once i had that list (png ancillary chunks, zip comment and everything before the first local header, pax comments, heredoc, hidden text, iso system area, pdf everything between objects), the byte map mostly drew itself. Ange Albertini's corkami posters are where i first saw these drawn out.

### to try later

- a cross reference stream instead of the classic table, and see which readers care
- a jpeg face (the jpeg comment segment can hold 64 KB, but jpeg also wants byte 0, so it's either png or jpeg, never both)
- wasm or a java `.jar` (a jar is a zip, so that might be nearly free)
- make the zip compress the files and keep tar and iso on the stored copy, see how much smaller it gets
- test on Windows: does Explorer mount the iso, and does its zip reader like the comment trick
- GNU tar and pdf.js, which i didn't have here
- make the browser builder do the core log picture and the eight pdf pages too, right now a custom polyglot gets one pdf page
