"""English phonemes for Kokoro's Chinese pipeline, without a second voice model."""
import re
from types import SimpleNamespace


# Keep ordinary words together for eSpeak's contextual pronunciation.
_SPELLED = re.compile(r"\b[A-Z](?: +[A-Z])+\b")


class EnglishPhonemes:
    def __init__(self, accent):
        from misaki.espeak import EspeakFallback
        self._backend = EspeakFallback(british=accent == "gb")

    def _phonemes(self, text):
        phones, _ = self._backend(SimpleNamespace(text=text))
        if not phones:
            raise ValueError("English phonemizer returned no phonemes")
        return phones

    def __call__(self, text):
        parts = []
        start = 0
        for match in _SPELLED.finditer(text):
            phrase = text[start:match.start()].strip()
            if phrase:
                parts.append(self._phonemes(phrase))
            # eSpeak reads standalone A as the article /ə/ in some contexts.
            for letter in match.group().split():
                parts.append("ˈA" if letter == "A" else self._phonemes(letter))
            start = match.end()
        tail = text[start:].strip()
        if tail:
            parts.append(self._phonemes(tail))
        return " ".join(parts)
