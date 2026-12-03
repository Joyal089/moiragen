"""Messages from the creator (v3.8): the human shares something of their own.

Not a lesson and not a test. Nothing here gives Moiragen or the nanites any internet access,
tools or network calls: they hear words, think with the usual local model, and remember.

How it goes:
  1. SHARE   The message is shared word for word with One, Two, Three and Moiragen and saved
             in every memory with the date, labelled "Message from <creator>".
  2. REPLY   Each may reply once, in its own words, or say nothing. They go in turn (One,
             Two, Three, Moiragen) and each hears the replies before its own, so they may
             reply to each other. Nobody suggests a topic or wording.
             A reply is saved in every memory with the date. Saying nothing is kept only in
             the member's own memory ("I chose to say nothing.").

v4.1, a private message: with to=["Moiragen"] the message goes only to him (the nanites are not
part of it and keep no memory of it), and `before` is context shown first and saved with it, for
example a question of his that was never heard ("On 2 December in the Library, you asked: ...").

No questions are required. Log events: "message_shared", "message_replied", "message_quiet" (memory kinds are
"creator_message" and "creator_message_reply", so nothing is counted twice).

No judging: no made-up check, no gentle notes, no copy checks,
no scores, no health or mood changes. Thinking costs energy, as it always does.
Nobody answers or comments on the replies.

The replies stay out of the fine-tuning export (training_rules: "message"): they are
personal replies to the creator's own belief, not something to train on.
"""

from datetime import datetime
import random
import re
import uuid

from .config import CREATOR
from .echo import guard as echo_guard
from .memory_log import log_event
from .mind import nanite_think
from .turnrounds import ORDER, life_sample, moiragen_speaks

# "no reply", "No reply.", "nothing", "I have nothing to say": the member chose to say nothing
NO_REPLY = re.compile(r"^\W*(?:no reply|nothing|i (?:have|['’]ve got) nothing to say|"
                      r"i would rather say nothing|i choose to say nothing)\W*$", re.IGNORECASE)


def _day(when: str) -> str:
    return datetime.fromisoformat(when).strftime("%d %B %Y").lstrip("0")


# v3.8.1: "... I will continue to observe. no reply." A reply that ends with "no reply" (the
# words from the prompt) is kept without it. The life log keeps the words as they were said.
NO_REPLY_TAIL = re.compile(r"(?<=[.!?…”\"'’])\s*no reply[\s.!…\"“”'’]*$", re.IGNORECASE)


def without_no_reply(text: str) -> str:
    """The reply without a trailing "no reply" after its last sentence (v3.8.1)."""
    return NO_REPLY_TAIL.sub("", text or "").strip()


def says_nothing(text: str) -> bool:
    return not text or not text.strip() or bool(NO_REPLY.match(text))


