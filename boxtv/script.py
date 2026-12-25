"""The script format: one instruction per line. Parsing and validation live here."""
import re
from dataclasses import dataclass

CAST = ("DIAL", "BLIP", "MOTE", "CRUMB")
POSES = ("idle", "shrug", "panic", "lean", "point", "proud")
MAX_SPOKEN_CHARS = 150

_SAY = re.compile(r"^(DIAL|BLIP|MOTE|CRUMB)\s*(?:\(\s*([a-zA-Z]+)\s*\))?\s*:\s*(.+)$", re.I)
_TAG = re.compile(r"^\[\s*([A-Za-z0-9. ]+?)\s*\](.*)$")
_LEAD = re.compile(r"^[\s>*\-\d.)`#]+")


@dataclass
class Event:
    kind: str            # say, tv_on, tv_off, tv_text, make, break, pause, glitch, log
    who: str = ""
    pose: str = "idle"
    text: str = ""
    seconds: float = 0.0

    def to_line(self) -> str:
        if self.kind == "say":
            return f"{self.who} ({self.pose}): {self.text}"
        if self.kind == "tv_on":
            return "[TV ON]"
        if self.kind == "tv_off":
            return "[TV OFF]"
        if self.kind == "tv_text":
            return f"[TV] {self.text}"
        if self.kind == "make":
            return f"[MAKE {self.text}]"
        if self.kind == "break":
            return f"[BREAK {self.text}]"
        if self.kind == "pause":
            return f"[PAUSE {self.seconds:g}]"
        if self.kind == "glitch":
            return "[GLITCH]"
        return f"[LOG] {self.text}"


def clean_text(text: str, limit: int = MAX_SPOKEN_CHARS) -> str:
    """Keep plain speakable characters only. Everything from a model or a feed goes through this."""
    text = re.sub(r"<[^>]*>", " ", text)
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2014", ", ").replace("\u2013", ", ")
    text = re.sub(r"[^A-Za-z0-9 .,!?'\"%$:;()\-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -\"")
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "."
    return text


def parse_line(raw: str):
    """Return an Event, or None when the line is not valid script."""
    line = raw.strip()
    if not line:
        return None
    if not line.startswith("["):
        line = _LEAD.sub("", line).replace("**", "")
    m = _SAY.match(line)
    if m:
        pose = (m.group(2) or "idle").lower()
        if pose not in POSES:
            pose = "idle"
        text = clean_text(m.group(3))
        if len(text) < 2:
            return None
        return Event("say", who=m.group(1).upper(), pose=pose, text=text)
    m = _TAG.match(line)
    if not m:
        return None
    tag = m.group(1).upper().split()
    rest = m.group(2).strip()
    if tag == ["TV", "ON"]:
        return Event("tv_on")
    if tag == ["TV", "OFF"]:
        return Event("tv_off")
    if tag == ["GLITCH"]:
        return Event("glitch")
    if tag == ["TV"] and rest:
        return Event("tv_text", text=clean_text(rest, 110))
    if tag == ["LOG"] and rest:
        return Event("log", text=clean_text(rest, 160))
    if tag and tag[0] in ("MAKE", "BREAK") and len(tag) > 1:
        name = clean_text(" ".join(tag[1:4]).lower(), 24)
        return Event(tag[0].lower(), text=name) if name else None
    if tag and tag[0] == "PAUSE":
        try:
            secs = float(tag[1]) if len(tag) > 1 else 1.0
        except ValueError:
            secs = 1.0
        return Event("pause", seconds=max(0.2, min(secs, 4.0)))
    return None


def parse(text: str):
    events = []
    for raw in text.splitlines():
        ev = parse_line(raw)
        if ev:
            events.append(ev)
    return events


def dump(events) -> str:
    return "\n".join(e.to_line() for e in events) + "\n"


def blocked_word(text, blocklist):
    """Return the first blocklist word found in text as a whole word (common endings included)."""
    text = text.lower()
    for word in blocklist:
        if re.search(r"\b" + re.escape(word.lower().strip()) + r"(s|es|d|ed|ing|er|ers|ings)?\b", text):
            return word
    return None
