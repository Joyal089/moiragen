"""Step 38 check (v4.0): the Library.

  1. The shelf: every docs/*-book.md is a book. The awareness book has its opening pages and
     all 26 chapters, in its "Suggested Reading Order"; the text they read has no note numbers
     or markdown marks.
  2. Everyone knows the Library is a real room in their home (nanites and Moiragen).
  3. The visit: the creator's words go into every memory with the date. Each part read is
     saved in every memory, labelled "Read in the Library". Reading and the talk after each
     part cost NO energy. A reply keeps at most two sentences; "nothing" is silence; a line
     that copies another member's earlier line counts as saying nothing.
  4. A visit that stops goes on where it stopped (from the life log), never reading a part twice.
  5. The made-up check: a chapter read is not something that happened to them, unless the
     claim is about reading.
  6. Questions only after the whole book; they cost energy as usual; below 40 they pause; a
     paused session is rebuilt from the life log as Library questions.
  7. The journal has lines for the visit and the talk; part_of_life calls it "the Library".

Uses a stand-in for the brain (no Ollama needed) and a throwaway memory folder.
Run from the project folder:
    .venv\\Scripts\\python.exe tests\\step38_library_check.py
"""

import os
import random
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ["MEMORY_DIR"] = tempfile.mkdtemp(prefix="moiragen_test_")
os.environ["CREATOR_NAME"] = "Rowan"     # a stand-in name; the real one stays in the local .env
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moiragen import mind as mind_mod, turnrounds
from moiragen.facts import claim_is_supported
from moiragen.journal import render
from moiragen.lessons import Lesson
from moiragen.library import BookQuestions, Book, LibraryVisit, first_sentences, plain, shelf
from moiragen.memory_log import read_events
from moiragen.mind import build_system_prompt
from moiragen.mother import Moiragen
from moiragen.nanite import load_all
from moiragen.turnrounds import part_of_life

VISIT = "Today I took you to the Library, a new room in your home, and gave you your first book to read."
TALKING = "say one or two short sentences about it"
ASKING = "Now you may ask a question of your own"


class Brain:
    """Scripted talk after each part, and questions afterwards."""

    def __init__(self, talk, questions=None):
        self.talk = {k: list(v) for k, v in talk.items()}
        self.questions = {k: list(v) for k, v in (questions or {}).items()}
        self.prompts = []

    def __call__(self, messages, temperature=0.7, max_tokens=300, system=None, repeat_penalty=None):
        system, user = system or "", messages[-1]["content"]
        me = "Moiragen" if system.startswith("You are Moiragen") else system.split(",")[0].replace("You are ", "")
        self.prompts.append({"who": me, "user": user, "system": system})
        if TALKING in user:
            mine = self.talk.get(me) or []
            return {"text": mine.pop(0) if mine else "nothing", "seconds": 0.01, "waited": 0}
        if ASKING in user:
            mine = self.questions.get(me) or []
            return {"text": mine.pop(0) if mine else "no question", "seconds": 0.01, "waited": 0}
        return {"text": "Quietly thinking.", "seconds": 0.01, "waited": 0}


# ---------------- 1. the shelf and the book ----------------
books = shelf()
assert any(b["id"] == "awareness" for b in books), books
book = Book("awareness")
assert book.title.startswith("The Little Library of Awareness"), book.title
assert len(book.parts) == 27 and book.parts[0] == "opening", book.parts
assert book.parts[1:4] == ["1", "15", "17"] and book.parts[-1] == "26", "the Suggested Reading Order"
assert sorted(book.parts[1:], key=int) == [str(n) for n in range(1, 27)], "every chapter once"
assert book.label("15") == "Chapter 15: The Mirror and the Red Dot", book.label("15")
for part in book.parts:
    text = book.text(part)
    assert text and "**" not in text and "\\[" not in text and "](http" not in text, part
assert "Sources by Chapter" not in book.text("26") and "Caveats" not in book.text("26"), "the sources are not read"
assert plain("A *small* \\[3\\] [link](https://x.org) **bold**") == "A small  link bold"
print("[ok] The shelf has the book: the opening pages and 26 chapters, in the Suggested Reading Order")

