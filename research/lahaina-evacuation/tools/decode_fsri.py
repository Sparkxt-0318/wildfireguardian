"""Extract text of the FSRI Lahaina timeline PDF page by page. Many runs use a font whose glyph codes are the ASCII
codes minus 29; each line is scored as-is and shifted back by 29, and the reading with more common English words is
kept. Output: one file with '=== PDF PAGE n ===' markers (PDF page index, not the printed page number)."""
import re
import sys
import pypdf

WORDS = set("the and of to in at on was were a by for from with road street highway fire lahaina is that as it pm am "
            "front lahainaluna honoapiilani bypass line lines power blocked closed traffic". split())

def shift(s):
    return "".join(chr(ord(c) + 29) if 3 <= ord(c) <= 0x5D else c for c in s)

def score(s):
    return sum(w.lower() in WORDS for w in re.findall(r"[A-Za-z]+", s))

r = pypdf.PdfReader(sys.argv[1])
with open(sys.argv[2], "w") as f:
    for i, p in enumerate(r.pages, 1):
        t = p.extract_text() or ""
        out = []
        for line in t.split("\n"):
            sh = shift(line)
            out.append(sh if score(sh) > score(line) else line)
        f.write("=== PDF PAGE %d ===\n" % i + "\n".join(out) + "\n")
