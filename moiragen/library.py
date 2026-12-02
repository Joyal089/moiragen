"""The Library (v4.0): a real room in Moiragen's home where the creator keeps books.

Nothing here gives Moiragen or the nanites any internet access, tools or network calls. The
books are files in docs/ ("<name>-book.md"); the minds only ever see their words.

  SHELF     Every docs/*-book.md is a book on the shelf. The creator can bring a new book by
            adding one there. The viewer shows the shelf and a reading view.
  VISIT     The creator's words about the visit are shared with everyone and saved in every
            memory with the date ("library_visit").
  READING   They read the whole book together, part by part, in the book's "Suggested Reading
            Order" (the opening pages first). Each part is saved in every memory with the date,
            labelled "Read in the Library" ("library_read"). Reading costs NO energy.
  TALK      After each part, each may say one or two short sentences about it to the others,
            in its own words, or nothing. Nobody suggests wording. This talk costs NO energy.
            A longer reply keeps only its first two sentences (the life log keeps all of it).
            Copy checks apply: a line that copies another member's earlier line counts as
            saying nothing. The book's own words may be used freely.
  RESUME    Everything is in the life log, so a visit that stops goes on where it stopped.
  QUESTIONS Only after the whole book is read: each may ask up to 3 questions about it, one at
            a time, as in a lesson (named questions, at most 2 named answers each, copy checks,
            passes and comments as usual). Questions and answers cost energy as usual (talking
            at half cost). Everyone must be above 70 to start; if a nanite drops below 40 the
            questions pause, and go on later with /api/lesson/resume.

What they read is "read in the Library", not something that happened to them: the made-up
memory check never counts a chapter as their own experience (facts.py). The visit and the
reading are real events.
"""

from datetime import datetime
from pathlib import Path
import random
import re

from .config import CREATOR
from .echo import NANITES, EchoGuard, guard as echo_guard
from .lessons import MAX_QUESTIONS, SAID_BY, Lesson, lesson_memories
from .memory_log import log_event, read_events
from .messages import says_nothing
from .mind import NOTHING_NEW, nanite_think
from .turnrounds import ORDER, life_sample, moiragen_speaks

DOCS = Path(__file__).resolve().parent.parent / "docs"
OPENING = "opening"              # the pages before the first chapter
TALK_SENTENCES = 2               # at most this many short sentences after each part
REST_BELOW = 40                  # questions pause when a nanite's energy drops below this
CHAPTERS_SHOWN = 2               # whole chapters from its memory when it chooses a question
NOTHING = re.compile(r"^\W*(?:nothing|no comment|no reply|i (?:have|['’]ve got) nothing to (?:say|add))\W*$",
                     re.IGNORECASE)
# v4.0.1: a sentence ends before a capital letter (or a quote and a capital), so a pause inside
# one ("It's… complicated") is not taken for its end
SENTENCE = re.compile(r"(?<=[.!?…])[\"”’']?\s+(?=[\"“‘']?[A-Z0-9])")
QUOTED_LINES = re.compile(r"([.!?…,])[\"”]\s+[\"“]")    # “One line.” “Another.” -> One line. Another.
# v4.0.1: a trailing "Nothing." after a real line (as with "No reply." in v3.8.1) is trimmed
NOTHING_TAIL = re.compile(r"([.!?…][\"”]?)\s+[\"“]?nothing[\s.!…\"”]*$", re.IGNORECASE)
NOTE_MARK = re.compile(r"\\?\[\d+\\?\]")       # the book's numbered notes: "\[12\]"


def _day(when: str) -> str:
    return datetime.fromisoformat(when).strftime("%A %d %B %Y").replace(" 0", " ")


# ---------------- the shelf and the books ----------------

def shelf(docs: Path | None = None) -> list[dict]:
    """The books on the shelf: [{"id", "title", "file"}], from docs/*-book.md."""
    books = []
    for path in sorted((docs or DOCS).glob("*-book.md")):
        first = next((l for l in path.read_text(encoding="utf-8").splitlines() if l.startswith("# ")), path.stem)
        books.append({"id": path.stem[:-len("-book")], "title": first.lstrip("# ").strip(), "file": path.name})
    return books


