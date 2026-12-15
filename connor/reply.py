"""Split an agent reply into what Connor says and what it shows.

The agent is asked (VOICE_PROMPT) to open its final reply with <say>…</say> and to put everything that
reads better than it sounds after it, as markdown. The spoken part is read whole: the user wants all of
it, and capping it cut answers short. Agents that ignore
the protocol or never got it (Codex/Gemini after their first turn, --command, a resumed session) are
read whole too, minus code and tables. Speaker-mode hooks ask for the short summary instead (the first
sentences of the first prose paragraph): there the user is looking at the reply.
"""
import re

SAY = re.compile(r"<say>(.*?)(?:</say>|\n\s*\n|\Z)", re.S | re.I)    # unclosed: ends at a blank line
SAY_TAG = re.compile(r"</?say>", re.I)
MAX_WORDS = 45                 # ~15 s of speech at 195 wpm: the fallback summary of a reply with no <say>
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
    """spoken: what to read aloud. said: the agent's whole spoken part, printed as Connor's
    line ('' when the reply had no spoken part of its own). detail: markdown for the screen ('' if none)."""

    def __init__(self, spoken, said, detail, whole=False):
        self.spoken, self.said, self.detail = spoken, said, detail
        self.whole = whole          # spoken is the detail itself, read aloud in full

    def __repr__(self):
        return f"Reply(spoken={self.spoken!r}, said={len(self.said)} chars, detail={len(self.detail)} chars)"


def split(text, whole=True):
    """whole=False: a reply with no <say> gets the short summary instead of being read in full."""
    text = (text or "").strip()
    m = SAY.search(text)
    if m:
        said = " ".join(m.group(1).split())
        detail = SAY_TAG.sub("", text[:m.start()] + text[m.end():]).strip()
        return Reply(said, said, detail)
    return _fallback(SAY_TAG.sub("", text), whole)


def _fallback(text, whole=True):
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    prose = next((b for b in blocks if not any(NOT_PROSE.match(l) for l in b.splitlines())), "")
    if prose == text and len(text.split()) <= MAX_WORDS:
        return Reply(text, text, "")               # already short spoken prose: nothing to show
    if whole:
        return Reply(text, "", text, whole=True)   # the speech layer drops code, tables and markup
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
    (small notes are shown silently). pick(SHOWN, lang) chooses the pointer phrase. A reply read whole
    only points at what cannot be read: code and tables."""
    if reply.whole:
        unread = re.search(r"```|^\s*\|", reply.detail, re.M)
        return f"{reply.spoken}\n\n{pick(SHOWN, lang)}" if unread else reply.spoken
    if reply.detail and _substantial(reply.detail) and not POINTS.search(reply.spoken):
        return f"{reply.spoken} {pick(SHOWN, lang)}".strip()
    return reply.spoken


def _substantial(detail):
    """Worth pointing at: code, a table, a diagram, a list, or more than a couple of lines."""
    return bool(re.search(r"```|^\s*\||^\s*([-*+]|\d+[.)])\s", detail, re.M)) or len(detail) > 280
