"""Decode sports feeds before caching, matching names, or building play logs."""
import re

# UTF-8 continuation bytes shown as Latin-1 controls or Windows-1252 punctuation.
_CONT = r"[\x80-\xbf€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]"
# Limit leading bytes to common broken Latin names, punctuation and emoji.
# A broader range can misread valid text such as "É…" as a byte sequence.
_SEQUENCE = re.compile(
    rf"[ÂÃÄÅ]{_CONT}|â{_CONT}{{2}}|ð{_CONT}{{3}}"
)


def _recover(match, *, intermediate=False):
    original = match.group()
    try:
        raw = bytes(ord(c) if ord(c) <= 255 else c.encode("cp1252")[0] for c in original)
        decoded = raw.decode("utf-8")
    except UnicodeError:
        return original
    if decoded == "\ufffd" or (not intermediate and not decoded.isprintable()):
        return original
    return decoded


# Some roster feeds lowercase the misdecoded lead byte inside surnames.
# Require a C1 control so ordinary accented letters remain untouched.
_LOWERED = re.compile(r"[ãäå](?=[\x80-\x9f])")


def repair_text(text):
    if text.isascii():
        return text
    text = _LOWERED.sub(lambda match: match.group().upper(), text)
    # Intermediate characters in double-encoded text can be control bytes.
    # Only accept them when the next pass recovers a printable character.
    first = _SEQUENCE.sub(lambda match: _recover(match, intermediate=True), text)
    if first == text:
        return text
    result = _SEQUENCE.sub(_recover, first)
    if any(not char.isprintable() and char not in text for char in result):
        return _SEQUENCE.sub(_recover, text)
    return result


def _repair_values(value):
    if isinstance(value, str):
        return repair_text(value)
    if isinstance(value, dict):
        for key, item in value.items():
            value[key] = _repair_values(item)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            value[index] = _repair_values(item)
    return value


def feed_json(response):
    response.encoding = "utf-8-sig"
    return _repair_values(response.json())
