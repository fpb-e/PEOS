"""Retrieve the shared FULL instruction when building a host conversation.
Load before supplying the first utterance, even on a fresh runtime.
Does not submit a message, call receive, or claim host installation.
"""
from pathlib import Path


HEADING = "## 完全版の常設指示（本体・分体共通）"


def standing(root):
    root = Path(root)
    public = root / "public" if (root / "public").is_dir() else root
    def rule(path):
        lines = path.read_text(encoding="utf-8").splitlines()
        if lines.count(HEADING) != 1:
            raise ValueError("missing or ambiguous FULL instructions")
        section = lines[lines.index(HEADING) + 1:]
        if (len(section) < 2 or section[0] or not section[1].strip()
                or lines.count(section[1]) != 1):
            raise ValueError("malformed FULL instruction")
        return section[1]
    value = rule(public / "AGENTS.md")
    if rule(root / "AGENTS.md") != value or rule(public / "REINJECT_FIRST.txt") != value:
        raise ValueError("different FULL instructions")
    return value


def attach(root, instructions, *, full):
    if not full:
        return instructions
    value = standing(root)
    return instructions if value in instructions.splitlines() else (instructions.rstrip() + "\n" + value).lstrip("\n")
