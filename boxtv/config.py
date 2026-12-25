"""Load config.toml and fill in defaults."""
import copy
import tomllib
from pathlib import Path

DEFAULTS = {
    "show": {"name": "BOX TV", "max_per_day": 1, "data_dir": "data", "bible": "show_bible.txt",
             "static_day_hour": 20},
    "news": {
        "feeds": [],
        "min_feeds": 1,
        "max_age_hours": 36,
        "blocklist": [],
        "fallback_topics": ["weather", "forecast", "launch", "unveil", "record", "championship", "wins"],
    },
    "llm": {
        "url": "http://127.0.0.1:8080/v1/chat/completions",
        "model": "local",
        "temperature": 0.9,
        "max_tokens": 500,
        "timeout": 600,
        "retries": 3,
    },
    "voice": {
        "zack": "zack",
        "bits": 4,
        "DIAL": {"pitch": 85, "speed": 0.9, "mouth": 0.9, "throat": 0.85, "monotone": True},
        "BLIP": {"pitch": 110, "speed": 1.0, "mouth": 1.0, "throat": 1.0},
        "MOTE": {"pitch": 190, "speed": 1.25, "mouth": 1.1, "throat": 1.2},
        "CRUMB": {"pitch": 135, "speed": 0.85, "mouth": 1.25, "throat": 1.1},
    },
    "video": {"width": 1280, "height": 720, "fps": 24, "crf": 20},
    "output": {"folder": "outbox", "keep_copy": True},
    "alert": {"after_days": 3, "command": ""},
}


def _merge(base, extra):
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load(path):
    path = Path(path).resolve()
    cfg = copy.deepcopy(DEFAULTS)
    with open(path, "rb") as fh:
        _merge(cfg, tomllib.load(fh))
    cfg["root"] = path.parent
    cfg["data"] = (path.parent / cfg["show"]["data_dir"]).resolve()
    cfg["outbox"] = (path.parent / cfg["output"]["folder"]).resolve()
    cfg["bible_path"] = (path.parent / cfg["show"]["bible"]).resolve()
    return cfg
