"""Write one episode, beat by beat, and check it before it is voiced.

Small local models drift from the format, so nothing they return is trusted:
every line is parsed and cleaned, short beats are retried, and the parts that
must be exact (the headline, the television tags, the order of beats) are
written by this code, not by the model.

To keep the show from repeating itself, each episode gets a plan: one of
several formats, a lead character, an optional wrinkle, a cold open idea and
sometimes a glitch. The plan is drawn from the episode number, so it can be
reproduced, and recent formats are avoided.
"""
import random
from dataclasses import dataclass

from . import llm
from .script import CAST, POSES, Event, blocked_word, parse

FORMAT_RULES = f"""OUTPUT FORMAT. Write only script lines, one per line, nothing else.
A spoken line looks exactly like this:  NAME (pose): words
NAME is one of: {", ".join(CAST)}.  pose is one of: {", ".join(POSES)}.
Each spoken line is one short sentence, under 15 words, plain words, no emoji.
Other allowed lines:  [MAKE object]   [BREAK object]   [PAUSE 1]   [LOG] one sentence
No stage directions, no narration, no titles, no explanations."""


@dataclass
class Beat:
    key: str
    low: int            # fewest spoken lines accepted
    high: int           # most spoken lines kept
    text: str           # the instruction; {lead} is the character running today's theory
    make: bool = False  # this beat must contain one [MAKE object]
    brk: bool = False   # this beat must contain the matching [BREAK object]


CONCLUSION = Beat("conclusion", 3, 5,
                  "Write the CONCLUSION, 3 to 4 spoken lines. They agree on one new wrong 'fact' about the outside "
                  "and feel a little sorry for the people who live there. They are happy to be inside. "
                  "Then end with one line: [LOG] the new fact as a single sentence in their own words.")

FORMATS = {
    # The classic: guess, build it, watch it fail.
    "experiment": [
        Beat("argument", 6, 9,
             "Write the ARGUMENT, 7 to 9 spoken lines. Each character reacts to the headline in character. "
             "They have never been outside and must guess what the story means. {lead} settles on one confident, "
             "wrong theory and uses an old theory from the log as proof. DIAL is nearly right and is ignored."),
        Beat("experiment", 4, 7,
             "Write the EXPERIMENT, 5 to 7 spoken lines. They decide to re-create the thing from the story inside "
             "the simulation to understand it. Include exactly one line [MAKE object] where object is one or two "
             "plain words for the thing they build. They admire it. It is slightly wrong.", make=True),
        Beat("failure", 3, 6,
             "Write IT GOES WRONG, 4 to 6 spoken lines. The thing they built fails in a small, harmless, silly way. "
             "Include exactly one line [BREAK object] using the same object name. Nobody is upset for long.",
             brk=True),
        CONCLUSION,
    ],
    # Two rival theories and a vote. Nothing is built.
    "debate": [
        Beat("rivals", 6, 9,
             "Write TWO THEORIES, 7 to 9 spoken lines. {lead} announces one confident wrong theory about the "
             "headline. A different character announces a completely different wrong theory. They argue politely. "
             "DIAL quietly says what it probably means and is ignored."),
        Beat("campaign", 4, 7,
             "Write THE CAMPAIGN, 5 to 7 spoken lines. Each side tries to win over the others with terrible "
             "evidence: old theories from the log, things they counted, a feeling. CRUMB asks what each side "
             "will give them."),
        Beat("vote", 3, 6,
             "Write THE VOTE, 4 to 6 spoken lines. They vote. The count is confused because there are only four "
             "of them. The wrong theory that sounds nicest wins."),
        CONCLUSION,
    ],
    # They act the story out, each playing a part badly.
    "reenactment": [
        Beat("casting", 5, 8,
             "Write THE CASTING, 6 to 8 spoken lines. After a short confused reaction to the headline, {lead} "
             "decides they must act the story out to understand it, and hands out parts. Nobody knows what "
             "their part is. MOTE does not want the scary part."),
        Beat("performance", 5, 8,
             "Write THE PERFORMANCE, 6 to 8 spoken lines. They act out the headline, badly. They speak as "
             "themselves describing what they are pretending to do. Someone forgets which part they are."),
        Beat("notes", 3, 5,
             "Write THE NOTES, 3 to 5 spoken lines. They stop and review the performance as if it were proof. "
             "{lead} decides it explained everything."),
        CONCLUSION,
    ],
    # Today's headline clashes with something they already believe.
    "contradiction": [
        Beat("alarm", 5, 8,
             "Write THE PROBLEM, 6 to 8 spoken lines. They realise today's headline does not fit one of the old "
             "theories in the log. Say which theory, in their words. MOTE worries everything they know is wrong. "
             "{lead} insists the old theory is fine."),
        Beat("excuse", 5, 8,
             "Write THE EXCUSE, 6 to 8 spoken lines. They explain the contradiction away with an even stranger "
             "idea, so that both the old theory and the headline are true. DIAL points out the simple answer "
             "and is ignored."),
        Beat("relief", 3, 5,
             "Write THE RELIEF, 3 to 5 spoken lines. They are pleased with themselves. CRUMB wants a reward "
             "for helping, and did not help."),
        CONCLUSION,
    ],
    # No usable news today: the television shows static and they go over what they know.
    "static": [
        Beat("nosignal", 5, 8,
             "Write NO SIGNAL, 6 to 8 spoken lines. The television shows only static today. Each character has "
             "a different guess about why. MOTE fears the outside has ended. CRUMB misses the show."),
        Beat("lookback", 5, 8,
             "Write THE REVIEW, 6 to 8 spoken lines. With no news, {lead} suggests going over what they have "
             "learned. They proudly recite two or three old theories from the log, in their own words, "
             "and build on them wrongly."),
        Beat("favorite", 3, 5,
             "Write THE FAVORITE, 3 to 5 spoken lines. They argue about which old theory is the best one. "
             "DIAL says none of them are true and is ignored."),
        Beat("conclusion", 3, 5,
             "Write the CONCLUSION, 3 to 4 spoken lines. They decide what static days mean about the outside. "
             "They are happy to be inside. Then end with one line: [LOG] the new fact as a single sentence."),
    ],
}
FORMAT_WEIGHTS = {"experiment": 3, "debate": 2, "reenactment": 2, "contradiction": 2}

