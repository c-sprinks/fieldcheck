"""The beeps that say a card was read, and how loud they are."""

import math
import os
import struct
import subprocess
import wave

# (frequency in Hz, milliseconds) in a row. On a job, 180 ms at a quarter of full volume can't be heard. 2.5 kHz near
# full volume can, with silence in front because the amplifier needs time to wake up.
SOUNDS = {
    "good": [(0, 300), (2500, 150), (0, 120), (2500, 150), (0, 120), (2500, 150), (0, 200)],
    "again": [(0, 300), (1500, 350), (0, 200)],
    "bad": [(0, 300), (500, 900), (0, 200)],
}
RATE = 48000
PEAK = 28000
FADE = 240  # samples at each end of a tone, so it doesn't click

VOL_FILE = os.path.expanduser("~/.config/fieldcheck-volume")
VOLUMES = (("off", 0), ("low", 0.12), ("medium", 0.3), ("loud", 1.0))  # on top of the Zero's own volume setting


def volume():
    """The chosen volume, as a place in VOLUMES."""
    try:
        with open(VOL_FILE) as f:
            return max(0, min(len(VOLUMES) - 1, int(f.read())))
    except (OSError, ValueError):
        return 1


def next_volume():
    chosen = (volume() + 1) % len(VOLUMES)
    try:
        os.makedirs(os.path.dirname(VOL_FILE), exist_ok=True)
        with open(VOL_FILE, "w") as f:
            f.write(str(chosen))
    except OSError:
        pass
    beep("good")  # so the new level is heard


def tone(frequency, milliseconds):
    """One tone as 16-bit stereo samples."""
    count = RATE // 1000 * milliseconds
    samples = []
    for i in range(count):
        level = PEAK * min(1, i / FADE, (count - i) / FADE)
        value = int(level * math.sin(2 * math.pi * frequency * i / RATE))
        samples.append(struct.pack("<hh", value, value))
    return b"".join(samples)


def write_sound(path, kind):
    data = b"".join(tone(frequency, milliseconds) for frequency, milliseconds in SOUNDS[kind])
    with wave.open(path, "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(data)


def beep(kind):
    """Play one of SOUNDS without waiting for it."""
    level = VOLUMES[volume()][1]
    if not level:
        return
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    path = f"{env['XDG_RUNTIME_DIR']}/fieldcheck-{kind}.wav"
    try:
        if not os.path.exists(path):
            write_sound(path, kind)
        subprocess.Popen(
            ["pw-play", "--volume", str(level), path], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except OSError:
        pass  # no sound must never stop a read; the screen still shows it
