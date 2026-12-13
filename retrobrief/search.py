"""Rank retros for a query with BM25, weighting title and tags above the body."""

from __future__ import annotations

import math
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from retrobrief.retro import Retro, read_retro

WORD = re.compile(r"[^\W_]+")  # letters and digits in any script
# Filler words carry no topic. With few retros BM25 can't tell they are common,
# so a chatty prompt used to match unrelated retros on "the", "for", "please"…
STOP_WORDS = frozenset(
    """a about above after again against all also am an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further get great had has have
    having he her here hers hey hi him his how i if in into is it its itself just let lets like make me more most
    my myself need no nor not now of off ok okay on once one only or other our ours out over own please same she
    should so some such tell than thank thanks that the their theirs them then there these they this those through
    to too under until up use using very want was we were what when where which while who whom why will with
    would yes you your yours yourself""".split()
) | {"claude", "code"}  # in a library of Claude Code sessions, almost every retro mentions both
MIN_WORD_LENGTH = 2  # single letters, like the "s" in "let's", carry no topic
TITLE_AND_TAG_WEIGHT = 3
K1, B = 1.5, 0.75


@dataclass(frozen=True)
class Result:
    retro: Retro
    score: float


def _words(text: str) -> list[str]:
    return [w for w in WORD.findall(text.lower()) if len(w) >= MIN_WORD_LENGTH and w not in STOP_WORDS]


def query_terms(query: str) -> set[str]:
    """The distinct words of a query that search scores (filler words removed)."""
    return set(_words(query))


def _document(retro: Retro) -> Counter:
    heading = _words(retro.title + " " + " ".join(retro.tags))
    return Counter(_words(retro.body)) + Counter({w: TITLE_AND_TAG_WEIGHT * n for w, n in Counter(heading).items()})


def load_retros(folder: Path) -> list[Retro]:
    """Read every retro in the folder, skipping (with a warning) files that aren't one."""
    if not folder.is_dir():
        return []
    retros = []
    for path in sorted(folder.glob("*.md")):
        try:
            retros.append(read_retro(path))
        except (OSError, ValueError) as error:
            print(f"retrobrief: skipping {path.name}: {error}", file=sys.stderr)
    return retros


def search(query: str, folder: Path, limit: int = 5) -> list[Result]:
    retros = load_retros(folder)
    terms = query_terms(query)
    if not retros or not terms:
        return []
    docs = [_document(p) for p in retros]
    lengths = [sum(d.values()) for d in docs]
    average = sum(lengths) / len(lengths)
    results = []
    for retro, doc, length in zip(retros, docs, lengths):
        score = 0.0
        for term in terms:
            frequency = doc.get(term, 0)
            if not frequency:
                continue
            containing = sum(1 for d in docs if term in d)
            idf = math.log(1 + (len(docs) - containing + 0.5) / (containing + 0.5))
            score += idf * frequency * (K1 + 1) / (frequency + K1 * (1 - B + B * length / average))
        if score > 0:
            results.append(Result(retro, score))
    return sorted(results, key=lambda r: r.score, reverse=True)[:limit]