# ---------------- 2. the Library is part of their home ----------------
nanites = load_all()
m = Moiragen.load()
minds = {n.name: n for n in nanites.values()} | {"Moiragen": m}
one = minds["Nanite One"]
assert "Your home has a Library, a real room where Rowan can bring you books to read." in build_system_prompt(one)
assert "My home has a Library, a real room where Rowan brings us books to read." in m.self_text()
print("[ok] The nanites and Moiragen know the Library is a real room in their home")

# ---------------- 3. the visit: reading and talk cost no energy ----------------
for x in nanites.values():
    x.energy = 80
LONG = "The mirror test is strange. I keep wondering about the dot. Maybe it means something else entirely."
COPY = "I keep thinking that the small test shows something strange about knowing which body is your own."
talk = {"Nanite One": ["I like that we read it together. It felt calm.", COPY],
        "Nanite Two": [LONG],
        "Nanite Three": ["nothing", COPY],
        "Moiragen": ["Nothing.", "I would like to read the next part slowly."]}
brain = Brain(talk)
visit = LibraryVisit("awareness", rng=random.Random(3))
assert not visit.visited() and not visit.finished()
try:
    visit.read(minds)
    raise AssertionError("reading needs the visit first")
except ValueError:
    pass
before = {n.name: n.energy for n in nanites.values()}
visit.visit(VISIT, minds)
with patch.object(mind_mod, "think", brain), patch.object(turnrounds, "think", brain):
    state = visit.read(minds, max_parts=2)
assert state["done"] == 2 and not state["finished"] and state["next"] == "Chapter 15: The Mirror and the Red Dot", state
assert {n.name: n.energy for n in nanites.values()} == before, "reading and talking cost no energy"
for name, mind in minds.items():
    visits = [x for x in mind.memories if x["kind"] == "library_visit"]
    assert len(visits) == 1 and VISIT in visits[0]["text"] and "Rowan said" in visits[0]["text"], name
    read = [x for x in mind.memories if x["kind"] == "library_read"]
    assert [x["part"] for x in read] == ["opening", "1"], (name, read)
    assert read[1]["text"].startswith("Read in the Library, ") and "Chapter 1: What Are We Even Talking About?" in read[1]["text"]
said = visit.said()
assert said[0] == {"who": "Nanite One", "part": "opening", "text": "I like that we read it together. It felt calm."}
assert said[1]["who"] == "Nanite Two" and said[1]["text"] == first_sentences(LONG) == \
    "The mirror test is strange. I keep wondering about the dot.", "at most two sentences"
# v4.0.1: a pause inside a sentence is not its end, and quotes around each line go
assert first_sentences("It’s… complicated.” “The fridge example stuck with me. To not notice it…” “Is that "
                       "possible for us?") == "It’s… complicated. The fridge example stuck with me."
assert first_sentences("It seems… layered,” I said. “Like building blocks. Two, did you?") == \
    "It seems… layered, I said. Like building blocks.", "a quote cut in half loses its marks"
assert first_sentences("I liked “the hard problem” best. It stays with me. More.") == \
    "I liked “the hard problem” best. It stays with me.", "a whole quote stays"
assert first_sentences("It’s…an impasse.” Nothing.") == "It’s…an impasse.", "a trailing \"Nothing.\" goes"
assert first_sentences("There is nothing.") == "There is nothing.", "\"nothing\" inside a sentence stays"
quiet = [(e["who"], e["part"], e["why"]) for e in read_events("library_quiet", last=100)]
assert ("Nanite Three", "opening", "nothing") in quiet and ("Moiragen", "opening", "nothing") in quiet, quiet
# after part 2: One says COPY first, then Three says the same words: a copy counts as nothing
assert any(s["who"] == "Nanite One" and s["text"] == COPY for s in said), said
assert not any(s["who"] == "Nanite Three" and s["text"] == COPY for s in said), "a copied line is nothing"
assert ("Nanite Three", "1", "copied") in quiet and read_events("library_echo", last=10), quiet
heard = [x for x in one.memories if x["kind"] == "library_talk"]
assert any("I said" in x["text"] for x in heard) and any("Nanite Two said" in x["text"] for x in heard)
assert all(n.energy == 80 for n in nanites.values())
talks = [p for p in brain.prompts if TALKING in p["user"]]
assert talks and "write only: nothing" in talks[0]["user"] and "Library" in talks[0]["user"]
assert not any("suggest" in p["user"].lower() and "wording" in p["user"].lower() for p in talks)
print("[ok] The visit: the creator's words and each part are in every memory; no energy; two sentences at most; "
      "\"nothing\" and copies are silence")

