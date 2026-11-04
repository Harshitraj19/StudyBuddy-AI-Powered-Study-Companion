# pdf_extraction.py
"""
PDF text extraction + document indexing for StudyBuddy.

* process_pdf(file)  -> cleaned text with "[Page N]" markers (backwards compatible)
* build_context(...)  -> the document context sent to the AI for a question:
    - small/medium documents are sent IN FULL (no more 8 000-character cut-off)
    - very large documents use BM25 retrieval to pick the most relevant chunks
      (plus their neighbours, kept in reading order, with page numbers)
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from collections import Counter, OrderedDict

import PyPDF2

FULL_CONTEXT_CHARS = int(os.getenv("FULL_CONTEXT_CHARS", "400000"))      # ~100k tokens
RETRIEVAL_BUDGET_CHARS = int(os.getenv("RETRIEVAL_BUDGET_CHARS", "120000"))
CHUNK_CHARS = 1800
CHUNK_OVERLAP = 250
PAGE_MARK = re.compile(r"^\[Page (\d+)\]$", re.M)

STOPWORDS = set("""a an the and or but if then else of to in on at for from by with about as into over
after before between under is are was were be been being am do does did doing have has had having it
its this that these those there here what which who whom whose when where why how all any both each few
more most other some such no nor not only own same so than too very can will just should would could
may might must shall i me my we our you your he him his she her they them their explain describe tell
give please define discuss what's""".split())


# ───────────────────────── extraction ─────────────────────────
def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r", "\n")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)           # re-join hyphenated words
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pages(file) -> list[str]:
    reader = PyPDF2.PdfReader(file)
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as e:
            raise ValueError("This PDF is password-protected.") from e
    pages = []
    for page in reader.pages:
        try:
            pages.append(_clean(page.extract_text() or ""))
        except Exception:
            pages.append("")
    return pages


def process_pdf(file) -> str:
    """Return the PDF text with [Page N] markers so answers can cite pages."""
    pages = extract_pages(file)
    out = [f"[Page {i}]\n{p}" for i, p in enumerate(pages, 1) if p.strip()]
    return "\n\n".join(out)


def text_stats(text: str) -> dict:
    pages = PAGE_MARK.findall(text)
    return {
        "characters": len(text),
        "words": len(text.split()),
        "pages": int(pages[-1]) if pages else None,
    }


# ───────────────────────── chunking ─────────────────────────
def _split_pages(text: str):
    """Yield (page_number, page_text). Text without markers is treated as page None."""
    marks = list(PAGE_MARK.finditer(text))
    if not marks:
        yield None, text
        return
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        yield int(m.group(1)), text[m.end():end].strip()


def chunk_text(text: str):
    chunks = []
    for page, body in _split_pages(text):
        if not body:
            continue
        paras = re.split(r"\n\s*\n|\n(?=[A-Z0-9•\-\*])", body)
        buf = ""
        for para in paras:
            para = para.strip()
            if not para:
                continue
            if len(buf) + len(para) + 1 <= CHUNK_CHARS:
                buf = f"{buf}\n{para}" if buf else para
                continue
            if buf:
                chunks.append({"page": page, "text": buf})
                buf = buf[-CHUNK_OVERLAP:] + "\n" + para if CHUNK_OVERLAP else para
            else:
                buf = para
            while len(buf) > CHUNK_CHARS:
                chunks.append({"page": page, "text": buf[:CHUNK_CHARS]})
                buf = buf[CHUNK_CHARS - CHUNK_OVERLAP:]
        if buf.strip():
            chunks.append({"page": page, "text": buf})
    for i, c in enumerate(chunks):
        c["id"] = i
    return chunks


def _tokens(text: str):
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS and len(t) > 1]


class DocumentIndex:
    """BM25 index over document chunks."""

    def __init__(self, text: str):
        self.text = text
        self.chunks = chunk_text(text)
        self.tfs = [Counter(_tokens(c["text"])) for c in self.chunks]
        self.lengths = [sum(tf.values()) for tf in self.tfs]
        self.avg_len = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0
        df = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(self.chunks)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k1=1.5, b=0.75):
        q = _tokens(query)
        scores = []
        for i, tf in enumerate(self.tfs):
            s = 0.0
            for t in q:
                if t in tf:
                    f = tf[t]
                    s += self.idf.get(t, 0) * f * (k1 + 1) / (f + k1 * (1 - b + b * self.lengths[i] / (self.avg_len or 1)))
            scores.append(s)
        return sorted(range(len(scores)), key=lambda i: -scores[i]), scores

    def select(self, query: str, budget: int = RETRIEVAL_BUDGET_CHARS):
        order, scores = self.search(query)
        chosen, used = set(), 0
        # always keep the opening of the document (title / introduction / contents)
        for c in self.chunks[:2]:
            chosen.add(c["id"])
            used += len(c["text"])
        for i in order:
            if scores[i] <= 0 or used >= budget:
                break
            for j in (i, i - 1, i + 1):  # include neighbours for continuity
                if 0 <= j < len(self.chunks) and j not in chosen:
                    size = len(self.chunks[j]["text"])
                    if used + size > budget:
                        continue
                    chosen.add(j)
                    used += size
        parts, last = [], None
        for j in sorted(chosen):
            c = self.chunks[j]
            if last is not None and j != last + 1:
                parts.append("[…]")
            label = f"[Page {c['page']}]" if c["page"] else f"[Excerpt {j + 1}]"
            parts.append(f"{label}\n{c['text']}")
            last = j
        return "\n\n".join(parts)


_CACHE: "OrderedDict[str, DocumentIndex]" = OrderedDict()


def get_index(text: str) -> DocumentIndex:
    key = hashlib.sha1(text.encode("utf-8", "ignore")).hexdigest()
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    idx = DocumentIndex(text)
    _CACHE[key] = idx
    if len(_CACHE) > 8:
        _CACHE.popitem(last=False)
    return idx


def build_context(text: str, question: str) -> tuple[str, str]:
    """Return (context, mode) where mode is 'full' or 'retrieved'."""
    if len(text) <= FULL_CONTEXT_CHARS:
        return text, "full"
    return get_index(text).select(question), "retrieved"


def split_sections(text: str, size: int):
    """Split a long document into ~size-character sections on page/paragraph boundaries."""
    sections, buf = [], ""
    for page, body in _split_pages(text):
        piece = (f"[Page {page}]\n" if page else "") + body
        if len(buf) + len(piece) > size and buf:
            sections.append(buf)
            buf = ""
        while len(piece) > size:
            sections.append(piece[:size])
            piece = piece[size:]
        buf = f"{buf}\n\n{piece}" if buf else piece
    if buf.strip():
        sections.append(buf)
    return sections
