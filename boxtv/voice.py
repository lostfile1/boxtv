"""Turn spoken lines into WAV files with Zack, one file per line."""
import shutil
import subprocess
import wave

import numpy as np

RATE = 22050


class VoiceError(RuntimeError):
    pass


def read_wav(path):
    """Return mono float32 samples at RATE."""
    with wave.open(str(path), "rb") as wf:
        if wf.getsampwidth() != 2:
            raise VoiceError(f"{path}: expected 16-bit audio")
        rate, channels = wf.getframerate(), wf.getnchannels()
        data = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if rate != RATE:
        idx = np.linspace(0, len(data) - 1, int(len(data) * RATE / rate))
        data = np.interp(idx, np.arange(len(data)), data).astype(np.float32)
    return data


def write_wav(path, samples):
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(pcm.tobytes())


def _beep(text, settings, path):
    """Test voice with no Zack installed: one square-wave blip per syllable-ish chunk."""
    pitch = float(settings.get("pitch", 110))
    speed = float(settings.get("speed", 1.0))
    out = []
    for word in text.split():
        for i in range(max(1, len(word) // 3)):
            n = int(RATE * 0.11 / speed)
            t = np.arange(n) / RATE
            freq = pitch * (1.0 + 0.12 * ((ord(word[min(i * 3, len(word) - 1)]) % 5) - 2))
            out.append(0.35 * np.sign(np.sin(2 * np.pi * freq * t)) * np.linspace(1, 0.3, n))
        out.append(np.zeros(int(RATE * 0.06 / speed)))
    write_wav(path, np.concatenate(out).astype(np.float32))


def speak(cfg, who, text, path):
    """Write `text` in character `who`'s voice to `path`."""
    voice = cfg["voice"]
    settings = voice.get(who, {})
    exe = voice["zack"]
    if exe == "beep":
        return _beep(text, settings, path)
    if not shutil.which(exe):
        raise VoiceError(f"Zack not found at '{exe}'. Set [voice] zack in config.toml to its full path.")
    cmd = [exe, "--bits", str(voice["bits"]), "--rate", str(RATE)]
    for key in ("pitch", "speed", "mouth", "throat"):
        if key in settings:
            cmd += [f"--{key}", str(settings[key])]
    if settings.get("monotone"):
        cmd.append("--monotone")
    cmd += ["-o", str(path), text.lstrip("-")]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise VoiceError(f"Zack failed on '{text}': {result.stderr.strip() or result.stdout.strip()}")
