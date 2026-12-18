"""Turn a saved contract page into plain text for arm (b).

    .venv/bin/python -I experiments/real_text.py data/real/<slug>

Reads source.htm in that folder and writes contract.txt beside it. Standard library only.
The page is treated as data: nothing in it is executed, and scripts and styles are dropped.
Table rows become one line each with " | " between cells, so fee tables stay readable.
"""
import html.parser
import os
import re
import sys


class _Text(html.parser.HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "hr", "center", "blockquote"}
    SKIP = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def to_text(raw: bytes) -> str:
    try:
        src = raw.decode("utf-8")
    except UnicodeDecodeError:
        src = raw.decode("cp1252", errors="replace")
    if "<" not in src[:2000] or re.search(r"<(html|body|p|div|table|pre)\b", src, flags=re.I) is None:
        text = src                      # already plain text
    else:
        p = _Text()
        p.feed(src)
        text = "".join(p.out)
    text = text.replace("\xa0", " ").replace("\r", "")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    lines = [re.sub(r"^\| ", "", ln) for ln in lines]
    out, blank = [], 0
    for ln in lines:
        if ln:
            out.append(ln)
            blank = 0
        elif blank == 0 and out:
            out.append("")
            blank = 1
    return "\n".join(out).strip() + "\n"


def pdf_to_text(path: str) -> str:
    import pypdf  # installed in .venv; only needed for PDF sources
    reader = pypdf.PdfReader(path)
    pages = [(page.extract_text() or "") for page in reader.pages]
    text = "\n\n".join(pages).replace("\xa0", " ")
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


if __name__ == "__main__":
    folder = sys.argv[1]
    if os.path.exists(os.path.join(folder, "source.pdf")):
        text = pdf_to_text(os.path.join(folder, "source.pdf"))
    else:
        with open(os.path.join(folder, "source.htm"), "rb") as f:
            text = to_text(f.read())
    with open(os.path.join(folder, "contract.txt"), "w") as f:
        f.write(text)
    print("%s: %d words" % (folder, len(text.split())))
