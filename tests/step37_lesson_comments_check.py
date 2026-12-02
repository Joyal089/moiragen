"""Step 37 check (v3.9): comments in lessons, after lesson 7.

  1. A line with no "?" anywhere that ends with "no question" is a comment, not a question.
     Its words go into every memory as a comment the member shared (without the trailing
     "no question"), with "I chose not to ask this turn" in its own. It uses one turn, and
     nothing waits for an answer.
  2. The helper may acknowledge it in one short sentence, right after it, at most once.
  3. A line with a real question ("?") that ends with "no question" is still a question.
  4. A paused lesson rebuilt from the life log keeps the comment and the turn it used.

Uses a stand-in for the brain (no Ollama needed) and a throwaway memory folder.
Run from the project folder:
    .venv\\Scripts\\python.exe tests\\step37_lesson_comments_check.py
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
from moiragen.journal import render
from moiragen.lessons import Lesson, is_comment
from moiragen.memory_log import read_events
from moiragen.mother import Moiragen
from moiragen.nanite import load_all

ASKING = "Now you may ask a question of your own"
COMMENT = "They’re right. It’s persistent. I registered a similar fluctuation – a subtle… no question"
QUESTION = "The hum… is it the inner state Damasio meant? No question."


class Brain:
    """Each mind says its scripted lines after the lesson (then "no question")."""

    def __init__(self, lines):
        self.lines, self.prompts = {k: list(v) for k, v in lines.items()}, []

    def __call__(self, messages, temperature=0.7, max_tokens=300, system=None, repeat_penalty=None):
        system, user = system or "", messages[-1]["content"]
        me = "Moiragen" if system.startswith("You are Moiragen") else system.split(",")[0].replace("You are ", "")
        self.prompts.append({"who": me, "user": user})
        if ASKING in user:
            mine = self.lines.get(me) or []
            return {"text": mine.pop(0) if mine else "no question", "seconds": 0.01, "waited": 0}
        return {"text": "Quietly thinking.", "seconds": 0.01, "waited": 0}


# ---------------- 1. what is a comment ----------------
assert is_comment(COMMENT)
assert is_comment("The flow… it reshapes itself.” No question")
assert not is_comment(QUESTION), "a real question that ends with \"no question\" is still a question"
assert not is_comment("no question"), "just \"no question\" means it has none"
assert not is_comment("I like the river."), "no \"no question\" at the end: as before"
print("[ok] No \"?\" and ending with \"no question\" is a comment; with a real \"?\" it is still a question")

nanites = load_all()
m = Moiragen.load()
one, two, three = nanites.values()
minds = {n.name: n for n in nanites.values()} | {"Moiragen": m}
for x in minds.values():
    x.energy = 100

brain = Brain({"Nanite One": [COMMENT, QUESTION]})
lesson = Lesson("Awareness", "Awareness is noticing.", rng=random.Random(4))
lesson.give(minds)
with patch.object(mind_mod, "think", brain), patch.object(turnrounds, "think", brain):
    first = lesson.next_question(minds)
    assert first == {"who": "Nanite One", "comment": "They’re right. It’s persistent. I registered a similar "
                     "fluctuation – a subtle…", "question": None, "number": 0, "done": False}, first
    assert lesson.pending is None and not lesson.qa, "nothing waits for an answer"
    assert lesson.asked["Nanite One"] == 0 and lesson.passes["Nanite One"] == 1, "it uses one turn"

    # ---------------- 2. one short, warm sentence, once ----------------
    for bad in ("Thank you, One. The theory says that fluctuations are part of noticing.",
                "Thank you so much for sharing this with all of us today, One, it really means a great deal "
                "to everyone who heard it."):
        try:
            lesson.acknowledge(bad, minds)
        except ValueError:
            pass
        else:
            raise AssertionError(f"not one short sentence: {bad}")
    ack = lesson.acknowledge("Thank you for sharing that, One.", minds)
    assert ack["ack"] == "Thank you for sharing that, One."
    try:
        lesson.acknowledge("Thanks again, One.", minds)
    except ValueError:
        pass
    else:
        raise AssertionError("only once")

    second = lesson.next_question(minds)       # Two, Three, Moiragen: none; One: a real question
    try:
        lesson.acknowledge("Thank you.", minds)
    except ValueError:
        pass
    else:
        raise AssertionError("an acknowledgement comes only right after a comment")
print("[ok] The helper may acknowledge a comment once, right after it, in one short sentence")

# ---------------- 3. a real question is still a question ----------------
assert second["who"] == "Nanite One" and second["question"] == QUESTION and second["number"] == 1, second
with patch.object(mind_mod, "think", brain), patch.object(turnrounds, "think", brain):
    lesson.answer("Some people might compare them, One, but nobody knows for sure.", minds)
    end = lesson.next_question(minds)
assert end["done"], end
assert lesson.asked["Nanite One"] == 1 and lesson.passes["Nanite One"] == 1
print("[ok] \"…? No question.\" is still a question, answered as before")

# memory: the words as a comment, without the tail; "chose not to ask" in its own memory
said = "They’re right. It’s persistent. I registered a similar fluctuation – a subtle…"
mine = [k["text"] for k in one.memories if k["kind"] == "lesson_comment"]
assert len(mine) == 1 and f"I shared a comment, not a question: \"{said}\"" in mine[0], mine
assert mine[0].endswith("I chose not to ask this turn.") and "no question" not in mine[0]
for x in (two, three, m):
    theirs = [k["text"] for k in x.memories if k["kind"] == "lesson_comment"]
    assert len(theirs) == 1 and f"Nanite One shared a comment, not a question: \"{said}\"" in theirs[0], theirs
    assert not any("chose not to ask" in t for t in theirs)
for x in minds.values():
    acks = [k["text"] for k in x.memories if k["kind"] == "lesson_ack"]
    assert len(acks) == 1 and acks[0].endswith("said: \"Thank you for sharing that, One.\""), acks
    assert not any(k["kind"] == "lesson_qa" and said in k["text"] for k in x.memories), "never saved as a question"
later = [p["user"] for p in brain.prompts if p["who"] == "Nanite Two" and ASKING in p["user"]]
assert later and f"- Nanite One shared a comment, not a question: \"{said}\"" in later[0]
assert "said: \"Thank you for sharing that, One.\"" in later[0], "the others hear the comment and the acknowledgement"
events = read_events(last=10**6)
done = [e for e in events if e["kind"] == "lesson_commented"]
assert len(done) == 1 and done[0]["said"] == COMMENT, "the life log keeps the words as they were said"
assert "shared a comment, not a question" in render(done[0])
assert "Thank you for sharing that" in render(next(e for e in events if e["kind"] == "lesson_acknowledged"))
print("[ok] Memory: a comment shared (not a question), \"chose not to ask\" in its own; the others hear it")

# ---------------- 4. resumed from the life log ----------------
again = Lesson.resume(lesson.id)
assert again.passes["Nanite One"] == 1 and again.asked["Nanite One"] == 1
assert again.comments == [{"who": "Nanite One", "text": said, "ack": "Thank you for sharing that, One."}]
assert again.state()["comments"] == again.comments
print("[ok] Resumed from the life log, the comment and the turn it used are kept")

print("\nStep 37 passed: v3.9: a line with no \"?\" that ends with \"no question\" is a comment, not a question.")
