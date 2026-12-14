"""Split an agent reply into what Connor says and what it shows.

The agent is asked (VOICE_PROMPT) to open its final reply with <say>…</say> and to put everything that
reads better than it sounds after it, as markdown. A prompt alone does not hold the length (a 101-word
<say> came back in tests, ~30 s of speech), so the spoken part is also capped here. Agents that ignore
the protocol or never got it (Codex/Gemini after their first turn, --command, speaker-mode hooks) still
get a short spoken summary: the first sentences of the first prose paragraph, while the whole reply
goes to the screen.
"""
import re

SAY = re.compile(r"<say>(.*?)(?:</say>|\n\s*\n|\Z)", re.S | re.I)    # unclosed: ends at a blank line
SAY_TAG = re.compile(r"</?say>", re.I)
MAX_WORDS = 45                 # ~15 s of speech at 195 wpm; longer spoken parts are cut at a sentence
SENTENCE = re.compile(r"(?<=[.!?…])\s+(?=[¿¡\"“(]?[A-ZÁÉÍÓÚÑ0-9])")
# Lines that are not prose: headings, list items, tables, fences, quotes, indented code.
NOT_PROSE = re.compile(r"^\s*(#|[-*+•]\s|\d+[.)]\s|\||```|~~~|>)|^    ")
# The spoken part already points at the detail or offers more: Connor adds nothing.
POINTS = re.compile(r"pantalla|te (dejo|dejé|paso|pasé|muestro)|ah[ií] (ten[eé]s|va|te)|abajo|"
                    r"on screen|below|here'?s|i'?ve (put|left)|\?\s*$", re.I)
# Said after the spoken part when there is real detail to look at.
SHOWN = {"es": ["Te dejo el detalle en pantalla.", "El resto te lo dejo en pantalla.",
                "Tenés el detalle en pantalla."],
         "en": ["The details are on screen.", "I left the rest on screen."]}


class Reply:
    """spoken: what to read aloud (capped). said: the agent's whole spoken part, printed as Connor's
    line ('' when the reply had no spoken part of its own). detail: markdown for the screen ('' if none)."""

    def __init__(self, spoken, said, detail):
        self.spoken, self.said, self.detail = spoken, said, detail

    def __repr__(self):
        return f"Reply(spoken={self.spoken!r}, said={len(self.said)} chars, detail={len(self.detail)} chars)"


def split(text):
    text = (text or "").strip()
    m = SAY.search(text)
    if m:
        said = " ".join(m.group(1).split())
        detail = SAY_TAG.sub("", text[:m.start()] + text[m.end():]).strip()
        return Reply(cap(said), said, detail)
    return _fallback(SAY_TAG.sub("", text))


def _fallback(text):
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    prose = next((b for b in blocks if not any(NOT_PROSE.match(l) for l in b.splitlines())), "")
    if prose == text and len(text.split()) <= MAX_WORDS:
        return Reply(text, text, "")               # already short spoken prose: nothing to show
    return Reply(cap(" ".join(prose.split()), sentences=2), "", text)


def cap(spoken, sentences=3):
    """The first sentences of `spoken` that fit MAX_WORDS. A closing offer or pointer ("¿querés que te
    cuente cómo?") is always kept; a single endless sentence is cut at MAX_WORDS words."""
    parts = [p for p in SENTENCE.split(" ".join(spoken.split())) if p]
    head = []
    for s in parts:
        if head and (len(head) >= sentences or len(" ".join(head + [s]).split()) > MAX_WORDS):
            break
        head.append(s)
    if len(head) < len(parts) and POINTS.search(parts[-1]):
        head.append(parts[-1])
    words = " ".join(head).split()
    if len(words) > MAX_WORDS + 15:
        return " ".join(words[:MAX_WORDS]).rstrip(",;:") + "…"
    return " ".join(head)


def to_say(reply, lang, pick):
    """The text to read aloud: the spoken part, plus a pointer to the screen when there is real detail
    (small notes are shown silently). pick(SHOWN, lang) chooses the pointer phrase."""
    if reply.detail and _substantial(reply.detail) and not POINTS.search(reply.spoken):
        return f"{reply.spoken} {pick(SHOWN, lang)}".strip()
    return reply.spoken


def _substantial(detail):
    """Worth pointing at: code, a table, a diagram, a list, or more than a couple of lines."""
    return bool(re.search(r"```|^\s*\||^\s*([-*+]|\d+[.)])\s", detail, re.M)) or len(detail) > 280
