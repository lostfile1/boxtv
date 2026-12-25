"""Draw the episode as glowing vector lines and encode it to MP4 with ffmpeg.

The scene is laid out on a 1280x720 stage and scaled to the configured size.
Everything on screen is derived from the timed script, so no human step is needed.
"""
import math
import random
import subprocess
import textwrap
import zlib
from dataclasses import dataclass

import numpy as np

try:
    import cairo
except ImportError:  # pycairo and cairocffi share the same interface
    import cairocffi as cairo

from .script import Event
from .voice import RATE, read_wav, write_wav

STAGE_W, STAGE_H = 1280, 720
HORIZON = 445

COLORS = {
    "DIAL": (0.21, 0.90, 1.00),
    "BLIP": (0.36, 1.00, 0.54),
    "MOTE": (1.00, 0.72, 0.18),
    "CRUMB": (1.00, 0.31, 0.85),
    "TV": (0.91, 0.91, 1.00),
}
GRID_COLORS = [(0.25, 0.17, 0.52), (0.10, 0.34, 0.42), (0.14, 0.22, 0.56), (0.42, 0.14, 0.38),
               (0.14, 0.36, 0.22), (0.44, 0.24, 0.12)]
BIG_SLOTS = [(200, 602), (948, 606), (1168, 612)]   # where the three large characters can stand
SMALL_SLOT = (385, 612)                              # Mote's spot, tucked beside the television


def make_look(seed):
    """Per-episode staging: who stands where, the floor colour, and what hangs in the sky."""
    rng = random.Random(f"look-{seed}")
    mirror = rng.random() < 0.5
    big = ["DIAL", "BLIP", "CRUMB"]
    rng.shuffle(big)
    places = {}
    for who, (x, y) in list(zip(big, BIG_SLOTS)) + [("MOTE", SMALL_SLOT)]:
        x = STAGE_W - x if mirror else x
        places[who] = (x, y, 1 if x < STAGE_W / 2 else -1)   # last value: which way the television is
    return {"places": places, "grid": rng.choice(GRID_COLORS),
            "sky": rng.choice(["none", "planet", "moon", "pyramid", "ring", "none"]),
            "sky_x": rng.choice([190, 1090])}
SCREEN = (458, 160, 290, 240)


@dataclass
class Timed:
    ev: Event
    t0: float
    t1: float
    env: np.ndarray = None   # loudness per video frame, for mouth movement


