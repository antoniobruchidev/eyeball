"""Which language is a spoken piece in? A built-in stopword scorer.

The phone hands each piece's `language` to the device text-to-speech.
No dependency: each language has a set of common function words, chosen to
be distinctive (words that several of these languages share are left out),
and a text belongs to the language with the most hits. Pure and
deterministic.
"""
from __future__ import annotations

import re
from collections import Counter

LANGUAGES = ("en", "it", "es", "fr", "de", "pt")

_WORDS = re.compile(r"\w+")

_STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(
        "the of and to in is it that was for on are with as this be at have from or "
        "an by not but what all were we when your can there their will would which "
        "them been has had its my you i do does now".split()
    ),
    "it": frozenset(
        "il lo gli del della dei delle nel nella che non per una sono ho ha hai "
        "abbiamo hanno adesso tutti tutto anche come più ma se mi ti ci questo "
        "questa poi fatto stato è perché quando però ancora sempre già cosa "
        "dopo prima molto sul con i".split()
    ),
    "es": frozenset(
        "el los las del que y es en un una por con para como pero más este esta "
        "esto ya muy hay he ha han sido está están ahora todas todos también "
        "porque cuando donde sin sobre entre al se su lo si".split()
    ),
    "fr": frozenset(
        "le les des du et est un une que qui dans pour pas sur au aux avec ce "
        "cette ces je tu il nous vous ils sont ont j ai suis très mais ou où "
        "maintenant tous aussi comme plus fait été être avoir".split()
    ),
    "de": frozenset(
        "der die das den dem des und ist ein eine einen nicht ich du er sie es "
        "wir ihr mit für auf von zu im am auch aber wie wenn jetzt alle habe "
        "hat haben wird sind war noch nur schon dass oder".split()
    ),
    "pt": frozenset(
        "o os as um uma uns do dos da das no nos na nas que não para por com "
        "mais mas como eu você ele ela nós eles são está estão foi tem têm "
        "agora todos todas também porque quando já muito ao à é e".split()
    ),
}

# A word listed in two languages helps neither; drop it from both.
_SHARED = {w for w, n in Counter(w for s in _STOPWORDS.values() for w in s).items() if n > 1}
_STOPWORDS = {lang: frozenset(words - _SHARED) for lang, words in _STOPWORDS.items()}


def detect(text: str) -> str | None:
    """The language of `text`, or None when it is too short or too close to call."""
    tokens = _WORDS.findall(text.lower())
    scores = sorted(
        ((sum(t in words for t in tokens), lang) for lang, words in _STOPWORDS.items()),
        key=lambda s: (-s[0], LANGUAGES.index(s[1])),
    )
    best, runner_up = scores[0][0], scores[1][0]
    if best >= 2 and best > runner_up:
        return scores[0][1]
    return None


def tag(segments: list[dict]) -> list[dict]:
    """Set `language` on each speak segment; pieces too short to tell take the
    reply's dominant language. Adds no key at all when nothing was detected."""
    found = [detect(s["text"]) if s["kind"] == "speak" else None for s in segments]
    seen = [lang for lang in found if lang]
    if not seen:
        return segments
    counts = Counter(seen)
    dominant = max(counts, key=lambda lang: (counts[lang], -seen.index(lang)))
    for seg, lang in zip(segments, found):
        if seg["kind"] == "speak":
            seg["language"] = lang or dominant
    return segments