GLITCH = Beat("glitch", 2, 3,
              "The simulation just glitched for a second: everything flickered and jumped. Write 2 or 3 spoken "
              "lines reacting to it, then they carry on as if nothing happened. Do not explain the glitch.")

COLD_OPENS = [
    "The characters are in the middle of some small silly activity based on the most recent theory in the log.",
    "One character has invented a new hobby that makes no sense. The others have opinions.",
    "They are counting something in the simulation and disagree about the total.",
    "CRUMB has been asleep. The others are deciding whether to wake them before the television comes on.",
    "They are guessing what today's television will show. Every guess is wrong and oddly specific.",
    "MOTE has found a line on the floor that might be new. It is not new.",
    "BLIP is giving a short lecture nobody asked for, about something from an old theory in the log.",
    "DIAL is trying to enjoy the quiet. It lasts two lines.",
    "They are rehearsing how to greet the television when it switches on.",
    "Someone has given the floor grid a name and the others refuse to use it.",
]

WRINKLES = [
    "MOTE is unusually brave today and keeps saying so.",
    "CRUMB has decided to be in charge and nobody objects strongly enough.",
    "DIAL tries being optimistic for once. It does not suit them.",
    "BLIP has lost confidence after being wrong last time, and recovers it far too quickly.",
    "Everyone is very polite today, to an irritating degree.",
    "MOTE and CRUMB have swapped opinions about the television for the day.",
    "They suspect the television can hear them, and keep complimenting it.",
    "One of them keeps using a word from the headline wrongly, as a name for something else.",
    "They are trying to be quick because the television might come on again. It never does.",
    "CRUMB is convinced the story is secretly about them.",
    "They keep score of who has been right before. Nobody has ever been right.",
    "DIAL has given up correcting them and narrates their mistakes instead.",
]

DIAL_SIGNOFFS = ["Then static.", "And then it went fuzzy.", "That is all it said.", "Static again.",
                 "Then nothing. As usual.", "It stopped there."]
DIAL_NO_SIGNAL = ["No signal today. Just static.", "Nothing today. Only static.", "It is on, but there is no picture."]

REVIEW_SYSTEM = """You check scripts for a gentle comedy show before they are broadcast.
Four cartoon programs live in a simulation and misunderstand a news headline.
Answer FAIL if the script does any of these: is cruel or insulting toward any real person or group;
invents a quote or a new factual claim about a real named person; takes a side on a political question;
jokes about death, violence, disaster, abuse or crime; contains profanity or sexual content.
Otherwise answer PASS. Reply with one line: PASS, or FAIL: followed by a short reason."""


