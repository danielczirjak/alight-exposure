"""Version texts and orders of the four ecosystems (stage-2 spec, "Versions").

`order_key(ecosystem, text)` returns a tuple that sorts like the ecosystem's order, or None
when the text is not a version of that ecosystem. Two texts are the same version exactly when
their keys are equal, so every lookup (releases, scans, yanks, ranges, slot sharing) uses the
key and records keep the text.

Keys of one ecosystem always have the same shape position by position, so any two of them
compare without mixing types.
"""
import re

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
LONGEST = 64                                  # characters of a version, in every ecosystem

_NUMBER = r"(?:0|[1-9][0-9]{0,8})"            # stage 2: at most 9 digits, no leading zero
_PLAIN = re.compile(rf"({_NUMBER})\.({_NUMBER})\.({_NUMBER})")
_IDENT = r"[0-9A-Za-z-]+"
_WREN = re.compile(rf"({_NUMBER})\.({_NUMBER})\.({_NUMBER})"
                   rf"(?:-({_IDENT}(?:\.{_IDENT})*))?(?:\+({_IDENT}(?:\.{_IDENT})*))?")
_HERON = re.compile(rf"(?:({_NUMBER})!)?({_NUMBER}(?:\.{_NUMBER}){{0,4}})"
                    rf"(?:(a|b|rc)({_NUMBER})|\.(post|dev)({_NUMBER}))?")
_CRANE_CHARS = r"[0-9A-Za-z.+~]"
_CRANE = re.compile(rf"(?:({_NUMBER}):)?([0-9]{_CRANE_CHARS}*)(?:-({_CRANE_CHARS}+))?")
_DIGIT_RUN = re.compile(r"[0-9]+")
_RUNS = re.compile(r"([^0-9]*)([0-9]*)")

# heron suffix ranks: .dev < a < b < rc < (none) < .post
_HERON_RANK = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}


def _plain(text):
    found = _PLAIN.fullmatch(text)
    if not found:
        return None
    return tuple(int(part) for part in found.groups())


def _wren(text):
    found = _WREN.fullmatch(text)
    if not found:
        return None
    core = (int(found.group(1)), int(found.group(2)), int(found.group(3)))
    pre = found.group(4)
    if pre is None:
        return (core, 1, ())                  # no pre-release: newer than any pre-release
    identifiers = []
    for identifier in pre.split("."):
        if identifier.isdigit():              # ASCII digits only (the text is ASCII)
            if not re.fullmatch(_NUMBER, identifier):
                return None                   # a numeric identifier must be a number
            identifiers.append((1, int(identifier), ""))   # numeric: newer than alphanumeric
        else:
            identifiers.append((0, 0, identifier))
    # A shorter pre-release that is a prefix of a longer one is older: tuple order does that.
    return (core, 0, tuple(identifiers))


def _heron(text):
    found = _HERON.fullmatch(text)
    if not found:
        return None
    epoch, release, letter, letter_n, dotted, dotted_n = found.groups()
    numbers = [int(part) for part in release.split(".")]
    while numbers and numbers[-1] == 0:       # the shorter one is taken as followed by zeros
        numbers.pop()
    kind = letter or dotted
    number = letter_n if letter else dotted_n
    return (int(epoch or 0), tuple(numbers), _HERON_RANK[kind], int(number or 0))


# crane non-digit characters: "~" < end of a run < letters < "." < "+"
_TILDE, _END, _DOT, _PLUS = -1, 0, 1000, 1001


def _char_weight(char):
    if char == "~":
        return _TILDE
    if char == ".":
        return _DOT
    if char == "+":
        return _PLUS
    return ord(char)                          # letters, compared as strings (ASCII)


_EMPTY_PAIR = ((_END,), 0)                    # an empty non-digit run, then digits 0
_PAIRS = LONGEST + 1                          # a part of at most 64 characters has fewer pairs


def _crane_part(text):
    """Alternating (non-digit run, digit run) pairs, padded with empty pairs to a fixed
    length: a part that ends compares as if followed by empty runs, so "~" (older than the end
    of a run) stays older at every position, after zero runs and against an absent revision,
    and two texts of the same version get equal keys."""
    pairs = []
    for letters, digits in _RUNS.findall(text):
        if not letters and not digits:
            continue
        pairs.append((tuple(_char_weight(c) for c in letters) + (_END,),
                      int(digits) if digits else 0))
    return tuple(pairs) + (_EMPTY_PAIR,) * (_PAIRS - len(pairs))


def _crane(text):
    found = _CRANE.fullmatch(text)
    if not found:
        return None
    for run in _DIGIT_RUN.findall(text):
        if len(run) > 9:
            return None                       # a run of digits is at most 9 digits long
    epoch, upstream, revision = found.groups()
    return (int(epoch or 0), _crane_part(upstream), _crane_part(revision or "0"))


_PARSERS = {"plain": _plain, "wren": _wren, "heron": _heron, "crane": _crane}


def order_key(ecosystem, text):
    """The order key of `text` in `ecosystem`, or None if it is not one of its versions."""
    if not isinstance(text, str) or len(text) > LONGEST or not text.isascii():
        return None
    parser = _PARSERS.get(ecosystem)
    return None if parser is None else parser(text)