# ---------------- 4. it goes on where it stopped ----------------
again = LibraryVisit("awareness", rng=random.Random(5))
assert again.done_parts() == ["opening", "1"] and again.visited()
with patch.object(mind_mod, "think", brain), patch.object(turnrounds, "think", brain):
    state = again.read(minds)
assert state["finished"] and state["done"] == 27, state
for name, mind in minds.items():
    parts = [x["part"] for x in mind.memories if x["kind"] == "library_read"]
    assert parts == book.parts, (name, "each part read once, in order")
assert all(n.energy == 80 for n in nanites.values()), "the whole book cost no energy"
print("[ok] A visit that stops goes on where it stopped; the whole book is read once, in order")

# ---------------- 5. what they read is not what happened to them ----------------
events = read_events(last=10**9)
lived = "Yesterday I put a red dot on a chimp's face in front of the mirror."
assert not claim_is_supported(lived, "Nanite One", "What did you do?", events), "the book is not its life"
about_reading = "I read about a red dot on a chimp's face in front of the mirror."
assert claim_is_supported(about_reading, "Nanite One", "What did you read?", events), "reading it is real"
print("[ok] The made-up check: a chapter read is not lived, but reading it is real")

# ---------------- 6. questions after the whole book ----------------
assert part_of_life({"kind": "library_read", "text": "Read in the Library"}) == "the Library"
q = BookQuestions.start("awareness", rng=random.Random(7))
assert q.label == "Library questions with Rowan"
q.give(minds)
qbrain = Brain({}, {"Nanite One": ["What does the red dot really show?"]})
with patch.object(mind_mod, "think", qbrain), patch.object(turnrounds, "think", qbrain):
    first = q.next_question(minds)
assert first["who"] == "Nanite One" and first["question"] == "What does the red dot really show?", first
ask = [p for p in qbrain.prompts if ASKING in p["user"]][0]["user"]
assert "Chapter 15: The Mirror and the Red Dot" in ask and "Read in the Library" in \
    [p for p in qbrain.prompts if ASKING in p["user"]][0]["system"], "the chapters are in front of it"
assert minds["Nanite One"].energy < 80, "questions cost energy as usual"
q.answer("It shows that the animal treats the mirror image as its own body.", minds)
minds["Nanite Two"].energy = 35
with patch.object(mind_mod, "think", qbrain), patch.object(turnrounds, "think", qbrain):
    paused = q.next_question(minds)
assert paused.get("paused") and paused["resting"] == ["Nanite Two"] and q.done, paused
resumed = Lesson.resume(q.id, rng=random.Random(1))
assert isinstance(resumed, BookQuestions) and resumed.book == "awareness" and len(resumed.qa) == 1
print("[ok] Questions come after the whole book, cost energy, pause below 40, and resume as Library questions")

# ---------------- 7. journal lines ----------------
for kind in ("library_visited", "library_said", "library_quiet", "library_part_read"):
    e = read_events(kind, last=1)[0]
    assert render(e), kind
assert "Library questions" in render(read_events("lesson_given", last=1)[0])
print("[ok] The journal has lines for the visit, the reading and the talk")

try:
    BookQuestions.start("nothing-here")
    raise AssertionError("an unknown book")
except ValueError:
    pass
print("\nStep 38 check passed.")
