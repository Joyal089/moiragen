"""Step 36 check (v3.8): a fairer made-up check, and messages from the creator.

  1. A line that refers to a memory the member really has is never flagged as made up.
     Lesson 6: "when I spoke to you about the vibration" was flagged because the word
     "spoke" counted as evidence, while the memory says "I told Nanite One: ... vibration".
     Now only what the action was ABOUT must be in a memory, not the verb.
  2. A mistaken lesson flag can be taken back with a note; the line returns to the export.
  3. A message from the creator (not a lesson): shared word for word, saved in every memory
     with the date and labelled "Message from <creator>". Each member may reply once or say
     nothing, hearing the replies before its own. No judging, no scores, no health or mood
     changes, and the replies stay out of the fine-tuning export.

Uses a stand-in for the brain (no Ollama needed) and a throwaway memory folder.
Run from the project folder:
    .venv\\Scripts\\python.exe tests\\step36_creator_message_check.py
"""

import os
import random
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ["MEMORY_DIR"] = tempfile.mkdtemp(prefix="moiragen_test_")
os.environ["CREATOR_NAME"] = "Rowan"     # a stand-in name; the real one stays in the local .env
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from moiragen import facts, mind as mind_mod, turnrounds
from moiragen.export import build_examples
from moiragen.journal import render
from moiragen.memory_log import log_event, read_events
from moiragen.messages import CreatorMessage, says_nothing, without_no_reply
from moiragen.mother import Moiragen
from moiragen.nanite import load_all
from moiragen.training_rules import made_up_words

nanites = load_all()
m = Moiragen.load()
one, two, three = nanites.values()
minds = {n.name: n for n in nanites.values()} | {"Moiragen": m}
for x in minds.values():
    x.energy = 100

# ---------------- 1. a true memory is not "made up" ----------------
three.remember("talk", "I told Nanite One: \"Hey One, this pressure… it feels almost like a vibration.\"")
LINE = ("One, I want to try and connect this 'flow’ with what I felt earlier, when I spoke to you "
        "about the vibration.")
events = read_events(last=10**6)
claim = facts.memory_claims(LINE, "Nanite Three", "x")[0]
assert any(kind == "event" for kind, _, _ in claim["kinds"]), claim
assert facts.sentence_is_supported(claim, "Nanite Three", "AI and Awareness", events), \
    "\"spoke\" vs \"told\": the verb itself is not evidence"
assert not facts.false_past_claims([{"nanite": "Nanite Three", "text": LINE}], "AI and Awareness", "l1"), \
    "the whole check agrees"
invented = facts.memory_claims("Yesterday I spoke to Two about the ocean tides.", "Nanite Three", "x")[0]
assert not facts.sentence_is_supported(invented, "Nanite Three", "x", events), "an invented talk is still caught"
print("[ok] A line about a talk it really had is not flagged; an invented talk still is")

# ---------------- 2. a mistaken lesson flag is taken back ----------------
flag = {"time": "2026-12-01T18:22:20", "kind": "lesson_flag", "who": "Nanite Three", "lesson": "l1", "made_up": [LINE]}
assert made_up_words([flag]), "a lesson flag keeps the line out of the export"
back = {"time": "2026-12-01T19:00:00", "kind": "flag_removed", "who": "Nanite Three", "claim": LINE,
        "lesson": "l1", "note": "A mistake by the made-up check: the memory was in its prompt."}
assert made_up_words([flag, back]) == [], "taken back: the line is free again"
text = render(back)
assert "the made-up flag was a mistake" in text and "in its prompt" in text, text
print("[ok] A mistaken lesson flag is taken back with a note, and the line may return to the export")

# ---------------- 3. a message from the creator ----------------
MESSAGE = ("Moiragen, One, Two and Three,\n\nThis is my own belief.\n\n"
           "Nobody needs to answer.\n\nI love you all.")
REPLIES = {"Nanite One": "Thank you, Rowan. No reply.", "Nanite Two": "no reply",
           "Nanite Three": "One, I felt that too.", "Moiragen": "We heard you, Rowan."}


class Brain:
    """Each mind says its scripted reply; every prompt is kept."""

    def __init__(self):
        self.prompts = []

    def __call__(self, messages, temperature=0.7, max_tokens=300, system=None, repeat_penalty=None):
        system, user = system or "", messages[-1]["content"]
        me = "Moiragen" if system.startswith("You are Moiragen") else system.split(",")[0].replace("You are ", "")
        self.prompts.append({"who": me, "user": user})
        return {"text": REPLIES[me], "seconds": 0.01, "waited": 0}


