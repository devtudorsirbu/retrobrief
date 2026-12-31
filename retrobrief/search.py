"""Find retros by the words they share with a query or a prompt.

search() answers a query the person typed: BM25, weighting title and tags above the body.
match_prompt() finds the retros worth offering for a prompt, which needs more care, because
nobody asked for those results.
"""

from __future__ import annotations

import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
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
    "likes", "liked", "tells", "told", "gave", "given", "went", "gone", "goes", "came", "took", "taken", "said", "kept",
} | frozenset(  # what is left of "doesn't" and "we've", then words that only join or shade others
    """ain aren couldn didn doesn don hadn hasn haven isn mustn shouldn wasn weren won wouldn ll re ve cant didnt doesnt
    dont isnt wont almost along although always among anybody anyone anyway anywhere around basically besides
    certainly definitely despite either else etc everybody everyone everywhere except gonna gotta hardly hello hence
    however least might must nearly neither nobody none obviously often otherwise ought per perhaps probably rather
    shall simply somebody somehow someone sometimes somewhere sorry though thus toward towards unless upon usually
    via wanna whatever whenever whereas wherever whether whichever whose within without""".split()
)
# Words people type about any task. They still help to rank retros, but a match needs at least one
# other word: "please fix it" used to bring in any retro that contained "fix".
EVERYDAY_WORDS = frozenset(
    """able actually add agent ahead already another answer anything app apply approve ask back bad begin best better
    big bit branch break bring bug build call case catch cause change check clean clear close come command commit
    complete confirm continue copy correct create current cut date day deal decide default delete deploy detail
    different doc document done double draft easy edit end enough error even ever every everything exact example
    expect explain extra fail far fast feature file fill final find fine finish first fix flow follow found full
    function give go going good guess handle happen happy hard help hide hold idea implement important improve
    include info install instead issue item job keep kind know large last late later latest leave left less level
    line link list little live local long look lot main many maybe mean mention merge message mind minute miss mode
    moment morning move much name near never new next nice night note nothing number old open option order original
    part pass past people perfect person pick piece place plan point possible problem project prompt proper pull push
    put question quick quite read ready real really reason recent remove rename repo replace reply report request
    rest result review rewrite right run safe save say screen script second see seem send separate session set setup
    ship short show side similar simple since single size small something soon sort sound split start state
    status stay step stick still stop stuff sure swap switch take talk task test thing think three time tiny today
    together tomorrow top total touch track true try turn two type understand undo update user version view wait way
    week well whole wire wonder word work worry write wrong yeah yep yesterday yet""".split()
)
EVERYDAY_WEIGHT = 0.5  # how much an everyday word counts in a prompt, next to 1 for a topic word
# In a library this big, a word found in this share of the retros names the project, not a topic
# ("worktree", "migration" in a repo that uses them every day), so it counts as an everyday word.
COMMON_MIN_RETROS, COMMON_SHARE = 20, 0.3
BODY_CREDIT = 0.7  # what a prompt word found only in a retro's body is worth, next to 1 for its title and tags
LINE_STRENGTH = 0.2  # how much of the prompt's best part a line must cover to be quoted in an offer
# A long prompt is matched in parts of about this many different words, and its best part counts.
# As a whole, every sentence about something else would count against a match.
PART_WORDS = 16
MAX_PARTS = 40  # for a huge paste, match only this many parts from its start and end
# Lines of a pasted stack trace name files and libraries, not the problem.
STACK_FRAME = re.compile(r"^\s*(?:at\s\S.*:\d+|File \".+\", line \d+).*$", re.MULTILINE)
# "SETUP.md" and "CHANGES.md" have nothing in common.
FILE_ENDING = re.compile(
    r"(?<=\w)\.(?:mdx?|txt|json|ya?ml|toml|[jt]sx?|mjs|py|rb|go|rs|sh|html?|s?css|sql|png|jpe?g|svg|csv|log)\b",
    re.IGNORECASE,
)
SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+|\n+")
LIST_MARK = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+")
MIN_WORD_LENGTH = 2  # single letters, like the "s" in "let's", carry no topic
NOUNS_IN_ING = frozenset({"building", "listing", "meeting", "setting"})  # not a form of "build", "list"…
MIN_STEM_LENGTH = 3  # never cut a word shorter than this, so "bus" and "red" stay whole
TITLE_AND_TAG_WEIGHT = 3
K1, B = 1.5, 0.75


@dataclass(frozen=True)
class Result:
    retro: Retro
    score: float  # BM25: ranks retros for one query, but grows with the size of the library


@dataclass(frozen=True)
class Match:
    retro: Retro
    strength: float  # how much of the prompt's best part the retro covers, 0 to 1, rare words counting more
    words: dict[str, float] = field(default_factory=dict)  # the words of that part, and how much each counts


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
    if word in NOUNS_IN_ING:
        return word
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


EVERYDAY_STEMS = frozenset(stem(word) for word in EVERYDAY_WORDS)


def _heading(retro: Retro) -> list[str]:
    return _words(retro.title + " " + " ".join(retro.tags))


def _document(retro: Retro) -> Counter:
    heading = _heading(retro)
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


def _rarity(terms: set[str], docs: list[Counter]) -> dict[str, float]:
    """BM25's idf: how rare each word is among the retros. Leaves out words no retro contains."""
    idf = {}
    for term in terms:
        containing = sum(1 for d in docs if term in d)
        if containing:
            idf[term] = math.log(1 + (len(docs) - containing + 0.5) / (containing + 0.5))
    return idf


def _emphasis(frequency: int, length: int, average: float) -> float:
    """BM25's word count: more mentions count more, but less and less, and less so in a long retro."""
    return frequency * (K1 + 1) / (frequency + K1 * (1 - B + B * length / average))


