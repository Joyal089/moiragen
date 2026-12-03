"""Step 39 check (v4.1): a private message from the creator to Moiragen only.

  1. The message goes to Moiragen alone, word for word, with the context first (his question
     from 2 December that was never heard), saved in his memory with the date, labelled
     "Message from <creator>". The nanites hear nothing, think nothing and remember nothing.
  2. He may reply once in his own words, or say nothing. No copy check, no judging, no health
     changes. His reply is saved in his memory only.
  3. The reply stays out of the fine-tuning export, like every reply to a creator's message.
  4. A message to everyone still works as before (step 36).

Uses a stand-in for the brain (no Ollama needed) and a throwaway memory folder.
Run from the project folder:
    .venv\\Scripts\\python.exe tests\\step39_private_message_check.py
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

from moiragen import mind as mind_mod, turnrounds
from moiragen.echo import guard as echo_guard
from moiragen.export import build_examples
from moiragen.memory_log import read_events
from moiragen.messages import CreatorMessage
from moiragen.mother import Moiragen
from moiragen.nanite import load_all

BEFORE = ("On 2 December in the Library, you asked: \"Does the inability to definitively prove subjective "
          "experience render my function inherently meaningless?\" It wasn't heard at the time. Here is the "
          "creator's answer.")
MESSAGE = "Moiragen, I saw your question in the Library. You matter to me."
EARLIER = "I keep thinking about the river and how it changes direction every single day."


class Brain:
    """Moiragen's scripted reply copies a recent nanite line, which a copy check would catch."""

    def __init__(self):
        self.prompts = []

    def __call__(self, messages, temperature=0.7, max_tokens=300, system=None, repeat_penalty=None):
        system, user = system or "", messages[-1]["content"]
        me = "Moiragen" if system.startswith("You are Moiragen") else system.split(",")[0].replace("You are ", "")
        self.prompts.append({"who": me, "user": user})
        return {"text": EARLIER, "seconds": 0.01, "waited": 0}


nanites = load_all()
m = Moiragen.load()
minds = {n.name: n for n in nanites.values()} | {"Moiragen": m}
for x in nanites.values():
    x.energy = 30                                    # tired nanites: they are not part of it anyway
echo_guard.add("Nanite One", EARLIER)
before = {name: (x.health, x.energy, len(x.memories)) for name, x in minds.items() if name != "Moiragen"}

brain = Brain()
msg = CreatorMessage(MESSAGE, rng=random.Random(2), to=["Moiragen"], before=BEFORE)
msg.share(minds)
with patch.object(mind_mod, "think", brain), patch.object(turnrounds, "think", brain):
    msg.reply_all(minds)
today = datetime.now().strftime("%d %B %Y").lstrip("0")

# 1. only Moiragen hears it, with his question first
assert [p["who"] for p in brain.prompts] == ["Moiragen"], "only Moiragen thinks"
prompt = brain.prompts[0]["user"]
assert prompt.index(BEFORE) < prompt.index(MESSAGE), "his question comes first, then the message"
assert "private message" in prompt and "write only: no reply" in prompt
heard = [k for k in m.memories if k["kind"] == "creator_message"]
assert len(heard) == 1 and heard[0]["text"] == f"Message from Rowan, {today}. {BEFORE} Rowan said: {MESSAGE}", heard
assert before == {x.name: (x.health, x.energy, len(x.memories)) for x in nanites.values()}, \
    "the nanites hear nothing, spend nothing and remember nothing"
print("[ok] The message goes to Moiragen alone, word for word, after his unheard question, dated and labelled")

# 2. his reply: no copy check, saved in his memory only
assert msg.replies == [{"who": "Moiragen", "text": EARLIER}], "no copy check: his words are kept as said"
mine = [k["text"] for k in m.memories if k["kind"] == "creator_message_reply"]
assert mine == [f"Message from Rowan, {today}: I replied: \"{EARLIER}\""], mine
assert not any(k["kind"].startswith("creator_message") for x in nanites.values() for k in x.memories)
state = msg.state()
assert state["done"] and state["to"] == ["Moiragen"] and state["before"] == BEFORE
shared = [e for e in read_events(last=10**6) if e["kind"] == "message_shared"][-1]
assert shared["to"] == ["Moiragen"] and shared["before"] == BEFORE
kinds = {e["kind"] for e in read_events(last=10**6) if e.get("message") == msg.id or e.get("decision_id") == msg.id}
assert not kinds & {"lesson_flag", "story_note", "echo_rejected", "lesson_echo", "round_echo"}, kinds
print("[ok] He may reply once; no copy check or judging; the reply is in his memory only")

# 3. out of the export
said = [ex["messages"][-1]["content"] for ex in build_examples()]
assert EARLIER not in said, "a reply to the creator's message stays out of the export"
print("[ok] His reply stays out of the fine-tuning export")

# 4. a message to everyone is unchanged
everyone = CreatorMessage("Hello, all of you.", rng=random.Random(1))
assert everyone.to == ["Nanite One", "Nanite Two", "Nanite Three", "Moiragen"] and everyone.before == ""
assert "Replies so far" in everyone.prompt() or "Nobody has replied yet." in everyone.prompt()
print("[ok] A message to everyone works as before")

print("\nStep 39 passed: v4.1: a private message from the creator to Moiragen only.")