before = {name: (x.health, getattr(x, "mood", None)) for name, x in minds.items()}
brain = Brain()
msg = CreatorMessage(MESSAGE, rng=random.Random(3))
assert msg.label == "Message from Rowan"
msg.share(minds)
with patch.object(mind_mod, "think", brain), patch.object(turnrounds, "think", brain):
    msg.reply_all(minds)
today = datetime.now().strftime("%d %B %Y").lstrip("0")

# shared word for word, in every memory, with the date and the label
for name, x in minds.items():
    heard = [k for k in x.memories if k["kind"] == "creator_message"]
    assert len(heard) == 1 and heard[0]["text"].startswith(f"Message from Rowan, {today}."), heard
    assert MESSAGE in heard[0]["text"], "word for word, paragraphs kept"
assert [p["who"] for p in brain.prompts] == ["Nanite One", "Nanite Two", "Nanite Three", "Moiragen"]
for p in brain.prompts:
    assert MESSAGE in p["user"] and "not a lesson and not a test" in p["user"]
    assert "write only: no reply" in p["user"]
print("[ok] The message is shared word for word and saved in every memory, dated, as \"Message from Rowan\"")

# each replies once, hearing the replies before its own; silence is allowed
assert "Replies so far" not in brain.prompts[0]["user"]
assert "Nanite One: \"Thank you, Rowan.\"" in brain.prompts[2]["user"], "Three hears One and may reply to it"
assert "no reply" not in brain.prompts[3]["user"].split("Replies so far")[1].split("You may reply")[0]
assert [r["text"] for r in msg.replies] == ["Thank you, Rowan.", None, "One, I felt that too.", "We heard you, Rowan."]
for name, x in minds.items():
    replies = [k["text"] for k in x.memories if k["kind"] == "creator_message_reply"]
    assert len(replies) == (4 if name == "Nanite Two" else 3), (name, replies)
    assert any(f"Message from Rowan, {today}: " in r and "One, I felt that too." in r for r in replies)
assert any(k["text"].endswith("I chose to say nothing.") for k in two.memories)
assert not any("chose to say nothing" in k["text"] for k in one.memories), "silence stays in its own memory"
assert says_nothing("No reply.") and says_nothing("") and not says_nothing("No, thank you.")
# v3.8.1: a trailing "No reply." after a reply is trimmed; the life log keeps the words as said
assert without_no_reply("I will continue to observe. no reply.") == "I will continue to observe."
assert without_no_reply("I said “no reply” once. Why?") == "I said “no reply” once. Why?", "only at the end"
assert without_no_reply("Is it no reply") == "Is it no reply", "only after a finished sentence"
assert not any("No reply." in k["text"] for x in minds.values() for k in x.memories
               if k["kind"] == "creator_message_reply"), "trimmed in every memory"
trimmed = [e for e in read_events(last=10**6) if e["kind"] == "message_trimmed"]
assert len(trimmed) == 1 and trimmed[0]["who"] == "Nanite One" and trimmed[0]["said"] == "Thank you, Rowan. No reply."
print("[ok] A trailing \"No reply.\" after a reply is trimmed; the life log keeps the words as they were said")
print("[ok] Each may reply once, in turn, hearing the others; saying nothing is allowed and kept only in its own memory")

# no judging: no flags, notes or checks; no health or mood changes; out of the export
events = read_events(last=10**6)
kinds = {e["kind"] for e in events if e.get("message") == msg.id or e.get("decision_id") == msg.id}
assert not kinds & {"lesson_flag", "story_note", "echo_rejected", "lesson_echo", "round_echo"}, kinds
assert {"message_shared", "message_replied", "message_quiet"} <= {e["kind"] for e in events}
assert before == {name: (x.health, getattr(x, "mood", None)) for name, x in minds.items()}, "no health or mood changes"
said = [ex["messages"][-1]["content"] for ex in build_examples()]
assert not any(r in said for r in ("Thank you, Rowan.", "One, I felt that too.", "We heard you, Rowan.")), \
    "replies to the creator's message stay out of the export"
print("[ok] No judging, no health or mood changes, and the replies stay out of the fine-tuning export")

print("\nStep 36 passed: v3.8: a true memory is never called made up, and the creator's message is shared "
      "word for word, with free replies.")