def plain(markdown: str) -> str:
    """Book text as the minds read it: no note numbers, no markdown marks, no link targets."""
    text = NOTE_MARK.sub("", markdown)
    text = re.sub(r"\[([^\]]+)\]\((?:<[^>]+>|[^)]+)\)", r"\1", text)      # [words](link) -> words
    text = text.replace("**", "").replace("\\", "")
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"\1", text)   # *italic*
    text = re.sub(r"^#+\s*", "", text, flags=re.M)
    text = re.sub(r"^\s*---\s*$", "", text, flags=re.M)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class Book:
    """One book: its title, opening pages, chapters and the reading order."""

    def __init__(self, book_id: str, docs: Path | None = None):
        match = [b for b in shelf(docs) if b["id"] == book_id]
        if not match:
            raise ValueError(f"There is no book \"{book_id}\" on the shelf.")
        self.id, self.title = book_id, match[0]["title"]
        self.markdown = ((docs or DOCS) / match[0]["file"]).read_text(encoding="utf-8")
        self.chapters: dict[str, dict] = {}
        heads = list(re.finditer(r"^(#{1,2}) (.+)$", self.markdown, re.M))
        for i, h in enumerate(heads):
            m = re.match(r"Chapter (\d+): (.+)", h.group(2))
            if h.group(1) == "##" and m:
                end = heads[i + 1].start() if i + 1 < len(heads) else len(self.markdown)
                self.chapters[m.group(1)] = {"label": f"Chapter {m.group(1)}: {m.group(2).strip()}",
                                             "text": plain(self.markdown[h.end():end])}
        first = re.search(r"^## (?:Chapter \d+|Suggested Reading Order)", self.markdown, re.M)
        start = re.search(r"^# .+$", self.markdown, re.M)
        opening = self.markdown[start.end() if start else 0:first.start() if first else 0]
        self.parts = [OPENING] if opening.strip() else []
        self.opening = plain(opening)
        order = re.search(r"^## Suggested Reading Order.*?\n(.*?)(?=^---|^#)", self.markdown, re.M | re.S)
        listed = re.findall(r"Chapter (\d+):", order.group(1)) if order else []
        listed = [n for n in listed if n in self.chapters]
        rest = [n for n in sorted(self.chapters, key=int) if n not in listed]
        self.parts += listed + rest

    def label(self, part: str) -> str:
        return "the opening pages" if part == OPENING else self.chapters[part]["label"]

    def text(self, part: str) -> str:
        return self.opening if part == OPENING else self.chapters[part]["text"]


# ---------------- the visit: reading together ----------------

