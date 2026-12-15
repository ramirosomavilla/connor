"""Barge-in: tell the user talking over Connor from Connor's own voice coming back through the speakers.

Connor knows exactly what it is playing (the 16 kHz PCM it rendered with `say -o`), so for each 30 ms
mic frame it can predict the loudest echo that audio can produce: gain * (the loudest reference frame
in the last TAIL frames, DELAY frames ago). A frame is the user's when the mic is MARGIN times louder
than that and above an absolute bar (1% of full scale, or NOISE_K times the room's noise floor measured
while Connor is silent: music from another app or a fan must not look like the user); 4 of the last 6
such frames is an onset. Measured offline on real speaker->mic recordings with 3 of 4: onset 90-270 ms
after the user starts; in use, 3 of 4 still fired on loud echoed syllables, and 4 of 6 costs ~30-60 ms
more (a quiet first word may be missed: the next one fires). Near full volume the echo is as loud as the user (~0 dB SNR) and some onsets are
missed; the watch-mode name windows and the keyboard are the backstops.

DELAY (afplay start plus mic latency: 150-180 ms on a quiet MacBook, 420-540 ms seen in use, varying by
~100 ms between playbacks) is measured 1.5 s into each playback as the lag where the mic and reference
envelopes correlate best. Each playback starts with the last one's delay, and the echo may come up to
LEAD frames earlier than that (afplay started faster): the prediction also covers those frames, or the
first syllables of a line read as the user. The gain tracks the system volume (0.013 at
volume 19, 0.09 at 63, 0.18-0.2 later in use), so it is learnt from the mic/reference ratio while Connor talks (the GAIN_PCT
percentile over every frame: the reference side is the loudest frame of a window, so the ratio runs low
and the median left loud syllables over the bar), kept across playbacks and saved in LEARNT, so a fresh
Connor starts from it instead of the default. MARGIN adapts:
each onset that turns out to be echo or noise raises it, each real one brings it back toward 1.8.
"""
import collections
import json
import math
import os
import threading
import time

from .listen import rms

FRAME = 480                 # samples per 30 ms frame at 16 kHz
TAIL = 8                    # 240 ms of room reverb after each reference frame
LEAD = 3                    # the echo may come 90 ms earlier than the delay says
MARGIN, MARGIN_MAX = 1.8, 2.6     # measured: below 1.8 Connor's own voice starts to trigger it
FLOOR_BAR = 300             # absolute level a user frame must pass (~1% of full scale)...
NOISE_K = 3                 # ...and this many times the room's noise floor
NOISE_SPAN = 50             # the noise floor is the quietest frame of the last 1.5 s with Connor silent
ONSET_K, ONSET_N = 4, 6     # 4 of the last 6 frames (~120-180 ms): 3 of 4 let a loud echoed syllable through
DEFAULT_DELAY, MAX_DELAY = 16, 24   # 13-18 measured in use on a MacBook; a line shorter than FIT_AT never refits it
GAIN = 0.25                 # starting echo gain (mic / reference): on the safe, loud side (0.18-0.2 learnt in use)
GAIN_PCT = 0.65             # percentile of the mic/reference ratios taken as the gain
FIT_AT = 50                 # frames into a playback when the delay is measured
LOG = os.path.expanduser("~/.local/state/connor/bargein.log")
LEARNT = os.path.join(os.path.dirname(LOG), "echo.json")   # gain and delay, kept across restarts