def search(query: str, folder: Path, limit: int = 5) -> list[Result]:
    retros = load_retros(folder)
    if not retros:
        return []
    docs = [_document(p) for p in retros]
    lengths = [sum(d.values()) for d in docs]
    average = sum(lengths) / len(lengths)
    idf = _rarity(query_terms(query), docs)
    results = []
    for retro, doc, length in zip(retros, docs, lengths):
        score = 0.0
        for term, rarity in idf.items():
            frequency = doc.get(term, 0)
            if frequency:
                score += rarity * _emphasis(frequency, length, average)
        if score > 0:
            results.append(Result(retro, score))
    return sorted(results, key=lambda r: r.score, reverse=True)[:limit]


def prompt_parts(prompt: str) -> list[set[str]]:
    """Split a prompt into parts of whole sentences, each the set of its search words, about PART_WORDS of them."""
    parts: list[set[str]] = []
    part: set[str] = set()
    for sentence in SENTENCE_END.split(FILE_ENDING.sub("", STACK_FRAME.sub("", prompt))):
        words = _words(sentence)
        for start in range(0, len(words), PART_WORDS):  # a very long sentence is cut into pieces
            piece = set(words[start:start + PART_WORDS])
            if part and len(part | piece) > PART_WORDS:
                parts.append(part)
                part = set()
            part = part | piece
    if part:
        parts.append(part)
    return parts if len(parts) <= MAX_PARTS else parts[: MAX_PARTS // 2] + parts[-(MAX_PARTS // 2):]


def common_words(docs: list[Counter]) -> set[str]:
    """Words in at least COMMON_SHARE of the retros, once there are COMMON_MIN_RETROS of them."""
    if len(docs) < COMMON_MIN_RETROS:
        return set()
    containing = Counter(word for doc in docs for word in doc)
    return {word for word, count in containing.items() if count >= COMMON_SHARE * len(docs)}


def match_prompt(prompt: str, folder: Path) -> list[Match]:
    """Retros that share a topic word with the prompt, best first, each judged on the prompt's best part for it.

    How often a retro uses a word is left out of the strength, which decides if it fits at all: it
    would favour a project's everyday nouns, which a retro repeats, over the error message it
    quotes once. It does decide the order, with BM25. Many retros can mention the checkout page,
    and the one about the checkout page must be among the few that are offered. The order weighs
    two things evenly: how much a retro shares with one part, and what share of that part it is. By
    share alone, "then the demo page" beats a longer part that names the very branch a retro is about.
    By amount alone, a few chance words in a long part beat the one line that says what the task is.
    """
    parts = prompt_parts(prompt)
    retros = load_retros(folder) if parts else []
    docs = [_document(retro) for retro in retros]
    headings = [set(_heading(retro)) for retro in retros]
    everyday = EVERYDAY_STEMS | common_words(docs)
    idf = _rarity(set().union(*parts), docs)
    lengths = [sum(doc.values()) for doc in docs]
    average_length = sum(lengths) / len(lengths) if lengths else 0.0
    strength: dict[int, float] = {}
    rank: dict[int, tuple[float, dict[str, float]]] = {}  # and the words of the part it comes from
    for words in parts:
        known = [idf[word] for word in words if word in idf]
        if not known:
            continue
        # A word no retro contains still counts against every match, but at the average rarity:
        # its own would be the largest possible, and grow with the library, so matches would
        # fade as retros were added.
        average = sum(known) / len(known)
        weights = {w: idf.get(w, average) * (EVERYDAY_WEIGHT if w in everyday else 1.0) for w in words}
        whole = sum(weights.values())
        # In the order, an everyday word counts at most half as much as any topic word. "Better" is rare
        # in retros, and would lift one that says "better" over the one about the topic.
        limit = EVERYDAY_WEIGHT * min((weights[w] for w in words if w in idf and w not in everyday), default=0.0)
        for index, (retro, doc, heading) in enumerate(zip(retros, docs, headings)):
            shared = {word for word in words if word in doc}
            if shared <= everyday:
                continue
            covered = sum(weights[word] * (1.0 if word in heading else BODY_CREDIT) for word in shared)
            strength[index] = max(strength.get(index, 0.0), covered / whole)
            score = sum((min(weights[word], limit) if word in everyday else weights[word])
                        * _emphasis(doc[word], lengths[index], average_length) for word in shared) / math.sqrt(whole)
            if index not in rank or score > rank[index][0]:
                rank[index] = score, weights
    order = sorted(rank, key=lambda index: rank[index][0], reverse=True)
    return [Match(retros[index], strength[index], rank[index][1]) for index in order]


def best_line(match: Match, shown: str, limit: int) -> str:
    """The line of the retro that fits the prompt best, or "" if none says more about it than the text already shown.

    A line needs two words of the prompt, one of which isn't shown yet and isn't an everyday word: with only one in
    common, most lines are about something else. In a line over the limit, the first sentences go if the rest fits
    as well, so that the part that fits isn't cut off.
    """
    def fit(text: str) -> float:
        return sum(match.words.get(word, 0.0) for word in set(_words(text)))

    known = EVERYDAY_STEMS | set(_words(shown))
    best, best_fit = "", LINE_STRENGTH * sum(match.words.values())
    for raw in match.retro.body.splitlines():
        line = LIST_MARK.sub("", raw).strip()
        shared = set(_words(line)) & match.words.keys()
        if not line.startswith("#") and len(shared) > 1 and shared - known and fit(line) > best_fit:
            best, best_fit = line, fit(line)
    while len(best) > limit:
        rest = SENTENCE_END.split(best, maxsplit=1)[1:]
        if not rest or fit(rest[0]) < best_fit:
            break
        best = rest[0]
    return best
