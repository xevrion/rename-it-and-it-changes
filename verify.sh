#!/bin/bash
# check every face of the polyglot with real readers, not by eyeballing bytes.
# usage: ./verify.sh [file] [faces]     defaults: index.html, all seven
# needs: python3, unzip, zipinfo, bsdtar, swift, hdiutil (macOS). optional: pngcheck, qpdf, google chrome.
set -u
cd "$(dirname "$0")"
FILE=${1:-index.html}
FACES=${2:-png,html,zip,pdf,tar,sh,iso}
T=$(mktemp -d)
trap 'hdiutil detach "$T/mnt" >/dev/null 2>&1; pkill -f "http.server 8731" 2>/dev/null; rm -rf "$T"' EXIT
pass=0; fail=0
ok()  { printf '  \033[32mok\033[0m    %s\n' "$*"; pass=$((pass+1)); }
bad() { printf '  \033[31mFAIL\033[0m  %s\n' "$*"; fail=$((fail+1)); }
has() { case ",$FACES," in *",$1,"*) return 0;; esac; return 1; }
check() { local what=$1; shift; if "$@" >"$T/log" 2>&1; then ok "$what"; else bad "$what"; sed 's/^/          /' "$T/log" | head -20; fi; }
sha() { shasum -a 256 "$1" | cut -c1-64; }

for ext in png html zip pdf tar sh iso; do cp "$FILE" "$T/rename-it.$ext"; done
echo "$FILE, $(wc -c <"$FILE" | tr -d ' ') bytes, faces $FACES"

# every file the archives should contain, by sha256, from the copy of polyglot.py next to this script
python3 - "$T" <<'EOF' >"$T/expected.txt"
import hashlib, os, sys, polyglot
for f in polyglot.load_files():
    print(hashlib.sha256(f['body']).hexdigest(), f['zipname'])
EOF

same_files() {  # $1 = a directory that should hold exactly the expected files
  (cd "$1" && find . -type f | sed 's|^\./||' | sort | while read -r f; do echo "$(sha "$f") $f"; done) >"$T/got.txt"
  sort -k2 "$T/expected.txt" | diff - <(sort -k2 "$T/got.txt")
}

echo "png"
if has png; then
  check "file -k finds png among its matches" sh -c "file -k '$T/rename-it.png' | grep -q 'PNG image data'"
  check "sips reads the size" sh -c "sips -g pixelWidth -g pixelHeight '$T/rename-it.png' | grep -q pixelWidth"
  check "python: every crc ok, IDAT inflates to w*h" python3 - "$T/rename-it.png" <<'EOF'
import struct, sys, zlib
b = open(sys.argv[1], 'rb').read()
assert b[:8] == b'\x89PNG\r\n\x1a\n'
p, idat, seen = 8, b'', []
while True:
    n, t = struct.unpack('>I4s', b[p:p + 8])
    assert zlib.crc32(b[p + 4:p + 8 + n]) & 0xffffffff == struct.unpack('>I', b[p + 8 + n:p + 12 + n])[0], t
    if t == b'IHDR': w, h = struct.unpack('>II', b[p + 8:p + 16])
    if t == b'IDAT': idat += b[p + 8:p + 8 + n]
    seen.append(t.decode()); p += 12 + n
    if t == b'IEND': break
assert p == len(b), 'bytes after IEND'
raw = zlib.decompress(idat)
assert len(raw) == h * (w + 1), (len(raw), w, h)
print(w, h, seen)
EOF
  if command -v pngcheck >/dev/null; then check "pngcheck -v" pngcheck -v "$T/rename-it.png"; fi
fi

echo "zip"
if has zip; then
  check "unzip -t" unzip -t "$T/rename-it.zip"
  check "zipinfo" zipinfo "$T/rename-it.zip"
  check "python -m zipfile -t" python3 -m zipfile -t "$T/rename-it.zip"
  mkdir -p "$T/zx" && unzip -q "$T/rename-it.zip" -d "$T/zx"
  check "unzipped files match by sha256" same_files "$T/zx"
fi

echo "pdf"
if has pdf; then
  cat >"$T/pdf.swift" <<'EOF'
