"""The public-text rules and the scan that applies them. Standard library only, so a caller can send this
file's source to the host that holds the rules and run it there over the tree being published.

A rules file is one `label<TAB>regex[<TAB>glob,glob]` per line; `#` lines and blank lines are ignored.
A rule matches a file's path or text unless the path matches one of its globs. Every path, UTF-8 text
file and symlink target is also refused a C0 control character other than tab, LF and CR (`controls`).

Each hit in a file's text names its line and the columns of the match, never the matched text: every rule
matches text that must not be public, so the hit is safe to copy into a log or a ticket.

Run as a program, it reads a tar of the published tree on stdin, prints `path[:line]: label` per hit
and then `public-text <sha256 of the tar> <files> <hits>`, and exits 0 when clean, 1 on any hit and
2 when the rules or the tar cannot be read.
"""
from __future__ import annotations

import fnmatch
import hashlib
import io
import os
import re
import sys
import tarfile

RULES_ENV = "PUBLIC_TEXT_RULES"
SUMMARY = "public-text"


class RulesError(ValueError):
    """The public-text rules are missing, unreadable or malformed."""


def load(where: str | None = None) -> list:
    """(label, pattern, allowed globs) per rule of the file `where` (default: `PUBLIC_TEXT_RULES`)."""
    where = (os.environ.get(RULES_ENV, "") if where is None else where).strip()
    if not where:
        raise RulesError(f"{RULES_ENV} is not set; nothing is published without the public-text rules")
    try:
        with open(where, "rb") as f:
            text = f.read().decode("utf-8-sig")
    except OSError as e:
        raise RulesError(f"{RULES_ENV}: cannot read the public-text rules: {e.strerror}") from None
    except UnicodeDecodeError as e:
        raise RulesError(f"{RULES_ENV}: the public-text rules are not UTF-8: {e.reason}") from None
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) not in (2, 3) or not parts[0].strip() or not parts[1]:
            raise RulesError(f"{RULES_ENV} line {number}: not label<TAB>regex[<TAB>globs]")
        try:
            pattern = re.compile(parts[1])
        except re.error as e:
            raise RulesError(f"{RULES_ENV} line {number}: {e}") from None
        allowed = tuple(g.strip() for g in parts[2].split(",") if g.strip()) if len(parts) == 3 else ()
        out.append((parts[0].strip(), pattern, allowed))
    if not out:
        raise RulesError(f"{RULES_ENV}: the public-text rules file holds no rule")
    return out


def hits(path: str, body: str, rules: list) -> list:
    """`path: label (in the path)` for each rule matching `path`, and `path:line: label (columns A-B)` for each
    of its matches in `body`, outside its allowed globs. A..B are the match's first and last columns on that
    line, counted from 1 in characters."""
    out = []
    for label, pattern, allowed in rules:
        if any(fnmatch.fnmatchcase(path, g) for g in allowed):
            continue
        if pattern.search(path):
            out.append(f"{path}: {label} (in the path)")
        for m in pattern.finditer(body):
            start = m.start() - body.rfind(chr(10), 0, m.start())
            out.append(f"{path}:{body.count(chr(10), 0, m.start()) + 1}: {label} "
                       f"(columns {start}-{start + max(len(m.group()), 1) - 1})")
    return out


#: C0 control characters other than tab, LF and CR: published text carries none of them.
CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def controls(path: str, body: str) -> list:
    """`path[:line]: control byte 0xNN` for the first C0 control character (other than tab, LF and
    CR) in `path` and in `body`."""
    out = []
    m = CONTROL.search(path)
    if m:
        out.append(f"{path!r}: control byte 0x{ord(m.group()):02x} (in the path)")
    m = CONTROL.search(body)
    if m:
        out.append(f"{path}:{body.count(chr(10), 0, m.start()) + 1}: control byte 0x{ord(m.group()):02x}")
    return out


def file_hits(path: str, data: bytes, rules: list, link: bool = False) -> list:
    """`hits` for a file whose content is `data` (a symlink's: its target), and `controls` for every
    symlink and for every file that is UTF-8 text; a file that is not UTF-8 is binary."""
    try:
        body, text = data.decode("utf-8"), True
    except UnicodeDecodeError:
        body, text = data.decode("utf-8", "replace"), False
    return hits(path, body, rules) + (controls(path, body) if text or link else [])


def scan_tar(data: bytes, rules: list) -> tuple:
    """(files, hits) over every regular file and symlink of the tar `data`; a symlink's text is its target."""
    files, found = 0, []
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:", encoding="utf-8") as tar:
        for member in tar:
            if member.isreg():
                found += file_hits(member.name, tar.extractfile(member).read(), rules)
            elif member.issym():
                found += file_hits(member.name, member.linkname.encode("utf-8", "surrogateescape"),
                                   rules, link=True)
            else:
                continue
            files += 1
    return files, found


def main() -> int:
    data = sys.stdin.buffer.read()
    try:
        rules = load()
    except RulesError as e:
        print(e, file=sys.stderr)
        return 2
    try:
        files, found = scan_tar(data, rules)
    except (tarfile.TarError, OSError) as e:
        print(f"public-text: cannot read the tree: {e}", file=sys.stderr)
        return 2
    for h in found:
        print(h)
    print(f"{SUMMARY} {hashlib.sha256(data).hexdigest()} {files} {len(found)}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