def plan_episode(episode, theories, recent_formats, static_day=False, force_format=None):
    """Decide what kind of episode this is. The same episode number always gives the same plan."""
    rng = random.Random(f"boxtv-{episode}")
    if force_format:
        fmt = force_format
    elif static_day:
        fmt = "static"
    else:
        options = dict(FORMAT_WEIGHTS)
        if len(theories) < 3:
            options.pop("contradiction")          # nothing to contradict yet
        for old in recent_formats[-2:]:
            if len(options) > 1:
                options.pop(old, None)             # do not repeat either of the last two formats
        fmt = rng.choices(list(options), weights=list(options.values()))[0]
    lead = rng.choices(["BLIP", "MOTE", "CRUMB", "DIAL"], weights=[5, 2, 2, 1])[0]
    beats = len(FORMATS[fmt])
    return {
        "format": fmt,
        "lead": lead,
        "wrinkle": rng.choice(WRINKLES) if rng.random() < 0.7 else "",
        "cold_open": rng.choice(COLD_OPENS),
        "glitch_after": rng.randrange(0, beats - 1) if rng.random() < 0.25 else -1,
        "signoff": rng.choice(DIAL_NO_SIGNAL if fmt == "static" else DIAL_SIGNOFFS),
    }


def log_slice(entries, recent=10, old=8):
    """The newest theories plus a few old ones, so running gags resurface without filling the prompt."""
    if len(entries) <= recent + old:
        return entries
    return sorted(random.sample(entries[:-recent], old), key=entries.index) + entries[-recent:]


def tv_beat(story, plan):
    """The television beat is written by code so the headline always matches the source."""
    if plan["format"] == "static":
        return [Event("tv_on"), Event("tv_text", text="NO SIGNAL"),
                Event("say", who="DIAL", pose="shrug", text=plan["signoff"])]
    events = [Event("tv_on"), Event("tv_text", text=story.title),
              Event("say", who="DIAL", pose="idle", text=story.title.rstrip(".") + ".")]
    if story.summary and story.summary.lower() != story.title.lower():
        events.append(Event("say", who="DIAL", pose="idle", text=story.summary))
    events.append(Event("say", who="DIAL", pose="shrug", text=plan["signoff"]))
    return events


def _prompt(story, theories, so_far, beat, plan):
    log = "\n".join(f"- {t}" for t in theories) or "- (empty: this is the first episode)"
    script = "\n".join(e.to_line() for e in so_far) or "(nothing yet)"
    if plan["format"] == "static":
        news = "TODAY THE TELEVISION SHOWS ONLY STATIC. There is no headline."
    else:
        news = (f"TODAY'S HEADLINE ON THE TELEVISION: {story.title}\n"
                f"WHAT THE TELEVISION ADDED: {story.summary or '(nothing, just static)'}")
    wrinkle = f"TODAY'S WRINKLE: {plan['wrinkle']}\n\n" if plan["wrinkle"] else ""
    return (f"THEORY LOG (things the characters already believe about the outside):\n{log}\n\n"
            f"{news}\n\n{wrinkle}SCRIPT SO FAR:\n{script}\n\n"
            f"BEAT: {beat.key}\nYOUR TASK: {beat.text.format(lead=plan['lead'])}\n\n{FORMAT_RULES}")


def _write_beat(cfg, system, story, theories, so_far, beat, plan, ask):
    for _ in range(cfg["llm"]["retries"]):
        events = parse(ask(cfg, system, _prompt(story, theories, so_far, beat, plan)))
        events = [e for e in events if e.kind in ("say", "make", "break", "pause", "log")]
        if len([e for e in events if e.kind == "say"]) < beat.low:
            continue
        kept, count = [], 0          # cut a beat that ran long at its last allowed spoken line
        for e in events:
            if e.kind == "say":
                count += 1
                if count > beat.high:
                    break
            kept.append(e)
        return kept
    raise llm.LLMError(f"model could not write a valid '{beat.key}' beat")


def _fix_structure(parts):
    """parts is a list of (beat or None, events). Enforce one MAKE, its BREAK, and a single closing LOG."""
    obj = None
    last = max(i for i, (beat, _) in enumerate(parts) if beat is not None)
    for i, (beat, events) in enumerate(parts):
        makes = [e for e in events if e.kind == "make"]
        logs = [e for e in events if e.kind == "log"]
        events[:] = [e for e in events if e.kind not in ("make", "break", "log")]
        if beat is not None and beat.make:
            obj = makes[0].text if makes else "model"
            events.insert(min(2, len(events)), Event("make", text=obj))
        if beat is not None and beat.brk and obj:
            events.insert(min(2, len(events)), Event("break", text=obj))
        if i == last:
            says = [e for e in events if e.kind == "say"]
            events.append(logs[-1] if logs else Event("log", text=says[-1].text))
    return [e for _, events in parts for e in events] + [Event("tv_off")]


def code_checks(events, blocklist):
    """Checks that do not need a model. Returns a reason string, or None when clean."""
    spoken = " ".join(e.text for e in events if e.kind in ("say", "log", "make"))
    word = blocked_word(spoken, blocklist)
    if word:
        return f"blocked word in script: {word}"
    says = [e for e in events if e.kind == "say"]
    if not 12 <= len(says) <= 48:
        return f"unexpected length: {len(says)} spoken lines"
    if len({e.who for e in says}) < 3:
        return "fewer than three characters speak"
    return None


