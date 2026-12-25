"""One run of the show: pick a story, write it, voice it, draw it, drop it in the outbox.

Meant to be started by cron or a systemd timer. Each run starts fresh, does at
most one episode, and exits. A lock file stops two runs overlapping.

Every run that tries to make an episode adds one line to data/history.jsonl, so
the experiment can be measured afterwards with `python -m boxtv --stats`.
"""
import argparse
import datetime
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter

from . import config, llm, news, render, script, voice, writer


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def load_state(path):
    state = {"episode": 0, "seen": [], "titles": [], "day": "", "today": 0,
             "started": "", "last_episode_day": "", "alerted": False, "formats": []}
    if path.exists():
        state.update(json.loads(path.read_text()))
    return state


def save_state(path, state):
    state["seen"] = state["seen"][-500:]
    state["titles"] = state["titles"][-60:]
    state["formats"] = state["formats"][-10:]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(path)


def read_theories(path):
    if not path.exists():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def record(data, result, detail="", episode=None):
    """Append one line to the run history."""
    entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "result": result}
    if detail:
        entry["detail"] = detail[:300]
    if episode is not None:
        entry["episode"] = episode
    with open(data / "history.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def days_between(a, b):
    return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days


def check_alert(cfg, state, state_path, today):
    """Warn once when too many days have passed with no new episode."""
    alert = cfg["alert"]
    since = state["last_episode_day"] or state["started"]
    if not alert["after_days"] or not since or state["alerted"]:
        return
    quiet = days_between(since, today)
    if quiet < alert["after_days"]:
        return
    message = (f"{cfg['show']['name']}: no new episode for {quiet} days "
               f"(last was episode {state['episode']} on {since}). "
               f"See {cfg['data'] / 'history.jsonl'} for what each run did.")
    log(f"ALERT: {message}")
    if alert["command"]:
        try:
            subprocess.run(alert["command"], shell=True, input=message, text=True, timeout=60,
                           env={**os.environ, "BOXTV_ALERT": message})
        except (OSError, subprocess.SubprocessError) as exc:
            log(f"alert command failed: {exc}")
    state["alerted"] = True
    save_state(state_path, state)


def deliver(cfg, video_path, meta, stem):
    """Put the video and its description file in the outbox, each appearing in a single step."""
    outbox = cfg["outbox"]
    outbox.mkdir(parents=True, exist_ok=True)
    info_tmp = outbox / f".{stem}.json.part"
    info_tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    info_tmp.replace(outbox / f"{stem}.json")          # the description lands first...
    video_tmp = outbox / f".{stem}.mp4.part"
    shutil.copyfile(video_path, video_tmp)
    video_tmp.replace(outbox / f"{stem}.mp4")           # ...then the video, under its final name
    if not cfg["output"]["keep_copy"]:
        video_path.unlink(missing_ok=True)
    return outbox / f"{stem}.mp4"


def stats(cfg):
    """Print a summary of the experiment so far."""
    data = cfg["data"]
    state = load_state(data / "state.json")
    path = data / "history.jsonl"
    if not path.exists():
        print("No runs recorded yet.")
        return 0
    runs = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    counts = Counter(r["result"] for r in runs)
    days = sorted({r["time"][:10] for r in runs if r["result"] == "episode"})
    today = datetime.date.today().isoformat()
    first = state["started"] or runs[0]["time"][:10]
    longest_gap = max((days_between(a, b) - 1 for a, b in zip(days, days[1:])), default=0)
    streak = best = 0
    previous = None
    for day in days:
        streak = streak + 1 if previous and days_between(previous, day) == 1 else 1
        best = max(best, streak)
        previous = day
    if not days or days_between(days[-1], today) > 1:
        streak = 0
    print(f"{cfg['show']['name']}: running since {first} ({days_between(first, today) + 1} days)")
    print(f"episodes made:        {state['episode']}")
    print(f"days with an episode: {len(days)}")
    print(f"current streak:       {streak} days in a row")
    print(f"longest streak:       {best} days in a row")
    print(f"longest gap:          {longest_gap} days with no episode")
    print(f"last episode:         {state['last_episode_day'] or 'none yet'}")
    print("what the runs did:")
    for result, n in counts.most_common():
        print(f"  {result:<14} {n}")
    failures = [r for r in runs if r["result"] not in ("episode", "no_story")][-5:]
    if failures:
        print("most recent problems:")
        for r in failures:
            print(f"  {r['time']}  {r['result']}: {r.get('detail', '')}")
    return 0


def run(args):
    cfg = config.load(args.config)
    data = cfg["data"]
    data.mkdir(parents=True, exist_ok=True)
    if args.stats:
        return stats(cfg)

    lock = open(data / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another run is still working; exiting")
        return 0

    state_path = data / "state.json"
    log_path = data / "theory_log.txt"
    state = load_state(state_path)
    today = datetime.date.today().isoformat()
    test_run = bool(args.script or args.dry_run)       # test runs are kept out of the experiment's records
    if not state["started"] and not test_run:
        state["started"] = today
        save_state(state_path, state)
    if state["day"] != today:
        state["day"], state["today"] = today, 0
    if state["today"] >= cfg["show"]["max_per_day"] and not args.force:
        log("daily episode limit reached; nothing to do")
        return 0

    def fail(result, detail, code=1):
        log(f"no episode ({result}): {detail}")
        if not test_run:
            record(data, result, detail)
            check_alert(cfg, state, state_path, today)
        return code

    # 1. the story, or an existing script to re-render
    events = None
    static_day = False
    theories = read_theories(log_path)
    if args.script:
        events = script.parse(open(args.script, encoding="utf-8").read())
        headline = next((e.text for e in events if e.kind == "tv_text"), "rerun")
        story = news.Story(headline, "", "", "script file")
    elif args.headline and args.format != "static":
        story = news.Story(script.clean_text(args.headline, 110), script.clean_text(args.summary or "", 180),
                           "", "manual")
    elif args.format == "static":
        static_day = True
        story = news.Story("No signal", "", "", "static day")
    else:
        story = news.pick(cfg, set(state["seen"]), log, state["titles"])
        if story is None:
            # Late in the day with nothing usable: the television shows static and they talk among themselves.
            hour = cfg["show"]["static_day_hour"]
            if 0 <= hour <= datetime.datetime.now().hour and len(theories) >= 3:
                static_day = True
                story = news.Story("No signal", "", "", "static day")
            else:
                return fail("no_story", "nothing in the feeds passed the filter", code=0)
    log(f"story: {story.title}  ({story.source})")

    # 2. the script
    episode = state["episode"] + 1
    plan = {"format": "script file"}
    if events is None:
        ask = writer.mock_ask if args.mock_llm else llm.chat
        plan = writer.plan_episode(episode, theories, state["formats"], static_day, args.format)
        log(f"plan: {plan['format']} format, {plan['lead']} leads"
            + (f", wrinkle: {plan['wrinkle']}" if plan["wrinkle"] else "")
            + (", with a glitch" if plan["glitch_after"] >= 0 else ""))
        try:
            events = writer.write_episode(cfg, story, theories, plan, ask, log)
        except llm.LLMError as exc:
            rejected = "failed review" in str(exc)
            if rejected and story.source not in ("manual", "static day"):
                state["seen"].append(story.key)        # do not retry a story the reviewer rejected
                save_state(state_path, state)
            return fail("review_failed" if rejected else "model_failed", str(exc))

    ep_dir = data / "episodes" / f"ep{episode:04d}"
    ep_dir.mkdir(parents=True, exist_ok=True)
    (ep_dir / "script.txt").write_text(script.dump(events), encoding="utf-8")
    if args.dry_run:
        print(script.dump(events))
        log(f"dry run: script saved to {ep_dir / 'script.txt'}; nothing rendered or recorded")
        return 0

    # 3. voices
    wavs = {}
    try:
        for i, ev in enumerate(events):
            if ev.kind == "say":
                wavs[i] = ep_dir / f"line{i:03d}.wav"
                voice.speak(cfg, ev.who, ev.text, wavs[i])
    except (voice.VoiceError, OSError, subprocess.SubprocessError) as exc:
        return fail("voice_failed", str(exc))
    log(f"voiced {len(wavs)} lines")

    # 4. picture. The corner label counts the days since the experiment began.
    day_number = days_between(state["started"] or today, today) + 1
    label = f"EP {episode:04d}  DAY {day_number}"
    video_path = ep_dir / f"episode{episode:04d}.mp4"
    try:
        duration = render.render(cfg, events, wavs, video_path, label, ep_dir, log, look_seed=episode)
    except (RuntimeError, OSError) as exc:
        return fail("render_failed", str(exc))
    for path in list(wavs.values()) + [ep_dir / "mix.wav"]:
        path.unlink(missing_ok=True)

    # 5. hand it over
    theory = next((e.text for e in events if e.kind == "log"), "")
    meta = {
        "episode": episode,
        "day": day_number,
        "date": today,
        "title": f"{cfg['show']['name']} {episode:04d}: {story.title}"[:120],
        "description": (("No usable headline today, so the television showed static and four programs in a "
                         "simulation went over what they think they know.\n\n" if static_day else
                         f"Four programs in a simulation try to make sense of today's headline.\n\n"
                         f"Headline: {story.title}\nSource: {story.source} {story.link}".rstrip() + "\n\n")
                        + "This episode was written, voiced and animated automatically by a computer program. "
                        "The characters' theories are jokes, not news."),
        "headline": story.title,
        "source": story.source,
        "link": story.link,
        "theory": theory,
        "format": plan["format"],
        "seconds": round(duration, 1),
    }
    (ep_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    if args.script:
        log(f"script rendered: {video_path} (not delivered, not counted)")
        return 0
    try:
        delivered = deliver(cfg, video_path, meta, f"boxtv-{episode:04d}-{today}")
    except OSError as exc:
        return fail("deliver_failed", str(exc))

    # 6. remember it
    known = {t.split(": ", 1)[-1].strip().lower() for t in theories}
    if theory and theory.strip().lower() not in known:     # a repeated theory is not written twice
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"{episode:03d}: {theory}\n")
    state["episode"] = episode
    state["today"] += 1
    state["last_episode_day"] = today
    state["alerted"] = False
    state["formats"].append(plan["format"])
    if story.source not in ("manual", "static day"):
        state["seen"].append(story.key)
        state["titles"].append(story.title)
    save_state(state_path, state)
    record(data, "episode", f"[{plan['format']}] {story.title}", episode)
    log(f"episode {episode} delivered: {delivered}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="boxtv", description="Make one episode of the show, if one is due.")
    ap.add_argument("--config", default="config.toml", help="path to config.toml")
    ap.add_argument("--stats", action="store_true", help="print how the experiment is going and exit")
    ap.add_argument("--force", action="store_true", help="ignore the daily episode limit")
    ap.add_argument("--headline", help="use this headline and skip the news feeds")
    ap.add_argument("--summary", help="one extra sentence the television says (with --headline)")
    ap.add_argument("--script", help="render an existing script file and skip the model (not delivered)")
    ap.add_argument("--format", choices=sorted(writer.FORMATS), help="force an episode format (for testing)")
    ap.add_argument("--mock-llm", action="store_true", help="use a canned script; no model needed")
    ap.add_argument("--dry-run", action="store_true", help="write the script only; no voices or video")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Exception as exc:   # a scheduled job should log the reason and exit cleanly
        log(f"run failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
