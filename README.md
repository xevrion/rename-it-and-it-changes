# rename it and it changes

one file, the exact same bytes, and it's a PNG, a web page, a ZIP, a PDF, a TAR, a shell script and an ISO disk image all at once. you don't convert it, there's nothing clever happening when it opens. you rename it and a different program opens it, and every one of those programs is genuinely happy with it (strict checkers too, `pngcheck` and `qpdf --check` pass with zero warnings).

**live: <https://xevrion.github.io/rename-it-and-it-changes/>**. that page *is* the file. it reads its own bytes and draws a map of which format owns which byte, and every download button gives you the same bytes under a different name (same sha256 under every button, go check).

## try it yourself

download it once, then make copies with different names. it's the same file every time:

```sh
curl -sLo rename-it.png https://xevrion.github.io/rename-it-and-it-changes/
shasum -a 256 rename-it.png                    # remember this

cp rename-it.png rename-it.zip  && unzip rename-it.zip        # a folder with the builder and this readme
cp rename-it.png rename-it.tar  && tar -xf rename-it.tar      # the same folder
cp rename-it.png rename-it.pdf  && open rename-it.pdf         # eight pages
cp rename-it.png rename-it.iso  && open rename-it.iso         # mounts as a disk called RENAME_IT
cp rename-it.png rename-it.html && python3 -m http.server     # then open localhost:8000/rename-it.html
open rename-it.png                                            # a picture of its own byte map
bash rename-it.png                                            # prints the map in your terminal
```

on a mac you can just double click the `.png`, `.zip`, `.pdf` and `.iso` in Finder and Preview, Archive Utility and DiskImageMounter all open it like it's a normal file.

then check it for real:

```sh
git clone https://github.com/xevrion/rename-it-and-it-changes && cd rename-it-and-it-changes
python3 polyglot.py      # rebuilds index.html from scratch, byte for byte the same every time
./verify.sh              # 24 checks with real readers, one section per format
```

## the byte map

