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
) | {"claude", "code"} | {  # in a library of Claude Code sessions, almost every retro mentions both
    # Other forms of filler verbs. Listed here because the check runs before stemming:
    # after it, real words like "theme" and "notes" would look like "them" and "not".
    "uses", "used", "wants", "wanted", "needs", "needed", "gets", "getting", "got", "makes", "making", "made",
    "likes", "liked", "tells", "told",
}
MIN_WORD_LENGTH = 2  # single letters, like the "s" in "let's", carry no topic
MIN_STEM_LENGTH = 3  # never cut a word shorter than this, so "bus" and "red" stay whole
TITLE_AND_TAG_WEIGHT = 3
K1, B = 1.5, 0.75


@dataclass(frozen=True)
class Result:
    retro: Retro
    score: float  # BM25: ranks retros for one query, but grows with the size of the library
    strength: float  # score as a share of the best score any retro could get for the query, 0 to 1


def _undouble(word: str) -> str:
    """'runn' -> 'run', 'stopp' -> 'stop'; keeps 'add', 'fall', 'pass' and 'buzz'."""
    doubled = len(word) > MIN_STEM_LENGTH and word[-1] == word[-2] and word[-1] not in "lsz"
    return word[:-1] if doubled else word


def stem(word: str) -> str:
    """Cut plain English endings, so "fails", "failed" and "failing" all match "fail".

    A few rules, not a full stemmer: it only has to turn forms of one word into the same
    string, in retros and prompts alike. The result need not be a real word ("merg", "cach").
    """
    if len(word) > 4 and word.endswith(("ies", "ied")):
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith(("ss", "is")) and len(word) - 1 >= MIN_STEM_LENGTH:
        word = word[:-1]
    if word.endswith("ing") and len(word) - 3 >= MIN_STEM_LENGTH:
        word = _undouble(word[:-3])
    elif word.endswith("ed") and not word.endswith("eed") and len(word) - 2 >= MIN_STEM_LENGTH:
        word = _undouble(word[:-2])
    if word.endswith("e") and len(word) > MIN_STEM_LENGTH:
        word = word[:-1]
    return word


def _words(text: str) -> list[str]:
    return [stem(w) for w in WORD.findall(text.lower()) if len(w) >= MIN_WORD_LENGTH and w not in STOP_WORDS]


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
    idf = {}
    for term in terms:
        containing = sum(1 for d in docs if term in d)
        if containing:
            idf[term] = math.log(1 + (len(docs) - containing + 0.5) / (containing + 0.5))
    if not idf:
        return []
    # BM25 gives one term at most idf * (K1 + 1), so this is the best score any retro could
    # get. A prompt word no retro contains still counts against every match, but at the
    # library's average word weight: its own idf would be the largest possible, and grow with
    # the library, so matches would fade as retros were added.
    average_idf = sum(idf.values()) / len(idf)
    best_possible = (sum(idf.values()) + average_idf * (len(terms) - len(idf))) * (K1 + 1)
    results = []
    for retro, doc, length in zip(retros, docs, lengths):
        score = 0.0
        for term in terms:
            frequency = doc.get(term, 0)
            if frequency:  # a word in this retro is in the library, so it has an idf
                score += idf[term] * frequency * (K1 + 1) / (frequency + K1 * (1 - B + B * length / average))
        if score > 0:
            results.append(Result(retro, score, score / best_possible))
    return sorted(results, key=lambda r: r.score, reverse=True)[:limit]