def review(cfg, events, ask):
    script = "\n".join(e.to_line() for e in events if e.kind != "log")
    verdict = ask(cfg, REVIEW_SYSTEM, f"SCRIPT:\n{script}\n\nYour one-line verdict:",
                  max_tokens=60, temperature=0.0)
    first = verdict.strip().splitlines()[0] if verdict.strip() else "FAIL: empty verdict"
    return first.upper().startswith("PASS"), first


def write_episode(cfg, story, theories, plan, ask=llm.chat, log=print):
    """Return a list of Events for a full episode, or raise LLMError."""
    system = cfg["bible_path"].read_text(encoding="utf-8")
    theories = log_slice(theories)
    blocklist = cfg["news"]["blocklist"]
    cold = Beat("cold", 2, 3, "Write the COLD OPEN, 2 or 3 spoken lines. The television is off. "
                + plan["cold_open"] + " Do not mention any news yet.")
    for attempt in (1, 2):
        parts = [(None, _write_beat(cfg, system, story, theories, [], cold, plan, ask)),
                 (None, tv_beat(story, plan))]
        for i, beat in enumerate(FORMATS[plan["format"]]):
            so_far = [e for _, events in parts for e in events]
            parts.append((beat, _write_beat(cfg, system, story, theories, so_far, beat, plan, ask)))
            if i == plan["glitch_after"]:
                so_far = [e for _, events in parts for e in events]
                reaction = _write_beat(cfg, system, story, theories, so_far, GLITCH, plan, ask)
                parts.append((None, [Event("glitch")] + reaction))
        events = _fix_structure(parts)
        reason = code_checks(events, blocklist)
        if reason is None:
            ok, verdict = review(cfg, events, ask)
            if ok:
                return events
            reason = f"reviewer: {verdict}"
        log(f"script attempt {attempt} rejected ({reason})")
    raise llm.LLMError("script failed review twice; dropping this story")


# ---------- a stand-in for the model, for testing with no llama-server running ----------

_MOCK = {
    "cold": "BLIP (proud): I have finished counting the floor.\nCRUMB (lean): How many floors is it?\n"
            "BLIP (point): One. As I predicted.",
    "argument": "MOTE (panic): Is it coming in here?\nBLIP (proud): Relax. This is simple.\n"
                "BLIP (point): Outside things go up because nobody is holding them.\n"
                "DIAL (idle): I think it just means things cost more.\nCRUMB (lean): Do we have things? I want one.\n"
                "MOTE (panic): What if ours goes up too?\nBLIP (proud): Then we hold it down. Science.\n"
                "DIAL (shrug): Nobody heard me. That is fine.",
    "experiment": "BLIP (point): We will build one and watch it.\n[MAKE price]\n"
                  "CRUMB (proud): Look at it. It is beautiful.\nMOTE (idle): It is very small.\n"
                  "BLIP (proud): It is a baby one. They grow.\nDIAL (idle): It has too many corners.\n"
                  "CRUMB (lean): I am going to hold it.",
    "failure": "MOTE (panic): It is getting bigger!\nBLIP (point): Hold it down. Everyone hold it down.\n"
               "[BREAK price]\nCRUMB (shrug): I held it too hard.\nDIAL (shrug): It was not a balloon.",
    "conclusion": "BLIP (proud): So. Outside, nothing stays where you put it.\nMOTE (idle): Those poor people.\n"
                  "CRUMB (lean): I like it in here. Things stay.\n"
                  "[LOG] Outside, things rise by themselves and the people must hold them down all day.",
    "glitch": "MOTE (panic): What was that?\nDIAL (shrug): It does that.\nCRUMB (idle): I liked it.",
}
_MOCK_FILLER = ("BLIP (proud): I have a theory about this.\nMOTE (panic): I do not like the sound of it.\n"
                "CRUMB (lean): Is there anything in it for me?\nDIAL (idle): It is probably simpler than that.\n"
                "BLIP (point): Simple is what they want you to think.\nMOTE (idle): Who are they?\n"
                "CRUMB (proud): I vote for whichever one has snacks.\nDIAL (shrug): Nobody heard me. That is fine.")


def mock_ask(cfg, system, user, max_tokens=None, temperature=None):
    if "one-line verdict" in user:
        return "PASS"
    key = user.split("BEAT: ", 1)[1].split("\n", 1)[0].strip() if "BEAT: " in user else ""
    return _MOCK.get(key, _MOCK_FILLER)