this is the whole file. every format wants a different part of it, and the whole project is fitting them together so nobody steps on anybody. "reads" means the reader looks at those bytes and uses them, "skips" means it walks over them on purpose (a png skipping a chunk it doesn't know, tar discarding a comment).

```
offset          what's there                                 PNG        HTML        ZIP         PDF        TAR              SH                 ISO
0 - 7           89 50 4E 47 0D 0A 1A 0A                      signature  junk text   -           -          name field       lines 1 and 2      system area
8 - 32          IHDR chunk, 1200 x 630                       IHDR       junk text                          name field       line 3
33 - 40         length + "heAd", the first private chunk     chunk hdr  junk text                          name field       line 3
41 - 62         " 2>/dev/null;:<<'EOT'"                      skips      junk text                          name field       ends line 3,
                                                                                                           (pax, unused)    opens a heredoc
63 - 156        tar mode, size, checksum, typeflag x         skips      junk text                          header fields    heredoc (ignored)
157 - 165       "%PDF-1.7"                                   skips      junk text               header     linkname field   heredoc
166 - 511       ustar magic, owner names                     skips      junk text                          header fields    heredoc
512 - 526       "000000 comment="                            skips      junk text                          pax record       heredoc
527 - 1340      <html> ... <plaintext>                       skips      THE PAGE                           comment value    heredoc
1341 - 3794     EOT, the script, exit 0                      skips      raw text                           comment value    THE SCRIPT
3795 - 32755    PLTE, IDAT (the picture), paDd padding       PICTURE    raw text                           comment value                      system area
32756 - 32767   crc + length + "isOv"                        chunk hdr  raw text                           comment value
32768 - 51199   volume descriptors, path tables, root dirs   skips      raw text                           comment value                      VOLUME
51200 - 89696   crc + "scRp", the page's javascript          skips      run by the                         comment value
                                                                        page
89700 - 91602   crc + "fiLe", path=.../polyglot.py           chunk hdr  raw text                           comment, path
91648 - 92159   ustar header with a zip local header         skips      raw text    local hdr              file header
                hiding in its prefix field
92160 - ...     polyglot.py, stored ONCE                     skips      raw text    file data              file data                          file data
...             same again for verify.sh, README, BUILDING   skips      raw text    ...                    ...                                ...
~ -             two zero blocks                              skips      raw text                           end of archive
~ -             crc + "pdFb", 22 pdf objects, xref table     chunk hdr  raw text                objects
~ -             crc + "ziPd", central directory, EOCD        chunk hdr  raw text    CD + EOCD
last ~70 bytes  "startxref N %%EOF", crc, IEND            IEND       raw text    comment     trailer
```

(the exact offsets after the first few KB move around when the docs change, cuz the docs are inside the file. the page always shows the real ones, and `python3 polyglot.py --map` prints them.)

the two ends are the fight. png, tar, the shell script and the pdf header all want the first kilobyte, and zip and the pdf trailer both want the last bytes. the trick that makes it work is that a png is mostly *chunks the decoder is told to skip*, so almost every byte of the file is inside a png chunk that Preview ignores, and every other format lives in there.

## how it works, one format at a time

### PNG: the boss, it owns byte 0

a png is an 8 byte signature and then a list of chunks. every chunk is `length (4 bytes) + type (4 letters) + data + crc32 (4 bytes)`. the type's letters are flags: if the **first** letter is lowercase the chunk is *ancillary*, which means "if you don't understand me, skip me", and the **third** letter has to be uppercase cuz it's a reserved bit. so a chunk called `heAd` or `ziPd` is 100% legal, and Preview walks straight past it.

that's the whole foundation. the file is a real, strictly valid png (`pngcheck -v` checks every crc and every rule and says OK), its only *critical* chunks are IHDR, PLTE, IDAT and IEND, and everything else in this list lives inside private chunks called `heAd`, `scRp`, `isOv`, `paDd`, `fiLe`, `pdFb` and `ziPd`.

the picture itself is a map of the file it's inside, which is a fun loop: the map depends on where things are, and where things are depends on how big the picture is. the builder runs the layout until it stops changing (4 rounds), and the picture gets a fixed 16 KB slot so its size can't push anything else around (see notes.md, it flip-flopped forever before that).

### ZIP: it reads the file backwards

a zip reader doesn't start at the top. it jumps to the end, searches backwards for the *end of central directory* record (`PK\5\6`), which says where the central directory is, which says where each file's local header is, as an absolute offset. so a zip doesn't care at all what comes before it, as long as every offset is right.

the catch is that the zip wants to be at the end, and so does the png (it has to end with IEND). the fix is the EOCD's comment length field: i set it to cover everything after the record. so as far as the zip knows, the pdf trailer and the png's last 16 bytes are just its comment, and the file ends exactly where the zip says it does.

```python
tail = len(trailer) + 16            # the pdf trailer, then the IEND chunk's crc + 12 byte chunk
comment = pad + tail
L.put(struct.pack('<IHHHHIIH', 0x06054b50, 0, 0, len(files), len(files), eocd - cd, cd, comment))
```

the files are *stored*, not compressed, which matters later, cuz it means the zip's copy of a file is the raw file and other formats can point at the same bytes.

### PDF: header near the start, trailer near the end

pdf readers accept the `%PDF-` header anywhere in the first 1024 bytes, and then they find the document from the END: `startxref` near the end gives the offset of the xref table, the xref table gives the offset of every object, and the trailer says which object is the root.

so the header hides at byte 157, in the middle of the tar header (its linkname field, which a pax header never uses), the objects and the classic xref table sit in a `pdFb` chunk, and `startxref ... %%EOF` goes inside the zip comment at the very end.

the thing i got wrong at first: Preview (CoreGraphics) and qpdf count xref offsets **from where `%PDF-` is**, not from byte 0. with absolute offsets Preview still opened the file, but only cuz it quietly rebuilt the xref table, and you only see that with `CG_PDF_VERBOSE=1`. so every offset in the table is the real offset minus 157, and now it opens without any repair.

i went with a classic xref table instead of a cross reference stream cuz you can read it with your eyes in a hex editor, and it's 20 bytes per object, nothing to decompress.

### TAR: a header that starts with a png

a tar is a row of 512 byte blocks, and the first block of every entry is a header: name at 0 to 99, size at 124, a checksum at 148, a typeflag at 156, and `ustar` at 257. this file's first block starts with the png signature and the IHDR, so they land in the name field, and that would be the worst filename ever.

so the first header is a **pax extended header** (typeflag `x`). its name is never used for anything, its data is a list of records like `27 path=some/file\n` that apply to the next real file. the first record is `comment=`, and its value swallows everything that has to come early: the web page, the script, the iso volume, the picture. tar parses it and throws it away. the second record is `path=`, the real name of the first file. then comes a normal header and the file.

two details i learned the hard way:

- bsdtar refuses two `x` headers in a row ("Ignoring malformed pax extended attribute"), so the giant comment and the first file's path have to be in the *same* pax header.
- a pax record starts with its own length in decimal, *including the digits of the length*. the comment gets written before i know how long it is, so it gets a fixed 6 digit length with leading zeros (`000000 comment=`), patched at the end. bsdtar and python's `tarfile` are both fine with leading zeros.

the checksums get filled in last, after the png chunk lengths are known, cuz those lengths are inside the first tar header. and then the png crcs get computed again, cuz the checksums are inside png chunks. the order of fixups is a whole thing.

### the shell script: bash runs a picture

bash only refuses a file as binary if there's a NUL byte in the *first line*, and the png signature's first line is `89 50 4E 47 0D` then a newline, no NUL. so bash runs it, line by line:

- line 1 is `\x89PNG\r`, command not found
- line 2 is `\x1a`, command not found
- line 3 is the IHDR chunk, then the first chunk's length and type, then bytes i control: ` 2>/dev/null;:<<'EOT'`

so line 3 runs some junk word with its error thrown away, then `:<<'EOT'` opens a heredoc, which swallows the tar header, the pdf header and the whole web page until a line that says `EOT`. after that the real script runs, prints the map, and ends with `exit 0` before bash ever sees the binary half.

the junk on line 3 has to be harmless though. a quote, a paren or a backtick in there is a *syntax* error, and those kill the script before it runs. those bytes are the image width, height and the IHDR's crc, so the builder searches image sizes until none of the bytes are in the bad set (`\n ' " ` ( ) < > ; & | # \ $ ! { } [ ] * ? ~`). about 56% of sizes are safe, 1200 x 630 happened to pass on the first try. the length bytes of the first private chunk are on line 3 too, so the builder nudges that chunk's size until those are safe as well.

lines 1 and 2 can't be silenced from inside the file, they run before any byte i control. so the script's first command is `[ -t 2 ] && printf '\033[2A\033[J' >&2`, which moves the cursor up two lines and clears them when you're in a terminal. not real silencing, but you never see them. `bash`, `sh`, `zsh` and `dash` all run it.

### HTML: a page that hides its own wrapper

browsers parse html from byte 0 and never give up, so the png signature and the tar header just turn into text. css hides it (`body{font-size:0}`, then the page sets its own size), and the script removes those text nodes once it runs.

the page ends with `<plaintext>`, a tag from the early 90s that's been deprecated forever and still works everywhere: everything after it is raw text, no tags, no comments, no end. so no byte later in the file, binary or not, can ever be read as markup. the page's script is too big to fit in the first few KB, so it's stored later in the file, inside that raw text, and the tiny loader in the head pulls it back out of `plaintext.textContent` and runs it.

the page then fetches its own bytes and parses them with its own small readers, one per format (png chunks, tar headers, the zip central directory, the pdf xref, the iso directory, the script's lines). `verify.sh` checks that the map the page builds is identical, range for range, to the map the builder wrote down while building.

### ISO: a disk image in the gaps

iso 9660 leaves the first 32 KB of a disc alone (the "system area") and starts its volume descriptors at byte 32768. so a png chunk (`isOv`) starts its data exactly at 32768, with nine sectors in it: the primary descriptor, a joliet descriptor (so the files get real names instead of `POLYGLOT.PY;1`), the terminator, four path tables and two root directories.

iso addresses files by 2048 byte sector, so the builder puts every file on a 2048 boundary, which is also a 512 boundary for tar, and the iso's directory points at those same bytes. so each file is stored once and three archives list it: tar's data block, zip's stored entry and the iso extent are literally the same bytes.

the zip local header for each file has to sit right before the data, and so does the tar header, which looks like a conflict until you notice the tar header ends with a 155 byte `prefix` field that the pax `path=` overrides anyway. so the zip header lives in there, padded with an unknown extra field so it ends exactly at the sector boundary.

hdiutil also wants the whole file to be a whole number of sectors, so the zip comment gets some padding to make the file size a multiple of 2048.

## make your own

at the bottom of the page there's a "make your own" box: pick a picture and some files and it builds you a polyglot of your own, in your browser, nothing gets uploaded. it's a javascript port of the same layout (`MK.build` in the page script). your picture becomes the png face (resized to at most 1600 px, then a few transparent pixels get added to one edge until the IHDR is shell safe), your files go in the zip, the tar and the iso, the pdf is one page with your picture and the list, the shell script prints the list, and the html face is this same viewer, so your file dissects itself too.

i tested it by driving the page from a harness with a 333 x 201 picture and two files: the result (104,448 bytes, nudged to 333 x 203) passes `pngcheck`, `unzip -t`, bsdtar, tarfile, `qpdf --check`, PDFKit, bash and hdiutil, and the file on the mounted disk is byte for byte the one in the zip.

## limits

| | |
|---|---|
| `file` | says "POSIX tar archive", cuz libmagic checks `ustar` at byte 257 before it gets to png. `file -k` lists all three it recognises (png, iso, tar) |
| the shell face | the two "command not found" lines from the png signature always go to stderr. on a terminal the script wipes them, in a pipe or log you'll see them |
| html over `file://` | a page can't read its own bytes from disk, so double clicking the `.html` shows a "serve it or drop it here" box. drag the file onto it and it works. over http it just works |
| html quirks mode | bytes before `<!doctype>` put the browser in quirks mode. the page doesn't rely on anything quirks mode breaks |
| pdf | tested with PDFKit (Preview) and qpdf. readers that count xref offsets from byte 0 instead of from `%PDF-` would have to rebuild the table (most can, but it's not a clean open for them) |
| tar | tested with bsdtar (macOS `tar`) and python's `tarfile`. GNU tar isn't on this machine, so it's untested |
| iso | tested with hdiutil and Finder on macOS. 8.3 names in the plain directory, real names through joliet. Windows untested |
| zip | files are stored, not compressed, so the bytes can be shared with tar and iso |
| sizes | the page markup and the shell script have to fit before byte 32768 (about 4 KB), the page's javascript goes there too if it fits and after the iso if it doesn't (it's 38 KB now, so it's after), the picture has a 16 KB slot, the root directory is one sector (about 40 files max), and everything after the zip's EOCD has to be under 64 KB (it's about 1 KB) |

## files

| file | what |
|---|---|
| `polyglot.py` | the builder. standard library only, one function per format, `--faces` builds any stage, `--map` prints the byte map. the page's javascript (the viewer and the make your own port) is a string inside it |
| `index.html` | the output, and the live site. also a png, a zip, a pdf, a tar, a script and an iso |
| `verify.sh` | runs every format through real readers and checks the claim |
| `BUILDING.md` | build your own, from an empty file to all seven faces, one checkpoint per format |
| `notes.md` | what i measured, what broke, what i got wrong |

the zip, the tar and the iso all contain `polyglot.py`, `verify.sh`, this readme and `BUILDING.md`, so the file carries the program that made it and the guide to making another one.

Ange Albertini's [corkami](https://github.com/corkami) work and his "funky file formats" talk mapped most of these tricks years ago. i read it for the rules and wrote my own builder.