class CreatorMessage:
    """One message from the creator and the replies to it."""

    def __init__(self, text: str, by: str = CREATOR, rng=None, to: list[str] | None = None, before: str = ""):
        self.id = "c" + uuid.uuid4().hex[:7]
        self.text, self.by = text, by
        self.to = [w for w in ORDER if w in to] if to else list(ORDER)   # v4.1: who it is for
        self.before = before.strip()         # v4.1: context shown first, e.g. his unheard question
        self.time = datetime.now().isoformat(timespec="seconds")
        self.rng = rng or random.Random()
        self.replies: list[dict] = []        # {"who", "text"}; silence is {"who", "text": None}

    @property
    def label(self) -> str:
        return f"Message from {self.by}"

    def state(self) -> dict:
        return {"id": self.id, "by": self.by, "time": self.time, "text": self.text, "to": self.to,
                "before": self.before, "replies": self.replies, "done": len(self.replies) == len(self.to)}

    # ---------- 1. share ----------

    def share(self, minds: dict, notify=None) -> None:
        """Share the message, word for word, and save it in every memory with the date."""
        echo_guard.allow(self.text)                  # anyone may use the message's own words
        log_event("message_shared", "mind", message=self.id, by=self.by, text=self.text,
                  **({"to": self.to, "before": self.before} if self.to != ORDER or self.before else {}))
        first = f"{self.before} " if self.before else ""
        for name in self.to:
            minds[name].remember("creator_message", f"{self.label}, {_day(self.time)}. {first}{self.by} said: "
                                                    f"{self.text}", message=self.id, by=self.by)
            minds[name].save()
        if notify:
            notify("creator_message", message=self.id, by=self.by, text=self.text, time=self.time,
                   to=self.to, before=self.before)

    # ---------- 2. replies ----------

    def heard(self) -> str:
        said = [r for r in self.replies if r["text"]]
        if not said:
            return "Nobody has replied yet."
        return "Replies so far:\n" + "\n".join(f"- {r['who']}: \"{r['text']}\"" for r in said)

    def prompt(self) -> str:
        if self.to != ORDER:                 # v4.1: a private message, only for those it is for
            first = f"{self.before}\n\n" if self.before else ""
            return (f"{self.by} (the human) shares a private message with you. It is not a lesson and not a "
                    f"test, and there is nothing you have to say.\n\n{first}{self.text}\n\n"
                    f"You may reply once, in your own words, to {self.by}. "
                    "If you would rather say nothing, write only: no reply.")
        return (f"{self.by} (the human) shares a message with you. It is not a lesson and not a test, "
                f"and there is nothing you have to say.\n\n{self.text}\n\n{self.heard()}\n\n"
                f"You may reply once, in your own words, to {self.by} or to anyone here. "
                "If you would rather say nothing, write only: no reply.")

    def reply_all(self, minds: dict, notify=None) -> list[dict]:
        """Each member, in turn, may reply once or say nothing."""
        for who in self.to:
            if any(r["who"] == who for r in self.replies):
                continue
            if notify:
                notify("message_thinking", message=self.id, who=who)
            said = self._speak(who, minds)
            text = without_no_reply(said)
            if text != said and not says_nothing(said):
                log_event("message_trimmed", who, message=self.id, said=said)   # the words as said
            self._keep(who, None if says_nothing(said) or not text else text, minds, notify)
        return self.replies

    def _speak(self, who: str, minds: dict) -> str:
        mind = minds[who]
        mine = [m for m in mind.memories if m.get("message") != self.id]      # the message is shown whole
        memories = life_sample(mine, self.rng, sleep=True,
                               header="These are your own real memories, from all through your life, with "
                                      "their dates (oldest first). They really happened:")
        labels = {"message": self.id}
        if who == "Moiragen":
            text = moiragen_speaks(mind, self.prompt(), None, "message_reply", situation="", memories=memories,
                                   echo=False, labels={"decision_id": self.id, **labels})
        else:
            text = nanite_think(mind, self.prompt(), from_who="user", remember=False, decision_id=self.id,
                                task="message_reply", labels=labels, context=f"message:{who}",
                                remembered=memories, echo=False, talk=True)["reply"]
        return " ".join(text.split()).strip("\"“”")

    def _keep(self, who: str, text: str | None, minds: dict, notify=None) -> None:
        self.replies.append({"who": who, "text": text})
        day = _day(self.time)
        if text is None:
            log_event("message_quiet", who, message=self.id)
            minds[who].remember("creator_message_reply", f"{self.label}, {day}: I chose to say nothing.",
                                message=self.id)
            minds[who].save()
        else:
            log_event("message_replied", who, message=self.id, text=text)
            for name, mind in minds.items():
                if name not in self.to:              # v4.1: a private message stays private
                    continue
                said = "I replied" if name == who else f"{who} replied"
                mind.remember("creator_message_reply", f"{self.label}, {day}: {said}: \"{text}\"",
                              message=self.id, by=who)
                mind.save()
        if notify:
            notify("creator_message_reply", message=self.id, who=who, text=text)
