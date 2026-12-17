"""Normalize spoken numbers and terms before Kokoro converts text into phonemes."""
import re
import unicodedata

DIGITS = "零一二三四五六七八九"


def integer(value):
    if len(value) > 1 and value[0] == "0" or len(value) > 16:
        return "".join(DIGITS[int(x)] for x in value)
    number = int(value)
    if number < 10:
        return DIGITS[number]
    if number >= 10000:
        base, suffix = (100000000, "亿") if number >= 100000000 else (10000, "万")
        high, low = divmod(number, base)
        return integer(str(high)) + suffix + (("零" if low < base // 10 else "") + integer(str(low)) if low else "")
    parts, zero = [], False
    for divisor, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        digit, number = divmod(number, divisor)
        if digit:
            if zero:
                parts.append("零"); zero = False
            if not (digit == 1 and unit == "十" and not parts):
                parts.append(DIGITS[digit])
            parts.append(unit)
        elif parts and number:
            zero = True
    return "".join(parts)


_NUMBER = re.compile(r"(-?)([0-9]+)(?:\.([0-9]+))?([ \t]*(?:%|°C))?")
_HAN = re.compile(r"[\u3400-\u9fff]")
_LATIN = re.compile(r"[a-zA-Z]")
_EN_DIGITS = "zero one two three four five six seven eight nine".split()


def _english_number(digits, fraction):
    from num2words import num2words

    if digits.startswith("0") or len(digits) > 16:
        result = " ".join(_EN_DIGITS[int(c)] for c in digits)
    else:
        result = num2words(int(digits), lang="en").replace(",", "")
    if fraction:
        result += " point " + " ".join(_EN_DIGITS[int(c)] for c in fraction)
    return result


def _number(match, language):
    sign, digits, fraction, unit = match.groups()
    unit = (unit or "").strip()
    text = match.string
    left = text[:match.start()].rstrip()[-1:]
    right = text[match.end():].lstrip()[:1]
    # Neighbouring Chinese words (e.g. 10度) take precedence over Latin names.
    english = language == "en" or (
        language == "auto" and not _HAN.search(left + right) and _LATIN.search(left + right)
    )
    if english:
        value = ("minus " if sign else "") + _english_number(digits, fraction)
        value += {"%": " percent", "°C": " degrees Celsius", "": ""}[unit]
        # Keep attached digits in product names separate from adjacent words.
        if match.start() and _LATIN.match(text[match.start()-1]):
            value = " " + value
        if _LATIN.match(text[match.end():match.end()+1]):
            value += " "
        return value

    if not fraction and len(digits) == 4 and right == "年":
        value = "".join(DIGITS[int(c)] for c in digits)
    else:
        value = integer(digits)
    if fraction:
        value += "点" + "".join(DIGITS[int(c)] for c in fraction)
    value = ("负" if sign else "") + value
    return ("百分之" if unit == "%" else "") + value + ("摄氏度" if unit == "°C" else "")


def abbreviation_pattern(terms):
    if not isinstance(terms, dict) or any(
        not isinstance(key, str) or not re.fullmatch("[A-Za-z][A-Za-z0-9]*", key)
        or not isinstance(value, str) or not value.strip()
        for key, value in terms.items()
    ):
        raise ValueError("abbreviations must map alphanumeric names to nonempty pronunciations")
    if not terms:
        return None
    # ROS2 and ROS 2 use the same entry. Chinese characters are valid boundaries.
    names = [re.sub(r"(?<=[A-Za-z])(?=[0-9])", r"[ \\t]*", key)
             for key in sorted(terms, key=len, reverse=True)]
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(names) + r")(?![A-Za-z0-9])")


def normalize(text, *, language="auto", terms=None, pattern=None):
    text = unicodedata.normalize("NFKC", text).replace("〇", "零").replace("−", "-")
    if terms:
        pattern = pattern or abbreviation_pattern(terms)
        text = pattern.sub(lambda m: terms["".join(m[0].split())], text)
    return _NUMBER.sub(lambda m: _number(m, language), text).replace("°C", "摄氏度")


def segments(text):
    # Split before numeric expansion, keeping decimals and English words intact.
    boundary = r"(?<=[。！？；!?])(?=[^。！？；!?\s])|(?<=[。！？；!?.])\s+|\n+"
    return [s.strip() for s in re.split(boundary, text) if s.strip()]


def kokoro_chunks(text, limit=140):
    """Leave headroom under Kokoro's 510-phoneme cap after numeric expansion."""
    while len(text) > limit:
        # Prefer a clause or word boundary over breaking a Latin word.
        cut = limit
        for index in range(limit, limit // 2, -1):
            if text[index - 1] in " \t\n,，。；;!?" or _HAN.match(text[index - 1]):
                cut = index
                break
        yield text[:cut].strip()
        text = text[cut:].lstrip()
    if text:
        yield text
