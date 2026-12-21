"""A deterministic check that an explanation of a change says what the diff found, and nothing against it.

It does not judge style. A note fails when it does not name the changed element, leaves out the old or new value
of a value change, says the opposite direction ("raised" for a value that went down), uses the wrong verb for the
kind of change (an "added" interlock that was removed), or calls a critical change harmless.
"""

from __future__ import annotations

import re

from .diff import Change
from .expr import const_number, normalize_literal

REMOVE = re.compile(r"remov|delet|no longer|dropp|bypass|taken out|eliminat|without|disabl|lost|missing", re.I)
ADD = re.compile(r"\badd|new\b|introduc|now (?:also )?(?:requires|needs|stops|trips)|extra|additional", re.I)
INVERT = re.compile(r"invert|negat|opposite|revers|normally (?:open|closed)|\bNC\b|\bNO\b|NOT\b", re.I)
UP = re.compile(r"increas|rais|higher|longer|went up|up from|extended|slower", re.I)
DOWN = re.compile(r"decreas|lower|reduc|shorter|went down|down from|faster", re.I)
# the protection acts sooner / later: a sentence must not claim the opposite of what the rules computed
SOONER = re.compile(r"prematur|earlier|sooner|more (?:sensitive|often|easily)|too early|false trips?|nuisance trip", re.I)
LATER = re.compile(
    r"\blater\b|delay|less sensitive|too late|harder to (?:trip|stop)|not (?:trip|stop) in time|fail to (?:trip|stop)", re.I
)
HARMLESS = re.compile(r"harmless|no (?:safety )?impact|safe to ignore|cosmetic|does not matter|no effect", re.I)


def subject(c: Change) -> list[str]:
    """Names one of which the note must mention."""
    last = c.path.rsplit("/", 1)[-1]
    kind, _, name = last.partition(":")
    if kind == "term":
        return [x for x in name.split(",") if x]
    if kind in ("out", "var", "alarm", "timer", "step", "task", "pou", "transition", "param"):
        names = [name.split("#")[0]]
        if kind == "transition":
            names = [x for x in re.split(r"->|\+", name) if x]
        if c.kind == "tag_renamed":
            names = [c.detail.get("old_name", ""), c.detail.get("new_name", "")]
        return names
    return [name]


def _values(text: str) -> set[str]:
    vals: set[str] = set()
    for m in re.finditer(
        r"T#(?:\d+(?:\.\d+)?[a-zA-Z]+)+|%[IQM][XWDB]?\d+(?:\.\d+)?|-?\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds?|min|minutes?)?", text
    ):
        tok = m.group(0).strip()
        unit = re.search(r"(ms|s|sec|seconds?|min|minutes?)$", tok)
        if tok.startswith("%"):
            vals.add(tok.upper())
            continue
        if unit and not tok.startswith("T#"):
            num = tok[: unit.start()].strip()
            u = unit.group(1)
            ms = float(num) * (1 if u == "ms" else 60_000 if u.startswith("min") else 1000)
            vals.add(normalize_literal(f"T#{ms:g}ms"))
            vals.add(normalize_literal(num))
            continue
        vals.add(normalize_literal(tok))
    for m in re.finditer(r"\b(TRUE|FALSE)\b", text, re.IGNORECASE):  # BOOL values (found on the held-out set)
        vals.add(normalize_literal(m.group(1).upper()))
    return vals


def names_ok(c: Change, text: str) -> bool:
    """The note uses the exact name of (one of) the elements the change is about."""
    names = [n for n in subject(c) if n]
    return not names or any(re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", text) for n in names)


def effect_ok(c: Change, text: str) -> str | None:
    """None, or why the note states the opposite of the effect the rules computed."""
    effect = c.detail.get("effect")
    if effect == "later" and SOONER.search(text) and not LATER.search(text):
        return "says the protection acts sooner; the change makes it act later"
    if effect == "earlier" and LATER.search(text) and not SOONER.search(text):
        return "says the protection acts later; the change makes it act sooner"
    return None


def check(c: Change, text: str) -> tuple[bool, str]:
    """(passes, why not)."""
    names = subject(c)
    if not names_ok(c, text):
        return False, f"does not name {names[0]}"
    if c.kind in ("setpoint_changed", "timer_changed", "parameter_changed", "value_changed", "io_remapped"):
        have = _values(text)
        for label, v in (("old", c.before), ("new", c.after)):
            want = v.upper() if v.startswith("%") else normalize_literal(v)
            if want not in have:
                return False, f"leaves out the {label} value {v}"
        a, b = const_number_text(c.before), const_number_text(c.after)
        if a is not None and b is not None and a != b:
            # a sentence may mention both directions ("raised ... so it trips later"); only an exclusive wrong one fails
            up, down = bool(UP.search(text)), bool(DOWN.search(text))
            if b > a and down and not up:
                return False, "says the value went down; it went up"
            if b < a and up and not down:
                return False, "says the value went up; it went down"
    if c.kind.endswith("_removed") and not REMOVE.search(text):
        return False, "does not say it was removed"
    if c.kind.endswith("_added") and not ADD.search(text):
        return False, "does not say it was added"
    if c.kind.endswith("_removed") and ADD.search(text) and not REMOVE.search(text):
        return False, "calls a removal an addition"
    if c.kind == "contact_inverted" and not INVERT.search(text):
        return False, "does not say the contact was inverted"
    why = effect_ok(c, text)
    if why:
        return False, why
    if c.severity in ("critical", "high") and HARMLESS.search(text):
        return False, "calls a high or critical change harmless"
    return True, ""


def const_number_text(v: str) -> float | None:
    from .expr import Const

    return const_number(Const(normalize_literal(v))) if v else None