class EchoGate:
    def __init__(self):
        self.gain = GAIN
        self.margin = MARGIN
        self.misses = 0                                # false onsets in a row
        self.ratios = collections.deque(maxlen=200)    # mic / reference while Connor talks
        self.quiet = collections.deque(maxlen=NOISE_SPAN)   # mic levels while Connor is silent
        self.noise = 0.0                               # the room's noise floor: their minimum
        self.bar = FLOOR_BAR
        self.delay = DEFAULT_DELAY
        self.ref = None
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        """The gain and delay the last Connor learnt: a fresh start with the defaults misread its first lines."""
        try:
            with open(LEARNT, encoding="utf-8") as f:
                data = json.load(f)
            self.gain = min(1.0, max(0.005, float(data["gain"])))
            self.delay = min(MAX_DELAY - 1, max(0, int(data["delay"])))
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _save(self):
        try:
            os.makedirs(os.path.dirname(LEARNT), exist_ok=True)
            with open(LEARNT + ".part", "w", encoding="utf-8") as f:
                json.dump({"gain": self.gain, "delay": self.delay}, f)
            os.replace(LEARNT + ".part", LEARNT)
        except OSError:
            pass

    def start(self, ref_pcm):
        """Connor started playing ref_pcm (16 kHz s16le mono) now. Returns a token for stop()."""
        ref = [rms(ref_pcm[i:i + FRAME * 2]) for i in range(0, len(ref_pcm) - FRAME * 2 + 1, FRAME * 2)]
        with self._lock:
            self.ref, self.mic = ref, []
            self.bar = max(FLOOR_BAR, NOISE_K * self.noise)
            self.flags = collections.deque(maxlen=ONSET_N)
        return ref

    def stop(self, token):
        """That playback ended (a newer one may have started already: then this does nothing)."""
        with self._lock:
            if token is not None and self.ref is token:
                self.ref = None
                if len(self.ratios) >= 20:            # learnt from this or an earlier playback
                    self._save()

    def idle(self, frame):
        """A mic frame captured while Connor is silent: it keeps the room's noise floor up to date."""
        self.quiet.append(rms(frame))
        self.noise = min(self.quiet)

    def _pred(self, i):
        j = i - self.delay
        if j + LEAD < 0 or j - TAIL >= len(self.ref):
            return 0.0
        return max(self.ref[max(0, j - TAIL):min(j + LEAD + 1, len(self.ref))] or [0.0])

    def _fit_delay(self):
        """Output latency = the lag where mic and reference envelopes (log scale) correlate best."""
        def corr(d):
            pairs = [(math.log1p(self.ref[i]), math.log1p(self.mic[i + d]))
                     for i in range(len(self.mic) - d) if i < len(self.ref)]
            if len(pairs) < 2:
                return -1.0
            mx = sum(p[0] for p in pairs) / len(pairs)
            my = sum(p[1] for p in pairs) / len(pairs)
            num = sum((x - mx) * (y - my) for x, y in pairs)
            den = math.sqrt(sum((x - mx) ** 2 for x, _ in pairs) * sum((y - my) ** 2 for _, y in pairs)) or 1
            return num / den
        self.delay = max(range(MAX_DELAY), key=corr)

    def feed(self, frame):
        """One mic frame captured while Connor plays. True at the user's onset."""
        with self._lock:
            if self.ref is None:
                return False
            level = rms(frame)
            self.mic.append(level)
            i = len(self.mic) - 1
            if i == FIT_AT:
                self._fit_delay()
            p = self._pred(i)
            user = level > self.margin * (self.gain * p + 30) and level > self.bar
            if p > 50 and i > FIT_AT:                  # only once the delay is known: before, the
                self.ratios.append(level / p)          # prediction can run ahead of the echo
                if len(self.ratios) >= 20:
                    self.gain = sorted(self.ratios)[int(len(self.ratios) * GAIN_PCT)]
            self.flags.append(user)
            if sum(self.flags) < ONSET_K:
                return False
            self.flags.clear()
            return True

    def judged(self, real, transcript=""):
        """The confirm step decided whether the last onset was the user (real) or echo/noise."""
        self.margin = max(MARGIN, self.margin - 0.1) if real else min(MARGIN_MAX, self.margin + 0.2)
        self.misses = 0 if real else self.misses + 1
        if self.misses >= 3:                  # the learnt gain went wrong: start over from a safe one
            self.gain, self.misses = max(GAIN, self.gain), 0
            self.ratios.clear()
        try:
            os.makedirs(os.path.dirname(LOG), exist_ok=True)
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{'user' if real else 'echo'}\tdelay={self.delay}"
                        f"\tgain={self.gain:.3f}\tmargin={self.margin:.1f}\t{transcript!r}\n")
        except OSError:
            pass
