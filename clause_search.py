"""Clause indexing and hybrid retrieval for the staff manual."""
import json
import math
import re
from collections import Counter
from pathlib import Path

WORD = re.compile(r"[a-z0-9]+", re.I)
STOP = set("a an the i my me we our you your should could can how what which when where do does did to is it of in on at and for this that with from if as has have was are be".split())
BOUNDARY = re.compile(r"(?<=\s)(?=(?:\d+(?:\.\d+)+|[a-z]\)|\d+\.)\s)|(?<=[.!?])\s+(?=[A-Z])")


def tokens(text):
    return [word for word in WORD.findall(text.lower()) if word not in STOP]


def build(pdf, page_numbers, read_page):
    chapter = ""
    heading = ""
    clauses = []
    for number in page_numbers:
        page = pdf.pages[number - 1]
        raw = page.extract_text() or ""
        body = read_page(number)
        if re.search(r"\.{8,}", body):
            continue
        chapter_marker = re.search(r"CHAPTER\s+\d+\s+[A-Z &/,()-]{4,}", body)
        if chapter_marker:
            chapter = chapter_marker.group().strip()
            heading = ""
        # Use visual line boundaries for headings, but retain normalized page text verbatim.
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        headings = {}
        cursor = 0
        for line in lines:
            match = body.find(line, cursor) if line else -1
            if match < 0:
                continue
            cursor = match + len(line)
            stripped = re.sub(r"^\(?\d+[.)\d]*\s+", "", line)
            if (4 <= len(stripped) <= 100 and stripped.isupper()
                    and re.search(r"[A-Z]{3}", stripped) and not stripped.startswith("CHAPTER")):
                headings[match] = (cursor, stripped)
        boundaries = sorted({0, len(body), *headings, *(end for end, _ in headings.values()),
                             *(m.start() for m in BOUNDARY.finditer(body)
                               if not body[max(0, m.start() - 4):m.start()].endswith(("Rs.", "etc.", "i.e.")))})
        for left, right in zip(boundaries, boundaries[1:]):
            if left in headings:
                heading = headings[left][1]
                continue
            text = body[left:right].strip()
            text = re.sub(r"^(?:\S+ )?IIMA HR Policy Manual \d+\s*", "", text).strip()
            if len(tokens(text)) >= 4 and not text.startswith("CHAPTER"):
                clauses.append({"page": number, "chapter": chapter, "section": heading, "text": text})
    return clauses


def load(path: Path, pdf_path, pdf, page_numbers, read_page, embed, model):
    stat = pdf_path.stat()
    page_numbers = tuple(page_numbers)
    key = [model, stat.st_mtime_ns, stat.st_size, list(page_numbers), 1]
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if cached["key"] == key and cached["clauses"]:
            return cached["clauses"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    clauses = build(pdf, page_numbers, read_page)
    for start in range(0, len(clauses), 48):
        batch = clauses[start:start + 48]
        inputs = ["search_document: " + " ".join((c["chapter"], c["section"], c["text"])) for c in batch]
        for clause, vector in zip(batch, embed(inputs), strict=True):
            clause["vector"] = vector
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps({"key": key, "clauses": clauses}), encoding="utf-8")
    pending.replace(path)
    return clauses


class ClauseSearch:
    def __init__(self, clauses):
        self.clauses = clauses
        self.terms = [Counter(tokens(" ".join((c["section"], c["text"])))) for c in clauses]
        frequency = Counter(term for document in self.terms for term in document)
        self.idf = {term: math.log1p((len(clauses) - count + 0.5) / (count + 0.5))
                    for term, count in frequency.items()}

    def rank(self, query, vector, section=None):
        query_terms = set(tokens(query))
        lexical = [sum(self.idf.get(t, 0) * counts[t] / (counts[t] + 1) for t in query_terms)
                   for counts in self.terms]
        semantic = [sum(a * b for a, b in zip(vector, c["vector"])) for c in self.clauses]
        scores = Counter()
        eligible = [i for i, clause in enumerate(self.clauses)
                    if section is None or section in (clause["section"], clause["chapter"])]
        for values in (lexical, semantic):
            for rank, i in enumerate(sorted(eligible, key=values.__getitem__, reverse=True)[:40]):
                if values[i] > 0:
                    scores[i] += 1 / (60 + rank)
        return [(self.clauses[i], semantic[i], lexical[i]) for i, _ in scores.most_common(10)]
