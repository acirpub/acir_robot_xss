"""Chinese spoken numbers; punctuation splitting never splits decimal numbers."""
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


def normalize(text):
    text = unicodedata.normalize("NFKC", text).replace("〇", "零").replace("℃", "摄氏度").replace("°C", "摄氏度").replace("−", "-")
    text = re.sub(r"(-?\d+(?:\.\d+)?)%", lambda m: "百分之" + m[1], text)
    text = re.sub(r"(?<!\d)(\d{4})(?=年)", lambda m: "".join(DIGITS[int(x)] for x in m[1]), text)
    text = re.sub(r"(?<![A-Za-z0-9.])(-?)(\d+)\.(\d+)(?![\d.])",
                  lambda m: ("负" if m[1] else "") + integer(m[2]) + "点" + "".join(DIGITS[int(x)] for x in m[3]), text)
    text = re.sub(r"(?<![A-Za-z0-9])(-?)(\d+)(?![A-Za-z0-9])",
                  lambda m: ("负" if m[1] else "") + integer(m[2]), text)
    return text


def segments(text):
    return [s.strip() for s in re.findall(r"[^，。！？；\n]+[，。！？；\n]?", text) if s.strip()]
