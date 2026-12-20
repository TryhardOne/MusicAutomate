"""File names that cannot be written as UTF-8: stable ids and lossless JSON for them.

    utf8_bytes(text)            # the bytes a path id is hashed from
    json_text(value, **dumps)   # json.dumps(value, ensure_ascii=False, **dumps), safe to write as UTF-8
    json.dump(value, EscapingWriter(fh), ensure_ascii=False, ...)   # the same for json.dump into fh

A str path can hold a lone surrogate (U+D800..U+DFFF) in two ways:
- POSIX: a byte of the file name that is not UTF-8 arrives as U+DC80..U+DCFF
  (surrogateescape; b"kaputt\\xff name.mp3" is "kaputt\\udcff name.mp3");
- Windows (where autocue runs): an NTFS name is any sequence of UTF-16 units, and a lone
  surrogate arrives as exactly that character; the file opens like any other.
str.encode("utf-8") and every text file opened with encoding="utf-8" refuse such a character
(UnicodeEncodeError), and that used to end whole commands (einrichten --pruefen, status,
vorschlag ...).

The helpers leave every text WITHOUT a lone surrogate exactly as before, byte for byte:
ids in the ledger, caches and the fold file, and every line of the caches and the ledger,
stay what they were. Only the characters U+D800..U+DFFF are treated differently:
- utf8_bytes encodes them with "surrogatepass" (three bytes each, which no valid UTF-8 text
  contains): the same name always gives the same bytes, and no other name gives them.
- json_text and EscapingWriter write them as the JSON escape \\udXXX (ASCII); json.loads gives
  the very same character back, and the line is valid UTF-8. A reader that only knows strict
  UTF-8 JSON (MusicAutomate) reads it unchanged.
Limit: two such characters in a row that form a valid UTF-16 pair (a high surrogate
U+D800..U+DBFF followed by a low one) are read back by json.loads as the one character of
that pair. Neither form above produces that: POSIX gives only low surrogates, and Windows
joins every valid pair into one character before Python sees the name.
"""

import json
import re
from typing import Any, TextIO

SURROGATE = re.compile("[\ud800-\udfff]")


def utf8_bytes(text: str) -> bytes:
    """text as UTF-8; a lone surrogate as its three "surrogatepass" bytes instead of an error."""
    return text.encode("utf-8", "surrogatepass")


def json_text(value: Any, **dumps: Any) -> str:
    """json.dumps(value, ensure_ascii=False, **dumps) with every lone surrogate escaped as \\udXXX."""
    return SURROGATE.sub(_escape, json.dumps(value, ensure_ascii=False, **dumps))


class EscapingWriter:
    """A text stream for json.dump(..., ensure_ascii=False): every lone surrogate goes to fh as \\udXXX.

    json.dump writes a JSON string in one piece, so a surrogate never sits at the edge of two writes.
    """

    def __init__(self, fh: TextIO) -> None:
        self._fh = fh

    def write(self, text: str) -> int:
        return self._fh.write(SURROGATE.sub(_escape, text))


def _escape(match: re.Match[str]) -> str:
    return f"\\u{ord(match.group()):04x}"