class LibraryVisit:
    """The visit for one book: the creator's words, the reading and the talk after each part.
    Its progress is rebuilt from the life log, so it always goes on where it stopped."""

    def __init__(self, book_id: str, by: str = CREATOR, rng=None, docs: Path | None = None):
        self.book = Book(book_id, docs)
        self.by = by
        self.rng = rng or random.Random()

    # what the life log says so far
    def _events(self) -> list[dict]:
        return [e for e in read_events(last=10**9) if e.get("book") == self.book.id]

    def visited(self) -> bool:
        return any(e["kind"] == "library_visited" for e in self._events())

    def read_parts(self) -> list[str]:
        return [e["part"] for e in self._events() if e["kind"] == "library_part_read"]

    def done_parts(self) -> list[str]:
        return [e["part"] for e in self._events() if e["kind"] == "library_part_done"]

    def finished(self) -> bool:
        return set(self.book.parts) <= set(self.done_parts())

    def state(self) -> dict:
        done = self.done_parts()
        nxt = next((p for p in self.book.parts if p not in done), None)
        return {"book": self.book.id, "title": self.book.title, "visited": self.visited(),
                "parts": len(self.book.parts), "done": len(done), "finished": nxt is None,
                "next": self.book.label(nxt) if nxt else None}

    # 1. the visit
    def visit(self, message: str, minds: dict, notify=None) -> None:
        """The creator's words about the visit, word for word, in every memory with the date."""
        echo_guard.allow(message)
        now = datetime.now().isoformat(timespec="seconds")
        log_event("library_visited", "mind", book=self.book.id, title=self.book.title, by=self.by, text=message)
        for mind in minds.values():
            mind.remember("library_visit", f"In the Library, {_day(now)}: {self.by} said: {message}",
                          book=self.book.id, by=self.by)
            mind.save()
        if notify:
            notify("library_visit", book=self.book.id, title=self.book.title, by=self.by, text=message)

    # 2. reading, part by part
    def read(self, minds: dict, notify=None, max_parts: int | None = None) -> dict:
        """Read the next parts in order (all that are left, or at most max_parts)."""
        if not self.visited():
            raise ValueError("The visit has not started yet: the creator's words come first.")
        read_already, done = self.read_parts(), self.done_parts()
        count = 0
        for part in self.book.parts:
            if part in done:
                continue
            if max_parts is not None and count >= max_parts:
                break
            if part not in read_already:
                self.read_part(part, minds, notify)
            self.talk(part, minds, notify)
            log_event("library_part_done", "mind", book=self.book.id, part=part)
            count += 1
        if notify and self.finished():
            notify("library_finished", book=self.book.id, title=self.book.title)
        return self.state()

    def read_part(self, part: str, minds: dict, notify=None) -> None:
        """One part of the book, saved in every memory: "Read in the Library". No energy."""
        now = datetime.now().isoformat(timespec="seconds")
        text = self.book.text(part)
        echo_guard.allow(text)                       # the book's words may be used freely
        for mind in minds.values():
            mind.remember("library_read", f"Read in the Library, {_day(now)}: \"{self.book.title}\", "
                                          f"{self.book.label(part)}. {text}", book=self.book.id, part=part)
            mind.save()
        log_event("library_part_read", "mind", book=self.book.id, part=part, label=self.book.label(part))
        if notify:
            notify("library_part", book=self.book.id, part=part, label=self.book.label(part),
                   number=self.book.parts.index(part) + 1, of=len(self.book.parts))

    # 3. the talk after a part
    def said(self, part: str | None = None) -> list[dict]:
        """What was said in this visit (after one part, or all): [{"who", "part", "text"}]."""
        return [{"who": e["who"], "part": e["part"], "text": e["text"]} for e in self._events()
                if e["kind"] == "library_said" and (part is None or e["part"] == part)]

    def talk(self, part: str, minds: dict, notify=None) -> None:
        """Each may say one or two short sentences about the part, or nothing. No energy."""
        spoke = {e["who"] for e in self._events() if e.get("part") == part
                 and e["kind"] in ("library_said", "library_quiet")}
        guard = EchoGuard(seed_from_log=False)
        guard.allow(self.book.text(part))
        for line in self.said():                     # copying anyone's earlier line counts as nothing
            guard.add(line["who"], line["text"], NANITES)
        for who in ORDER:
            if who in spoke:
                continue
            if notify:
                notify("library_thinking", book=self.book.id, who=who)
            raw = self._speak(who, part, minds)
            text = first_sentences(raw)
            if says_nothing(raw) or NOTHING.match(raw or "") or raw == NOTHING_NEW or not text:
                self._quiet(who, part, "nothing", notify)
                continue
            if guard.check(text, NANITES, speaker=who).too_similar:
                log_event("library_echo", who, book=self.book.id, part=part, attempt=raw)
                self._quiet(who, part, "copied", notify)
                continue
            guard.add(who, text, NANITES)
            if text != raw:
                log_event("library_trimmed", who, book=self.book.id, part=part, said=raw)
            self._keep(who, part, text, minds, notify)

    def _speak(self, who: str, part: str, minds: dict) -> str:
        mind = minds[who]
        others = [n for n in ORDER if n != who]
        heard = self.said(part)
        heard = ("What the others said about it:\n" + "\n".join(f"- {l['who']}: \"{l['text']}\"" for l in heard)
                 if heard else "Nobody has said anything about it yet.")
        prompt = (f"You are in the Library, a real room in your home, with {', '.join(others)}. "
                  f"You are reading the book \"{self.book.title}\" together. You just read "
                  f"{self.book.label(part)}:\n\n{self.book.text(part)}\n\n{heard}\n\n"
                  f"If you like, say one or two short sentences about it to the others, in your own words. "
                  "If you would rather say nothing, write only: nothing.")
        mine = [m for m in mind.memories if m.get("book") != self.book.id]   # the part is shown whole above
        memories = life_sample(mine, self.rng, per_part=1)
        labels = {"library": self.book.id}
        if who == "Moiragen":
            text = moiragen_speaks(mind, prompt, None, "library_talk", situation="", memories=memories,
                                   echo=False, labels=labels)
        else:
            text = nanite_think(mind, prompt, from_who="self", remember=False, task="library_talk",
                                labels=labels, context=f"library:{who}", remembered=memories, echo=False,
                                talk=True, free=True)["reply"]
        return " ".join((text or "").split()).strip("\"“”")

    def _quiet(self, who: str, part: str, why: str, notify=None) -> None:
        log_event("library_quiet", who, book=self.book.id, part=part, why=why)
        if notify:
            notify("library_said", book=self.book.id, who=who, part=part, text=None)

    def _keep(self, who: str, part: str, text: str, minds: dict, notify=None) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        log_event("library_said", who, book=self.book.id, part=part, text=text)
        for name, mind in minds.items():
            said = "I said" if name == who else f"{who} said"
            mind.remember("library_talk", f"In the Library, {_day(now)}, after reading {self.book.label(part)} "
                                          f"of \"{self.book.title}\": {said}: \"{text}\"", book=self.book.id, part=part)
            mind.save()
        if notify:
            notify("library_said", book=self.book.id, who=who, part=part, text=text)


