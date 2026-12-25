# boxtv

![A frame from an episode](docs/frame.jpg)

An automatic show. Four small programs live in a simulation with one old television.
Once a day it shows them a real headline, and they get it wrong.

Each run of this program makes at most one episode, with no human step:

1. reads RSS feeds and picks a top story that passes the content filter
2. plans the episode (format, lead character, a twist) and asks a local model (llama.cpp) to write it, one beat at a time
3. checks the script in code, then with a second model call
4. voices every line with Zack, one voice per character
5. draws the episode as glowing vector lines and encodes an MP4
6. drops the video and a description file in an outbox folder for your own uploader to pick up

It is built to be started every hour by cron or a systemd timer. When no episode is due it exits at once.

## What you need

- Linux, Python 3.11 or newer
- `ffmpeg`
- the cairo graphics library (`sudo apt install libcairo2` on Debian or Ubuntu)
- [Zack](https://github.com/lostfile1/zack) on your `PATH`, or its full path in `config.toml`
- llama.cpp's `llama-server` running a chat model

## Set up

```sh
cd boxtv
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

Start the model in another terminal (or as its own service):

```sh
llama-server -m /path/to/your-model.gguf --port 8080
```

## Try it

Run these from the folder that holds `config.toml`.

```sh
# 1. The whole pipeline with a canned script: no model, no news feeds, no upload.
./venv/bin/python -m boxtv --mock-llm --force --headline "Prices rise for third month in a row"

# 2. Your model writes a script for a headline you choose. Nothing is rendered.
./venv/bin/python -m boxtv --force --dry-run --headline "New telescope spots distant galaxy"

# 3. A real run: today's news, your model, a finished video in the outbox.
./venv/bin/python -m boxtv --force

# 4. How the experiment is going.
./venv/bin/python -m boxtv --stats
```

Test episodes made with `--headline` count like real ones. When you are done testing, delete the `data`
and `outbox` folders so the experiment starts from episode 1, day 1.

| Option | What it does |
| --- | --- |
| `--stats` | print a summary of the experiment and exit |
| `--force` | ignore the one-episode-a-day limit |
| `--headline TEXT` | use this headline and skip the feeds |
| `--summary TEXT` | one more sentence for the television to say |
| `--script FILE` | render a script file as it is; no model, not delivered or counted |
| `--format NAME` | force a format: `experiment` `debate` `reenactment` `contradiction` `static` |
| `--mock-llm` | canned script, for testing |
| `--dry-run` | write the script only |
| `--config FILE` | use a different settings file |

## How episodes vary

Every episode gets a plan before it is written, so the show does not repeat itself. The plan is drawn from
the episode number and logged at the start of the run.

| What varies | How |
| --- | --- |
| Format | One of four story shapes, never the same as either of the last two episodes |
| Lead character | Blip usually runs the theory; sometimes Mote, Crumb or Dial does |
| Wrinkle | Most episodes get one twist, such as "Mote is unusually brave today" |
| Cold open | One of ten opening situations |
| Glitch | About one episode in four, the simulation tears for a moment and they react |
| Staging | Who stands where, the floor colour and an object in the sky change per episode |
| Dial's sign-off | A different closing line after the headline |

The formats:

| Format | Shape |
| --- | --- |
| `experiment` | They argue, build the thing from the story, and it falls apart |
| `debate` | Two rival theories, a campaign, and a confused vote |
| `reenactment` | They act the story out, each playing a part badly |
| `contradiction` | The headline clashes with an old theory and they explain it away (needs three theories in the log) |
| `static` | No usable news: the television shows "no signal" and they go over old theories |

**Static days.** If no story has passed the filter by `static_day_hour` (8 pm by default), the run makes a
`static` episode in place of skipping the day. It needs at least three theories in the log. Set
`static_day_hour = -1` to turn this off and accept gaps.

Try any format with `--format`, for example
`python -m boxtv --mock-llm --force --format debate --headline "New telescope spots distant galaxy"`.
Add formats, wrinkles and cold opens in `boxtv/writer.py`: they are plain lists near the top.

## Where episodes go

Each finished episode is dropped in the `outbox` folder as two files with the same name:

```
outbox/boxtv-0047-2027-02-09.mp4
outbox/boxtv-0047-2027-02-09.json
```

The `.json` file has everything an uploader needs: `title`, `description`, `headline`, `source`, `link`,
`episode`, `day`, `date`, `theory` and `seconds`. It is written first and the video second, and each file
appears in one step under its final name, so a script watching the folder for new `.mp4` files will never
see a half-written video and will always find the description beside it.

Change the folder with `[output] folder` in `config.toml`. A second copy of each video is kept in
`data/episodes/` along with its script; set `keep_copy = false` to keep only the outbox copy.

### Example: uploading to YouTube

`examples/upload_youtube.py` is a starting point for publishing the outbox, not part of boxtv itself.
It uploads every episode that has no `.youtube.json` marker beside it, using the title and description
from the episode's `.json` file, then writes the marker with the video's link.

```sh
./venv/bin/pip install -r examples/requirements-youtube.txt
./venv/bin/python examples/upload_youtube.py --auth        # once: sign in as the show's channel
./venv/bin/python examples/upload_youtube.py --dry-run     # show what would be uploaded
./venv/bin/python examples/upload_youtube.py               # upload as private
```

The setup steps are in the comments at the top of the script. Two things to know first:

- Until your Google Cloud project passes YouTube's API audit, everything it uploads is locked to private.
- While the OAuth app is in "Testing" status the sign-in expires after about a week, which would stop an
  unattended run. Set it to "In production" on the OAuth consent screen.

## Measuring the experiment

Every run that tries to make an episode adds one line to `data/history.jsonl` saying what happened:

| Result | Meaning |
| --- | --- |
| `episode` | an episode was made and delivered |
| `no_story` | nothing in the feeds passed the filter |
| `model_failed` | the model could not be reached or could not write a valid script |
| `review_failed` | the script was rejected twice; that story is not tried again |
| `voice_failed` | Zack could not be run |
| `render_failed` | drawing or ffmpeg failed |
| `deliver_failed` | the outbox could not be written |

`python -m boxtv --stats` turns that file into a summary: days running, episodes made, current and longest
streak, longest gap, and the most recent problems.

The corner of every episode shows the episode number and `DAY N`, counted from the first real run.

**The alert.** If `after_days` days pass with no new episode, the program logs an `ALERT` line and runs the
command in `[alert] command` once, with the message on standard input. It stays quiet until an episode is
made again. Two examples are in `config.toml`.

The alert is raised by the program itself, so it cannot fire if the machine is off or the timer is not
running. To catch that too, check `--stats` now and then, or point an outside uptime checker at the box.

**Keeping the model up.** The most likely way for the experiment to end is `llama-server` not coming back
after a reboot. Run it as its own systemd service with `Restart=always`.

## Running it on a schedule

**systemd (recommended):** edit the paths and user in `deploy/boxtv.service`, then

```sh
sudo cp deploy/boxtv.service deploy/boxtv.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now boxtv.timer
journalctl -u boxtv.service        # see what each run did
```

**cron:** see `deploy/crontab.txt`.

Either way the program checks every hour and makes an episode only when all of these are true:
fewer than `max_per_day` episodes exist today, a story passes the filter, and it has not been covered before.
Set `min_feeds = 2` to wait for stories that appear in at least two feeds.

## Changing the show

| To change | Edit |
| --- | --- |
| Feeds, the blocked-word list, how big a story must be | `config.toml`, `[news]` |
| Each character's voice | `config.toml`, `[voice.NAME]` |
| Personalities, tone, the world | `show_bible.txt` |
| Formats, wrinkles, cold opens, what each beat asks for | `boxtv/writer.py` |
| Shapes, colours, positions, movement | `boxtv/render.py` |
| Show name, episodes per day | `config.toml`, `[show]` |
| Outbox folder, alert | `config.toml`, `[output]` and `[alert]` |

The characters' running beliefs are kept in `data/theory_log.txt`, one line per episode. You can edit or
delete lines in it at any time; the model reads a slice of it before every episode.

## How it stays out of trouble

- A story is skipped if its headline or summary contains a blocked word (deaths, violence, disasters, crime).
- The headline the television shows and Dial reads is copied from the feed by code, so it always matches the source.
- Everything the model returns is parsed line by line; anything that is not a valid script line is thrown away.
- A finished script is checked for blocked words and length, then judged PASS or FAIL by a second model call.
  A script that fails twice is dropped and that story is not tried again.
- Every description file names the headline's source and says the episode was made automatically.

These filters reduce the risk; they do not remove it. A small model can still write something you would not
have. Read the first few weeks of scripts before wiring the outbox to anything public.

## Script format

One instruction per line. You can write a script by hand and render it with `--script`.

```
[TV ON]
[TV] PRICES RISE FOR THIRD MONTH
DIAL (idle): Prices rise for third month. Then static.
BLIP (proud): Simple. Prices are a kind of balloon.
[MAKE price]
[PAUSE 1]
[GLITCH]
[BREAK price]
[LOG] Prices are balloons that outside people cannot stop inflating.
[TV OFF]
```

Names: `DIAL` `BLIP` `MOTE` `CRUMB`. Poses: `idle` `shrug` `panic` `lean` `point` `proud`.