import PDFKit
let d = PDFDocument(url: URL(fileURLWithPath: CommandLine.arguments[1]))!
print(d.pageCount)
for i in 0..<d.pageCount { print(d.page(at: i)!.string!.split(separator: "\n").first!) }
EOF
  swiftc -O "$T/pdf.swift" -o "$T/pdfcheck" 2>/dev/null
  check "PDFKit opens it, no repair needed" sh -c "CG_PDF_VERBOSE=1 '$T/pdfcheck' '$T/rename-it.pdf' >'$T/pdf.out' 2>'$T/pdf.err'; cat '$T/pdf.out'; ! grep -qiE 'invalid|missing|repair|unexpected' '$T/pdf.err' && [ \$(head -1 '$T/pdf.out') -gt 1 ]"
  if command -v qpdf >/dev/null; then check "qpdf --check" qpdf --check "$T/rename-it.pdf"; fi
fi

echo "tar"
if has tar; then
  check "bsdtar -tvf, no warnings" sh -c "bsdtar -tvf '$T/rename-it.tar' 2>&1 | tee /dev/stderr | grep -qv 'bsdtar:' && ! bsdtar -tf '$T/rename-it.tar' 2>&1 | grep -q 'bsdtar:'"
  mkdir -p "$T/tx" "$T/px"
  check "bsdtar -xf, exactly the files, no junk" sh -c "cd '$T/tx' && bsdtar -xf ../rename-it.tar 2>&1 && true"
  check "bsdtar files match by sha256" same_files "$T/tx"
  check "python tarfile extracts the same" python3 -c "import tarfile; tarfile.open('$T/rename-it.tar').extractall('$T/px', filter='data')"
  check "tarfile files match by sha256" same_files "$T/px"
fi

echo "sh"
if has sh; then
  bash "$T/rename-it.png" >"$T/sh.out" 2>"$T/sh.err"; code=$?
  check "bash exits 0" test $code -eq 0
  python3 polyglot.py --faces "$FACES" --expect-sh >"$T/sh.want"
  check "stdout is exactly the expected map" diff "$T/sh.want" "$T/sh.out"
  check "stderr is only the two png signature lines" python3 -c "
l = open('$T/sh.err', 'rb').read().rstrip(b'\n').split(b'\n')
assert len(l) == 2 and all(x.endswith(b'command not found') for x in l), l"
fi

echo "html"
if has html; then
  CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
  if [ -x "$CHROME" ]; then
    mkdir -p "$T/www" && cp "$FILE" "$T/www/index.html"
    (cd "$T/www" && python3 -m http.server 8731 >/dev/null 2>&1 &)
    sleep 1
    "$CHROME" --headless=new --disable-gpu --no-sandbox --virtual-time-budget=8000 --dump-dom http://localhost:8731/ 2>/dev/null >"$T/dom.html"
    check "the page script ran" grep -q 'id="marks"' "$T/dom.html"
    python3 polyglot.py --faces "$FACES" --map >"$T/map.want"
    check "the page's own byte map equals the builder's" python3 - "$T/dom.html" "$T/map.want" <<'EOF'
import html, json, re, sys
dom = open(sys.argv[1]).read()
got = json.loads(html.unescape(re.search(r'<pre id="marks"[^>]*>(.*?)</pre>', dom, re.S).group(1)))
want = json.loads(open(sys.argv[2]).read())
got = sorted(map(list, got)); want = sorted(map(list, want))
if got != want:
    gs, ws = set(map(tuple, got)), set(map(tuple, want))
    print('only builder:', sorted(ws - gs)[:12]); print('only page:', sorted(gs - ws)[:12]); sys.exit(1)
print(len(got), 'ranges agree')
EOF
  else
    echo "  skip  no google chrome"
  fi
fi

echo "iso"
if has iso; then
  mkdir -p "$T/mnt"
  check "hdiutil attach -readonly mounts it" hdiutil attach -readonly -nobrowse -mountpoint "$T/mnt" "$T/rename-it.iso"
  mkdir -p "$T/ix/rename-it-and-it-changes" && cp "$T/mnt"/* "$T/ix/rename-it-and-it-changes/" 2>/dev/null
  check "files on the disk match by sha256" same_files "$T/ix"
  hdiutil detach "$T/mnt" >/dev/null 2>&1
fi

echo "one file"
check "all seven copies have the same sha256" sh -c "[ \$(for f in '$T'/rename-it.*; do shasum -a 256 \"\$f\" | cut -c1-64; done | sort -u | wc -l) -eq 1 ]"
python3 polyglot.py --faces "$FACES" -o "$T/rebuild" >/dev/null
check "rebuilding from scratch gives identical bytes" cmp "$FILE" "$T/rebuild"

echo
echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
