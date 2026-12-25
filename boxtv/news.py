"""Fetch RSS feeds and pick one story the show is allowed to cover."""
import email.utils
import hashlib
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .script import blocked_word, clean_text

STOP = set("a an the of to in on for and or but with at by from as is are was were be been it its this that "
           "after over new says say said will has have had not than into about up out amid".split())


@dataclass
class Story:
    title: str
    summary: str
    link: str
    source: str
    age_hours: float = 0.0
    feeds: int = 1

    @property
    def key(self) -> str:
        return hashlib.sha1(" ".join(sorted(_words(self.title))).encode()).hexdigest()[:16]


def _words(text):
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in STOP and len(w) > 2}


def _first_sentence(text, limit=180):
    text = clean_text(text, 400)
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    sentence = m.group(1) if m else text
    return clean_text(sentence, limit)


def fetch_feed(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "boxtv/0.1 (rss reader)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(2_000_000)
    root = ET.fromstring(data)
    source = (root.findtext("channel/title") or url).strip()
    stories = []
    for item in root.iter("item"):
        title = clean_text(item.findtext("title") or "", 110)
        if len(title) < 12:
            continue
        age = 0.0
        stamp = item.findtext("pubDate")
        if stamp:
            try:
                age = (time.time() - email.utils.parsedate_to_datetime(stamp).timestamp()) / 3600
            except (TypeError, ValueError):
                age = 0.0
        stories.append(Story(title, _first_sentence(item.findtext("description") or ""),
                             (item.findtext("link") or "").strip(), source, age))
    return stories


def blocked(story, blocklist):
    return blocked_word(f"{story.title} {story.summary}", blocklist)


def pick(cfg, seen, log=print, covered=()):
    """Return the best allowed, unseen story, or None."""
    news = cfg["news"]
    covered = [_words(title) for title in covered]
    per_feed = []
    for url in news["feeds"]:
        try:
            per_feed.append(fetch_feed(url))
        except Exception as exc:  # one bad feed must not stop the show
            log(f"feed failed: {url}: {exc}")
    candidates = []
    for i, stories in enumerate(per_feed):
        for rank, story in enumerate(stories[:15]):
            if story.age_hours > news["max_age_hours"] or story.key in seen:
                continue
            mine = _words(story.title)
            if any(len(mine & old) >= 3 for old in covered):
                continue   # the same story from another outlet
            story.feeds = 1 + sum(
                any(len(mine & _words(o.title)) >= 3 for o in other[:25])
                for j, other in enumerate(per_feed) if j != i)
            candidates.append((-story.feeds, rank, story))
    candidates.sort(key=lambda c: (c[0], c[1]))
    allowed = []
    for _, _, story in candidates:
        word = blocked(story, news["blocklist"])
        if word:
            log(f"skipped (filter: {word}): {story.title}")
            continue
        allowed.append(story)
    for story in allowed:
        if story.feeds >= news["min_feeds"]:
            return story
    # Nothing big passed the filter: fall back to a light story (weather, sport, a launch).
    for story in allowed:
        if _words(story.title) & set(news["fallback_topics"]):
            return story
    return None