def build_timeline(events, wav_paths, fps):
    """Place every event in time and mix all audio into one track."""
    t = 1.0
    timed, clips = [], []
    rng = np.random.default_rng(7)
    for i, ev in enumerate(events):
        if ev.kind == "say":
            samples = read_wav(wav_paths[i])
            dur = len(samples) / RATE
            hop = RATE // fps
            frames = max(1, len(samples) // hop)
            env = np.array([np.sqrt(np.mean(samples[k * hop:(k + 1) * hop] ** 2) + 1e-9) for k in range(frames)])
            env = np.clip(env / (env.max() + 1e-9), 0, 1)
            timed.append(Timed(ev, t, t + dur, env))
            clips.append((t, samples * 0.9))
            t += dur + 0.28
        elif ev.kind in ("tv_on", "tv_off"):
            hiss = rng.uniform(-1, 1, int(RATE * 0.8)).astype(np.float32)
            hiss = np.round(hiss * 4) / 4 * 0.10 * np.linspace(1, 0.4, len(hiss))
            clips.append((t, hiss))
            timed.append(Timed(ev, t, t + 1.0))
            t += 1.0
        elif ev.kind == "tv_text":
            timed.append(Timed(ev, t, t + 0.8))
            t += 0.8
        elif ev.kind == "make":
            n = int(RATE * 0.35)
            sweep = 0.18 * np.sign(np.sin(2 * np.pi * np.cumsum(np.linspace(220, 880, n)) / RATE))
            clips.append((t, sweep.astype(np.float32)))
            timed.append(Timed(ev, t, t + 1.2))
            t += 1.2
        elif ev.kind == "break":
            n = int(RATE * 0.5)
            crash = rng.uniform(-1, 1, n) * np.linspace(0.3, 0, n)
            clips.append((t, crash.astype(np.float32)))
            timed.append(Timed(ev, t, t + 1.4))
            t += 1.4
        elif ev.kind == "pause":
            timed.append(Timed(ev, t, t + ev.seconds))
            t += ev.seconds
        elif ev.kind == "glitch":
            n = int(RATE * 0.6)
            buzz = np.sign(np.sin(2 * np.pi * 55 * np.arange(n) / RATE)) * (rng.uniform(0, 1, n) > 0.5) * 0.2
            clips.append((t, buzz.astype(np.float32)))
            timed.append(Timed(ev, t, t + 0.9))
            t += 0.9
    total = t + 1.2
    audio = np.zeros(int(total * RATE) + 1, dtype=np.float32)
    for start, samples in clips:
        a = int(start * RATE)
        audio[a:a + len(samples)] += samples[:len(audio) - a]
    return timed, total, audio


def state_at(timed, t, fps):
    """What the stage looks like at time t."""
    st = {"tv": "off", "tv_text": "", "speaker": None, "open": 0.0, "caption": "",
          "poses": {}, "object": None, "glitch": False}
    for item in timed:
        if item.t0 > t:
            break
        ev = item.ev
        if ev.kind == "tv_on":
            st["tv"] = "static" if t < item.t0 + 0.8 else "on"
        elif ev.kind == "tv_off":
            st["tv"] = "static" if t < item.t0 + 0.6 else "off"
            st["tv_text"] = ""
        elif ev.kind == "tv_text":
            st["tv_text"] = ev.text
        elif ev.kind == "say":
            st["poses"][ev.who] = ev.pose
            if t < item.t1 + 0.2:
                st["speaker"], st["caption"] = ev.who, ev.text
                k = int((t - item.t0) * fps)
                st["open"] = float(item.env[k]) if 0 <= k < len(item.env) else 0.0
            else:
                st["speaker"], st["caption"], st["open"] = None, "", 0.0
        elif ev.kind == "glitch":
            st["glitch"] = t < item.t0 + 0.7
        elif ev.kind == "make":
            st["object"] = (ev.text, "grow", min(1.0, (t - item.t0) / 0.6))
        elif ev.kind == "break" and st["object"]:
            p = (t - item.t0) / 1.1
            st["object"] = (st["object"][0], "break", p) if p < 1.0 else None
    return st


# ---------- drawing helpers ----------

def glow(ctx, rgb, width=4.0, alpha=1.0, fill=True):
    """Stroke the current path as a bright line with a soft halo, phosphor style."""
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    if fill:
        ctx.set_source_rgb(0.01, 0.012, 0.03)
        ctx.fill_preserve()
    ctx.set_source_rgba(*rgb, 0.15 * alpha)
    ctx.set_line_width(width * 3.4)
    ctx.stroke_preserve()
    ctx.set_source_rgba(*rgb, alpha)
    ctx.set_line_width(width)
    ctx.stroke()


def text(ctx, s, x, y, size, rgb, alpha=1.0, center=False):
    ctx.select_font_face("monospace", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(size)
    if center:
        x -= ctx.text_extents(s)[4] / 2
    ctx.set_source_rgba(*rgb, alpha)
    ctx.move_to(x, y)
    ctx.show_text(s)


def face(ctx, rgb, cy, eye_dx, mouth, alpha, blink, wide=False, style="line"):
    for side in (-1, 1):
        x = side * eye_dx
        if blink:
            ctx.move_to(x - 7, cy)
            ctx.line_to(x + 7, cy)
        elif wide:
            ctx.new_sub_path()
            ctx.arc(x, cy, 7, 0, 2 * math.pi)
        else:
            ctx.move_to(x, cy - 7)
            ctx.line_to(x, cy + 7)
    glow(ctx, rgb, 3.5, alpha, fill=False)
    my = cy + 30
    if mouth > 0.08:
        ctx.save()
        ctx.translate(0, my)
        ctx.scale(15, 3 + 15 * mouth)
        ctx.arc(0, 0, 1, 0, 2 * math.pi)
        ctx.restore()
    elif style == "smile":
        ctx.move_to(-18, my - 4)
        ctx.curve_to(-8, my + 8, 8, my + 8, 18, my - 4)
    elif style == "wavy":
        ctx.move_to(-16, my)
        for i in range(4):
            ctx.line_to(-12 + i * 8, my + (-5 if i % 2 == 0 else 5))
        ctx.line_to(16, my)
    else:
        ctx.move_to(-15, my)
        ctx.line_to(15, my)
    glow(ctx, rgb, 3.5, alpha, fill=False)


def arms(ctx, rgb, pose, half, mid_y, toward, alpha):
    if pose == "shrug":
        for side in (-1, 1):
            ctx.move_to(side * half, mid_y)
            ctx.line_to(side * (half + 34), mid_y - 28)
    elif pose == "point":
        ctx.move_to(toward * half, mid_y)
        ctx.line_to(toward * (half + 72), mid_y - 16)
    elif pose == "proud":
        for side in (-1, 1):
            ctx.move_to(side * half, mid_y)
            ctx.line_to(side * (half + 22), mid_y + 26)
    else:
        return
    glow(ctx, rgb, 4, alpha, fill=False)


def draw_character(ctx, who, st, t, frame, places):
    x, y, toward = places[who]
    rgb = COLORS[who]
    pose = st["poses"].get(who, "idle")
    talking = st["speaker"] == who
    mouth = st["open"] if talking else 0.0
    alpha = 1.0 if (talking or st["speaker"] is None) else 0.72
    rng = random.Random(frame * 31 + zlib.crc32(who.encode()))
    blink = ((t + {"DIAL": 0.0, "BLIP": 1.3, "MOTE": 2.1, "CRUMB": 3.4}[who]) % 3.7) < 0.12

    dx = dy = 0.0
    scale = 1.0
    shear = 0.0
    if pose == "panic":
        dx, dy = rng.uniform(-6, 6), rng.uniform(-5, 5)
    if pose == "lean":
        shear = -0.20 * toward
    if pose == "proud":
        scale, dy = 1.07, dy - 6
    if who == "BLIP" and talking:
        dy -= abs(math.sin(t * 9)) * 20 * (0.4 + mouth)
    if who == "MOTE":
        dx += rng.uniform(-2.2, 2.2)
        dy += rng.uniform(-2.2, 2.2)
        if pose == "panic":
            scale *= 0.82
    if who == "CRUMB":
        shear += -0.05 * toward * math.sin(t * 0.8)

    ctx.save()
    ctx.translate(x + dx, y + dy)
    ctx.transform(cairo.Matrix(scale, 0, shear * scale, scale, 0, 0))
    if who == "DIAL":
        ctx.rectangle(-46, -300, 92, 300)
        glow(ctx, rgb, 4.5, alpha)
        droop = 0.0 if talking else 0.6
        tip = (16 + droop * 26, -366 + droop * 30)
        ctx.move_to(0, -300)
        ctx.curve_to(2, -330, tip[0] * 0.5, -362, tip[0], tip[1])
        ctx.new_sub_path()
        ctx.arc(tip[0], tip[1], 6, 0, 2 * math.pi)
        glow(ctx, rgb, 3.5, alpha, fill=False)
        face(ctx, rgb, -238, 17, mouth, alpha, blink)
        arms(ctx, rgb, pose, 46, -150, toward, alpha)
    elif who == "BLIP":
        ctx.move_to(-88, 0)
        ctx.line_to(88, 0)
        ctx.line_to(0, -196)
        ctx.close_path()
        glow(ctx, rgb, 4.5, alpha)
        face(ctx, rgb, -78, 19, mouth, alpha, blink)
        arms(ctx, rgb, pose, 50, -82, toward, alpha)
    elif who == "MOTE":
        ctx.set_dash([16, 9], t * 46)
        ctx.arc(0, -46, 46, 0, 2 * math.pi)
        glow(ctx, rgb, 4.5, alpha)
        ctx.set_dash([])
        face(ctx, rgb, -56, 15, mouth, alpha, blink, wide=True, style="wavy")
        arms(ctx, rgb, pose, 46, -46, toward, alpha)
    else:
        ctx.rectangle(-76, -142, 152, 142)
        glow(ctx, rgb, 4.5, alpha)
        face(ctx, rgb, -92, 27, mouth, alpha, blink, style="smile")
        arms(ctx, rgb, pose, 76, -70, toward, alpha)
    ctx.restore()


def draw_tv(ctx, st, t, frame):
    rgb = COLORS["TV"]
    ctx.move_to(640, 130)
    ctx.line_to(556, 38)
    ctx.move_to(640, 130)
    ctx.line_to(734, 54)
    ctx.move_to(482, 430)
    ctx.line_to(462, 482)
    ctx.move_to(798, 430)
    ctx.line_to(818, 482)
    glow(ctx, rgb, 4, fill=False)
    ctx.rectangle(430, 130, 420, 300)
    glow(ctx, rgb, 4.5)
    sx, sy, sw, sh = SCREEN
    ctx.rectangle(sx, sy, sw, sh)
    glow(ctx, rgb, 3.5)
    for cy in (205, 265):
        ctx.new_sub_path()
        ctx.arc(800, cy, 17, 0, 2 * math.pi)
    for gy in (330, 350, 370, 390):
        ctx.move_to(778, gy)
        ctx.line_to(822, gy)
    glow(ctx, rgb, 3, fill=False)

    rng = random.Random(frame)
    if st["tv"] == "static":
        for _ in range(150):
            px = rng.uniform(sx + 8, sx + sw - 30)
            py = rng.uniform(sy + 8, sy + sh - 8)
            ctx.move_to(px, py)
            ctx.line_to(px + rng.uniform(4, 22), py)
        glow(ctx, rgb, 2, 0.8, fill=False)
    elif st["tv"] == "on":
        flicker = 0.88 + 0.12 * math.sin(t * 23)
        lines = textwrap.wrap(st["tv_text"].upper(), 17)[:7]
        top = sy + sh / 2 - len(lines) * 15 + 22
        for i, line in enumerate(lines):
            text(ctx, line, sx + sw / 2, top + i * 30, 24, COLORS["BLIP"], flicker, center=True)
        scan = sy + 6 + (t * 60) % (sh - 12)
        ctx.move_to(sx + 6, scan)
        ctx.line_to(sx + sw - 6, scan)
        glow(ctx, rgb, 1.5, 0.25, fill=False)


def draw_object(ctx, obj, t):
    name, phase, p = obj
    rng = random.Random(zlib.crc32(name.encode()))
    n = rng.randint(5, 8)
    pts = []
    for i in range(n):
        ang = 2 * math.pi * i / n + rng.uniform(-0.25, 0.25)
        rad = rng.uniform(22, 40)
        pts.append((math.cos(ang) * rad, math.sin(ang) * rad))
    cx, cy = 640, 588
    rgb = (1.0, 1.0, 0.55)
    if phase == "break":
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            push = 1 + p * 4.5
            ox, oy = mx * push - mx, my * push - my + 60 * p * p
            ctx.move_to(cx + a[0] + ox, cy + a[1] + oy)
            ctx.line_to(cx + b[0] + ox, cy + b[1] + oy)
        glow(ctx, rgb, 3.5, max(0.0, 1 - p), fill=False)
        return
    wobble = 1 + 0.04 * math.sin(t * 5)
    s = p * wobble
    ctx.move_to(cx + pts[0][0] * s, cy + pts[0][1] * s)
    for a in pts[1:]:
        ctx.line_to(cx + a[0] * s, cy + a[1] * s)
    ctx.close_path()
    ctx.move_to(cx + pts[0][0] * s, cy + pts[0][1] * s)
    ctx.line_to(cx + pts[n // 2][0] * s, cy + pts[n // 2][1] * s)
    glow(ctx, rgb, 3.5, fill=True)
    if p >= 1.0:
        text(ctx, name.upper(), cx, cy - 52, 18, rgb, 0.9, center=True)


def draw_sky(ctx, look):
    """One faint doodle in the sky, different from episode to episode."""
    x, y, rgb = look["sky_x"], 120, COLORS["TV"]
    kind = look["sky"]
    if kind == "planet":
        ctx.arc(x, y, 30, 0, 2 * math.pi)
        glow(ctx, rgb, 2.5, 0.45, fill=False)
        ctx.save()
        ctx.translate(x, y)
        ctx.rotate(-0.35)
        ctx.scale(54, 12)
        ctx.arc(0, 0, 1, 0, 2 * math.pi)
        ctx.restore()
        glow(ctx, rgb, 2, 0.45, fill=False)
    elif kind == "moon":
        ctx.arc(x, y, 32, 0.6, 0.6 + math.pi * 1.25)
        ctx.arc_negative(x + 16, y - 8, 28, 0.6 + math.pi * 1.1, 0.75)
        ctx.close_path()
        glow(ctx, rgb, 2.5, 0.45, fill=False)
    elif kind == "pyramid":
        ctx.move_to(x - 70, HORIZON)
        ctx.line_to(x, HORIZON - 86)
        ctx.line_to(x + 70, HORIZON)
        ctx.move_to(x, HORIZON - 86)
        ctx.line_to(x + 22, HORIZON)
        glow(ctx, look["grid"], 2.5, 0.9, fill=False)
    elif kind == "ring":
        for r in (14, 26, 38):
            ctx.new_sub_path()
            ctx.arc(x, y, r, 0, 2 * math.pi)
        glow(ctx, rgb, 2, 0.3, fill=False)


def make_background(width, height, look):
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    ctx = cairo.Context(surface)
    ctx.scale(width / STAGE_W, height / STAGE_H)
    ctx.set_source_rgb(0.01, 0.012, 0.03)
    ctx.paint()
    rng = random.Random(4)
    for _ in range(70):
        ctx.arc(rng.uniform(0, STAGE_W), rng.uniform(0, HORIZON - 30), rng.uniform(0.8, 1.8), 0, 2 * math.pi)
        ctx.set_source_rgba(0.9, 0.9, 1.0, rng.uniform(0.25, 0.8))
        ctx.fill()
    for k in range(9):
        gy = HORIZON + (STAGE_H - HORIZON) * (k / 8) ** 1.9
        ctx.move_to(0, gy)
        ctx.line_to(STAGE_W, gy)
    for bx in range(-2400, 3700, 190):
        ctx.move_to(640, HORIZON)
        ctx.line_to(bx, STAGE_H)
    glow(ctx, look["grid"], 2, fill=False)
    draw_sky(ctx, look)
    return surface


def render(cfg, events, wav_paths, out_path, label, workdir, log=print, look_seed=0):
    """Render `events` to an MP4 at `out_path`. Returns the duration in seconds."""
    video = cfg["video"]
    width, height, fps = video["width"], video["height"], video["fps"]
    timed, total, audio = build_timeline(events, wav_paths, fps)
    audio_path = workdir / "mix.wav"
    write_wav(audio_path, audio)

    look = make_look(look_seed)
    background = make_background(width, height, look)
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    ctx = cairo.Context(surface)
    title = f"{cfg['show']['name']}  {label}"

    cmd = ["ffmpeg", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
           "-i", str(audio_path),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(video["crf"]), "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-movflags", "+faststart", "-shortest",
           str(out_path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    frames = int(total * fps)
    try:
        for frame in range(frames):
            t = frame / fps
            st = state_at(timed, t, fps)
            ctx.identity_matrix()
            ctx.set_source_surface(background, 0, 0)
            ctx.paint()
            ctx.scale(width / STAGE_W, height / STAGE_H)
            draw_tv(ctx, st, t, frame)
            if st["object"]:
                draw_object(ctx, st["object"], t)
            for who in ("DIAL", "MOTE", "BLIP", "CRUMB"):
                draw_character(ctx, who, st, t, frame, look["places"])
            text(ctx, title, 28, 40, 20, COLORS["TV"], 0.55)
            if st["speaker"]:
                lines = textwrap.wrap(f"{st['speaker']}: {st['caption']}", 78)[:2]
                for i, line in enumerate(lines):
                    text(ctx, line, 640, 668 + i * 32, 24, COLORS[st["speaker"]], center=True)
            surface.flush()
            pixels = np.frombuffer(surface.get_data(), dtype=np.uint8).reshape(height, width, 4)
            rgb = pixels[:, :, 2::-1]
            if st["glitch"]:                      # tear a few bands of the picture sideways
                rgb = rgb.copy()
                rng = random.Random(frame)
                for _ in range(7):
                    top = rng.randrange(0, height - 8)
                    band = rng.randrange(6, max(8, height // 14))
                    rgb[top:top + band] = np.roll(rgb[top:top + band], rng.randrange(-width // 8, width // 8), axis=1)
            proc.stdin.write(rgb.tobytes())
    finally:
        proc.stdin.close()
        code = proc.wait()
    if code != 0:
        raise RuntimeError("ffmpeg failed while encoding the episode")
    log(f"rendered {frames} frames, {total:.1f}s")
    return total