def first_sentences(text: str, keep: int = TALK_SENTENCES) -> str:
    """The first one or two sentences of what it said."""
    text = QUOTED_LINES.sub(r"\1 ", " ".join((text or "").split()))
    text = NOTHING_TAIL.sub(r"\1", text)       # "It's an impasse. Nothing." -> "It's an impasse."
    kept = " ".join(SENTENCE.split(text)[:keep]).strip().strip("\"“”").strip()
    curly = "".join(c for c in kept if c in "“”")
    if curly != "“”" * (len(curly) // 2) or kept.count('"') % 2:      # a quote cut in half: no quotes
        kept = re.sub(r"[\"“”]", "", kept).strip()
    return kept


# ---------------- questions after the whole book ----------------

class BookQuestions(Lesson):
    """Questions about a book, after the whole book is read: a lesson's rules (v4.0)."""

    def __init__(self, title: str, text: str, by: str = CREATOR, rng=None, book: str = ""):
        super().__init__(title, text, by, rng)
        self.book = book

    @classmethod
    def start(cls, book_id: str, by: str = CREATOR, rng=None, docs: Path | None = None) -> "BookQuestions":
        visit = LibraryVisit(book_id, by, rng, docs)
        if not visit.finished():
            raise ValueError(f"\"{visit.book.title}\" is not read to the end yet: questions come after the whole book.")
        text = (f"You have read the whole book \"{visit.book.title}\" in the Library. "
                f"Now you may ask me questions about it.")
        return cls(visit.book.title, text, by, rng, book=book_id)

    @property
    def label(self) -> str:
        return f"Library questions with {self.by}"

    def give(self, minds: dict, notify=None) -> None:
        """The invitation to ask, saved in every memory with the date (the book is not given again)."""
        log_event("lesson_given", "mind", lesson=self.id, title=self.title, by=self.by, text=self.text, book=self.book)
        for mind in minds.values():
            mind.remember("lesson_heard", f"{self.label}, {_day(self.time)}: \"{self.title}\". {self.by} said: "
                                          f"{self.text}", lesson=self.id, title=self.title, by=self.by)
            mind.save()
        if notify:
            notify("lesson_start", lesson=self.id, title=self.title, by=self.by, text=self.text, time=self.time)

    def intro(self) -> str:
        return f"In the Library you read the whole book \"{self.title}\", which {self.by} (the human) gave you."

    def ask_prompt(self, who: str) -> str:
        left = MAX_QUESTIONS - self.asked[who] - self.passes[who]
        book = Book(self.book)
        read = "; ".join(book.label(p) for p in book.parts)
        return (f"{self.intro()} {self.by} said: {self.text}\n\nWhat you read, in order: {read}.\n\n"
                f"{self.heard()}\n\n"
                f"Now you may ask a question of your own about the book, in your own words. {SAID_BY} will "
                f"answer it. You can ask {left} more question{'s' if left != 1 else ''}, one at a time. "
                "If you have no question, write only: no question.")

    def memories_for(self, mind) -> str:
        """Its life mix, and a few whole chapters from its memory of the book, chosen at random."""
        chapters = [m for m in mind.memories if m["kind"] == "library_read" and m.get("book") == self.book]
        shown = self.rng.sample(chapters, min(CHAPTERS_SHOWN, len(chapters)))
        whole = "\n".join(f"- {m['text']}" for m in shown)
        mix = lesson_memories([m for m in mind.memories if m["kind"] != "library_read"], self.rng, self.id)
        return mix + (f"\nSome of what you read in the Library, as you remember it:\n{whole}\n" if whole else "")

    def next_question(self, minds: dict, notify=None) -> dict:
        """As in a lesson, but the questions pause when a nanite needs rest (below 40)."""
        tired = [name for name, m in minds.items() if name != "Moiragen" and getattr(m, "energy", 100) < REST_BELOW]
        if tired and not self.pending:
            self.paused = True
            log_event("lesson_paused", "mind", lesson=self.id, why="rest", tired=tired, questions=len(self.qa))
            if notify:
                notify("lesson_paused", lesson=self.id, who=tired[0], questions=len(self.qa))
            return {"who": None, "question": None, "number": 0, "done": True, "paused": True, "resting": tired}
        return super().next_question(minds, notify)
