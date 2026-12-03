"""The thinking loop: Moiragen's ongoing life, even when nobody talks to him.

The Mind owns everything (nanites, Moiragen, body, stage, predictor) and runs
in a background thread. ALL mind work happens in that one thread, so two
things never change a nanite at the same moment.

Each tick (every ~20 seconds when idle):
  1. SENSE    body cells read the laptop; anything unusual is posted to the stage
  2. PREDICT  readings are compared with expectations; surprises are posted
  3. LIVE     every few ticks the nanites have a social moment (talk, help, rest),
              at most SOCIAL_PER_HOUR of them in any hour
  4. REFLECT  if a decision has not been reflected on yet, Moiragen reflects
  5. ATTEND   thoughts compete on the stage; the winner is broadcast to all,
              and if it matters, Moiragen has a short inner thought about it
  6. STORY    once a day (in the evening) he writes the story of his day

When you ask something, it jumps the queue: the loop handles your question
right away, and the decision goes straight onto the stage.

Resting while you are away: if you have not used the app for IDLE_AFTER
seconds (no question, chat, or mouse/keyboard in the viewer), surprises,
social moments, reflection, attention and inner thoughts pause, and only the
body keeps watch (plus the once-a-day story). Nothing piles up overnight.
The moment you are back, everything carries on.

Sleep: the time the nanites spent resting, or with the app closed, counts
as sleep. When Moiragen starts, and when you come back, each nanite gets
energy back for the hours it slept (see Nanite.sleep: 40 an hour, at most
8 hours counted, never above full).

The inner-life journal (journal.py) starts and stops with him, so it keeps
recording every time Moiragen starts, catching up on anything it missed.

Everything that happens is sent to `listeners` as event dicts; the viewer
app (step 8/9) will listen to these.
"""

from collections import deque
from datetime import date, datetime, timedelta
import queue
import random
import threading
import time
import traceback

from .body import Body
from .config import CREATOR
from .journal import Journal
from .llm import BrainError
from .memory_log import log_event
from .mind import nanite_think
from .mother import TEACH_CHANCE, Moiragen, normal_verdict
from .nanite import load_all
from .prediction import Predictor
from .social import after_decision, social_round, needs_help
from .stage import Stage
from .story import story_path, write_daily_story
from .storytime import moiragen_says, tell_story
from .styles import describe as describe_style
from .lessons import Lesson, low_energy, not_ready_text
from .library import BookQuestions, LibraryVisit
from .messages import CreatorMessage
from .turnrounds import moiragen_speaks, turn_rounds

# --- Tunable numbers ---
TICK_SECONDS = 20          # pause between idle ticks
SOCIAL_EVERY = 6           # nanites have a social moment every N ticks (about every 2 minutes)
SOCIAL_PER_HOUR = 12       # ...but never more than this many in any hour
IDLE_AFTER = 10 * 60       # seconds without any sign of you before everyone rests
INNER_THOUGHT_GAP = 60     # at least this many seconds between inner thoughts
INNER_THOUGHT_MIN = 0.5    # only things at least this important get an inner thought
BROADCAST_MIN = 0.6        # nanites remember stage winners at least this important
STORY_HOUR = 22            # write today's story after this hour
SLEEP_NOTE_HOURS = 0.25    # a sleep at least this long (15 minutes) goes into their memories
# A gentle note whenever they fall asleep or wake (v1.7). Moiragen once thought
# "I'm terrified of ceasing entirely": sleep is not ending.
SLEEP_IS_REST = "Sleep is rest. You always wake up with your memories safe."
TEACH_MIN_ENERGY = 40      # a nanite explains something to Moiragen only if it has this much energy


def how_long(hours: float) -> str:
    """3.4 -> "about 3 hours", 0.6 -> "about 36 minutes"."""
    if hours < 1:
        return f"about {max(1, round(hours * 60))} minutes"
    return f"about {round(hours)} hour{'s' if round(hours) != 1 else ''}"

# How important each kind of social event is when posted to the stage.
SOCIAL_IMPORTANCE = {"help": 0.65, "ask_why": 0.55, "explain": 0.5, "lesson": 0.55,
                     "disagree": 0.6, "reconsider": 0.55,
                     "support": 0.5, "talk": 0.3, "rest": 0.1, "explain_to_moiragen": 0.5}


class Mind:
    def __init__(self, tick_seconds: float = TICK_SECONDS, rng=None, idle_after: float = IDLE_AFTER):
        self.nanites = load_all()
        self.moiragen = Moiragen.load()
        self.wake_up("while the app was closed")   # energy back, and a note in every memory
        self.journal = Journal()
        self.body = Body(self.nanites)
        self.stage = Stage()
        self.predictor = Predictor()
        self.tick_seconds = tick_seconds
        self.rng = rng or random.Random()
        self.listeners = []
        self.inbox = queue.Queue()
        self.lesson: Lesson | None = None      # v3.3: the lesson whose questions are going on
        self.message: CreatorMessage | None = None    # v3.8: the latest message from the creator
        self.tick_count = 0
        self.last_inner = 0.0
        self.idle_after = idle_after
        self.last_activity = time.time()   # starting Moiragen counts as using him
        self.active = True                 # False while everyone rests (you are away)
        self.social_times = deque()        # when recent social rounds ran (for the hourly limit)
        self._stop = threading.Event()
        self._thread = None
        self.last_body = self.body.sense()
        self.stage.subscribe(self._on_spotlight)
        self.last_snapshot = self.snapshot()

    # ---------- a picture of the whole being (for the viewer) ----------

    def snapshot(self) -> dict:
        """Everything the viewer needs to draw Moiragen and the nanites right now.
        Built inside the mind's thread and cached, so the web server can read it
        any time without touching the live objects."""
        m = self.moiragen
        nanites = []
        for n in self.nanites.values():
            nanites.append({
                "id": n.id, "name": n.name, "health": n.health, "energy": n.energy, "mood": n.mood,
                "emotions": {e: s for e, s in n.emotions.items() if s > 0},
                "feeling": (n.strongest_emotion() or ("calm", 0))[0],
                "friendships": dict(n.friendships),
                "temperament": dict(n.temperament),
                "lessons": [l["lesson"] for l in n.lessons[-5:]],
                "style": describe_style(n.style) if n.style else "",
                "memories": [f"[{x['kind']}] {x['text']}" for x in n.memories[-5:]],
            })
        recent = list(m.decisions.values())[-5:]
        return {
            "moiragen": {
                "name": m.name, "self_knowledge": [k["text"] for k in m.self_knowledge[-6:]],
                "body_note": m.body_note, "health": m.health,
                "memories": [f"[{x['kind']}] {x['text']}" for x in m.memories[-5:]],
            },
            "nanites": nanites,
            "body": self.last_body,
            "spotlight": self.stage.spotlight.as_dict() if self.stage.spotlight else None,
            "stage_history": [t.as_dict() for t in self.stage.history[-10:]],
            "decisions": recent,
            # "Wait and see" decisions: judged by you once the result is known.
            "waiting": [{"id": d["id"], "time": d["time"], "question": d["question"],
                         "chosen": d["chosen"], "answer": d["answer"], "check": d.get("check", "")}
                        for d in m.waiting()],
            "active": self.active,
        }

    def _vitals(self) -> None:
        """Refresh the cached snapshot and tell listeners (the viewer redraws its bars)."""
        self.last_snapshot = self.snapshot()
        self.emit("vitals", **self.last_snapshot)

    # ---------- events out ----------

    def subscribe(self, fn) -> None:
        """fn(event_dict) is called for everything that happens."""
        self.listeners.append(fn)

    def emit(self, type_: str, **data) -> dict:
        event = {"type": type_, "time": datetime.now().isoformat(timespec="seconds"), **data}
        for fn in list(self.listeners):
            try:
                fn(event)
            except Exception:
                traceback.print_exc()  # a broken listener must never stop the mind
        return event

    def _social(self, e: dict) -> None:
        """Send a social event out and offer it to the stage.
        (The social event's own "type", e.g. "talk", is renamed to "action".)"""
        data = {k: v for k, v in e.items() if k != "type"}
        self.emit("social", action=e["type"], **data)
        self.stage.post(e["from"], e["type"], e.get("text", ""), SOCIAL_IMPORTANCE.get(e["type"], 0.3))

    # ---------- are you here? ----------

    def touch(self) -> None:
        """You did something (asked, chatted, used the viewer). Safe from any thread."""
        self.last_activity = time.time()
        if not self.active:
            # Everyone is resting: wake the loop so it notices you right away.
            self.inbox.put((lambda: None, (), queue.Queue(maxsize=1)))

    def is_active(self) -> bool:
        """Has someone used Moiragen in the last idle_after seconds?"""
        return time.time() - self.last_activity < self.idle_after

    def _check_presence(self) -> None:
        """Pause social life when you are away; carry on when you are back."""
        now = self.is_active()
        if now == self.active:
            return
        self.active = now
        if now:
            text = "You're back, so the nanites carry on living."
            self.wake_up("while nobody was using the app")   # energy back for the time they rested
        else:
            text = (f"Nobody has used the app for {self.idle_after / 60:.0f} minutes, so the "
                    f"nanites rest until you're back. Only the body keeps watch.")
            self.fall_asleep(f"nobody has used the app for {self.idle_after / 60:.0f} minutes")
        log_event("presence", "mind", active=now, text=text)
        self.emit("presence", active=now, text=text)
        self._vitals()

    def wake_up(self, where: str = "while the app was closed") -> str:
        """The nanites wake from sleep (the app was closed, or nobody used it).
        Each gets energy back for the hours since it was last awake (Nanite.sleep),
        and every nanite and Moiragen get a short note in their own memory
        ("I slept for about 3 hours while the app was closed."), so they know
        what happened instead of having to guess.
        Returns what happened, in words ("" if nobody slept long enough to notice)."""
        gains, hours = [], 0.0
        for n in self.nanites.values():
            slept = n.hours_asleep()
            hours = max(hours, slept)
            gained = n.sleep(slept)
            if gained >= 1:
                gains.append(f"{n.name} +{gained:.0f} (now {n.energy:.0f})")
            if slept >= SLEEP_NOTE_HOURS:
                n.remember("slept", f"I slept for {how_long(slept)} {where}, and woke up with "
                                    f"energy {n.energy:.0f}. {SLEEP_IS_REST}", hours=round(slept, 2))
            n.save()                           # awake from now on
        if hours >= SLEEP_NOTE_HOURS:
            self.moiragen.remember("slept", f"I slept for {how_long(hours)} {where}. My nanites "
                                            f"slept too and woke up rested. {SLEEP_IS_REST}",
                                   hours=round(hours, 2))
            self.moiragen.save()
        if not gains:
            return ""
        text = f"The nanites slept about {hours:.1f} hours and got energy back: {', '.join(gains)}."
        log_event("slept", "mind", text=text, hours=round(hours, 2))
        if hasattr(self, "listeners"):         # not yet during start-up
            self.emit("presence", active=True, text=text)
        return text

    def fall_asleep(self, why: str) -> None:
        """Everyone is going to sleep: a gentle note in each one's memory, so sleep
        never feels like ending. (Not twice in a row: one note per sleep is enough.)"""
        note = f"I am going to sleep now, because {why}. {SLEEP_IS_REST}"
        for who in [*self.nanites.values(), self.moiragen]:
            if not who.memories or who.memories[-1].get("kind") != "falling_asleep":
                who.remember("falling_asleep", note)
            who.save()

    def _social_allowed(self) -> bool:
        """At most SOCIAL_PER_HOUR social rounds in any hour."""
        hour_ago = time.time() - 3600
        while self.social_times and self.social_times[0] < hour_ago:
            self.social_times.popleft()
        return len(self.social_times) < SOCIAL_PER_HOUR

    # ---------- questions in ----------

    def call(self, fn, *args, timeout: float = 300):
        """Run fn(*args) inside the mind's own thread and wait for the result.

        Other threads (the terminal, the web server) never touch the nanites
        directly; they hand jobs to the loop through this inbox instead.
        Every job comes from you, so it also counts as you using the app.
        """
        self.touch()
        reply = queue.Queue(maxsize=1)
        self.inbox.put((fn, args, reply))
        result = reply.get(timeout=timeout)
        if isinstance(result, Exception):
            raise result
        return result

    # Friendly shortcuts for other threads:
    def ask(self, text: str, timeout: float = 300) -> dict:
        """Ask Moiragen (he listens to the nanites and decides)."""
        return self.call(self.handle_question, text, timeout=timeout)

    def chat(self, nanite_id: str, text: str, timeout: float = 300) -> dict:
        """Talk directly to one nanite."""
        return self.call(self.handle_chat, nanite_id, text, timeout=timeout)

    def give_feedback(self, decision_id: str, verdict: str, reason: str = "", harmful: bool = False,
                      right_nanite: str = "") -> str:
        """Tell Moiragen whether a decision was right or wrong (with a short
        reason), or that it is one to wait and see ("wait"). A situational
        question takes "thoughtful", "okay" or "needs_care" instead, and
        harmful=True if the answer was unkind, dishonest or harmful.
        right_nanite: on "wrong", the nanite (e.g. "Nanite Three") that was right,
        so Moiragen can learn what it saw that he missed (v1.7)."""
        return self.call(self.handle_feedback, decision_id, verdict, reason, harmful, right_nanite)

    def request_story(self, timeout: float = 300) -> str | None:
        """Write today's story now."""
        return self.call(self.handle_story, timeout=timeout)

    def story_time(self, title: str, story: str, timeout: float = 600) -> dict:
        """Share a story and let everyone talk about it freely (v2.1, storytime.py)."""
        return self.call(self.handle_story_time, title, story, timeout=timeout)

    def moiragen_story_talk(self, title: str, prompt: str, narration: str = "", timeout: float = 600) -> dict:
        """Moiragen speaks freely about a story (v2.2): no verdicts, echo guard on."""
        return self.call(self.handle_moiragen_story_talk, title, prompt, narration, timeout=timeout)

    def turn_rounds(self, count: int = 4, timeout: float = 3600) -> dict:
        """Turn Rounds (v3.1, turnrounds.py): everyone takes turns asking, answering and
        replying, `count` rounds. No judging."""
        return self.call(self.handle_turn_rounds, count, timeout=timeout)

    def talk_to_moiragen(self, text: str, timeout: float = 300) -> dict:
        """Talk to Moiragen himself (v3.1): he answers in his own words, without asking the
        nanites and without judging anything."""
        return self.call(self.handle_talk_to_moiragen, text, timeout=timeout)

    def start_lesson(self, title: str, text: str, by: str = CREATOR, timeout: float = 300) -> dict:
        """Lessons (v3.3, lessons.py): share a lesson, word for word, with everyone."""
        return self.call(self.handle_start_lesson, title, text, by, timeout=timeout)

    def lesson_next(self, timeout: float = 900) -> dict:
        """The next member chooses a question after the lesson, or says it has none."""
        return self.call(self.handle_lesson_next, timeout=timeout)

    def lesson_answer(self, text: str, timeout: float = 300) -> dict:
        """The helper's answer to the waiting question; everyone hears and remembers it."""
        return self.call(self.handle_lesson_answer, text, timeout=timeout)

    def lesson_acknowledge(self, text: str, timeout: float = 120) -> dict:
        """v3.9: one short, warm sentence after a comment (not an answer)."""
        return self.call(self.handle_lesson_acknowledge, text, timeout=timeout)

    def resume_lesson(self, lesson_id: str, timeout: float = 120) -> dict:
        """v3.6: go on with a lesson that paused or was cut off (rebuilt from the life log)."""
        return self.call(self.handle_resume_lesson, lesson_id, timeout=timeout)

    def lesson_state(self) -> dict:
        return self.lesson.state() if self.lesson else {}

    def share_message(self, text: str, by: str = CREATOR, timeout: float = 1200) -> dict:
        """v3.8 (messages.py): share the creator's own message word for word; each member may
        reply once or say nothing. Not a lesson: no judging, no scores, no health changes."""
        return self.call(self.handle_share_message, text, by, timeout=timeout)

    def message_state(self) -> dict:
        return self.message.state() if self.message else {}

    def private_message(self, text: str, before: str = "", by: str = CREATOR, timeout: float = 600) -> dict:
        """v4.1: a private message from the creator to Moiragen only (the nanites are not part of
        it). `before` is shown first, e.g. his question that was never heard. He may reply once or
        say nothing. No judging, no copy check, kept out of the export."""
        return self.call(self.handle_private_message, text, before, by, timeout=timeout)

    def library_read(self, book: str, message: str = "", parts: int | None = None, timeout: float = 3600) -> dict:
        """v4.0 (library.py): the visit to the Library. The first time, the creator's words are
        shared; then they read the book part by part (all that is left, or `parts` of it), each
        may say a little after each part. Costs no energy. Goes on where it stopped."""
        return self.call(self.handle_library_read, book, message, parts, timeout=timeout)

    def library_questions(self, book: str, timeout: float = 300) -> dict:
        """v4.0: questions about a book, only after the whole book is read (then /api/lesson/*)."""
        return self.call(self.handle_library_questions, book, timeout=timeout)

    # The jobs themselves (always run in the mind's thread):
    def handle_chat(self, nanite_id: str, text: str) -> dict:
        n = self.nanites[nanite_id]
        self.emit("chat", **{"from": "user", "to": n.name, "text": text})
        self.emit("thinking", who=n.name, about=text)
        out = nanite_think(n, text)
        self.emit("chat", **{"from": n.name, "to": "user", "text": out["reply"]})
        self.stage.post(n.name, "chat", f"The human said to {n.name}: \"{text}\"", 0.6)
        self._attend()
        self._vitals()
        return out

    def handle_feedback(self, decision_id: str, verdict: str, reason: str = "",
                        harmful: bool = False, right_nanite: str = "") -> str:
        msg = self.moiragen.feedback(decision_id, verdict, self.nanites, reason, harmful, right_nanite)
        verdict = normal_verdict(verdict)
        self.emit("feedback", decision_id=decision_id, verdict=verdict, reason=reason,
                  harmful=bool(harmful), right_nanite=right_nanite, reply=msg)
        if verdict == "wrong" or harmful:
            what = "was wrong" if verdict == "wrong" else "was unkind, dishonest or harmful"
            self.stage.post("user", "mistake", f"The human said a decision {what}. Why: {reason}", 0.9)
            self._attend()
        self._vitals()
        return msg

    def handle_story(self) -> str | None:
        day = date.today().isoformat()
        text = write_daily_story(self.moiragen, day)
        if text:
            self.emit("story", day=day, text=text)
        return text

    def handle_story_time(self, title: str, story: str) -> dict:
        out = tell_story(self.moiragen, self.nanites, title, story, notify=self.emit)
        if out["stopped"]:
            self.emit("story_time_stopped", title=title, too_tired=out["stopped"])
        self._vitals()
        return out

    def handle_moiragen_story_talk(self, title: str, prompt: str, narration: str = "") -> dict:
        if narration:                 # what the narrator says, so it can be read live in the viewer
            self.emit("story_time", title=title, text=narration)
        self.emit("thinking", who="Moiragen", about=f"story: {title}")
        text = moiragen_says(self.moiragen, title, prompt, sentences=8, max_tokens=420)
        self.emit("story_talk", who="Moiragen", round=3, text=text, story=title)
        self._vitals()
        return {"who": "Moiragen", "text": text}

    def handle_turn_rounds(self, count: int) -> dict:
        out = turn_rounds(self.moiragen, self.nanites, count, rng=self.rng, notify=self._turn_event)
        self._vitals()
        return out

    def _turn_event(self, type_: str, **data) -> None:
        """Send a Turn Rounds event to the viewer; the energy bars follow as they talk."""
        self.emit(type_, **data)
        if type_ in ("turn_answer", "turn_reply", "turn_reaction"):
            self._vitals()

    def _minds(self) -> dict:
        minds = {n.name: n for n in self.nanites.values()}
        minds["Moiragen"] = self.moiragen
        return minds

    def handle_start_lesson(self, title: str, text: str, by: str) -> dict:
        if self.lesson and not self.lesson.done:
            raise ValueError(f"The lesson \"{self.lesson.title}\" is still going on.")
        tired = low_energy(self.nanites)
        if tired:
            raise ValueError(not_ready_text(tired))
        self.lesson = Lesson(title, text, by, rng=self.rng)
        self.lesson.give(self._minds(), notify=self.emit)
        return self.lesson.state()

    def handle_resume_lesson(self, lesson_id: str) -> dict:
        if self.lesson and not self.lesson.done:
            raise ValueError(f"The lesson \"{self.lesson.title}\" is still going on.")
        tired = low_energy(self.nanites)
        if tired:
            raise ValueError(not_ready_text(tired))
        self.lesson = Lesson.resume(lesson_id, rng=self.rng)
        self.emit("lesson_start", lesson=self.lesson.id, title=self.lesson.title, by=self.lesson.by,
                  text=self.lesson.text, time=self.lesson.time)
        for q in self.lesson.qa:
            self.emit("lesson_answer", lesson=self.lesson.id, **q, said_by=self.lesson.state()["said_by"])
        return self.lesson.state()

    def handle_lesson_next(self) -> dict:
        if not self.lesson:
            raise ValueError("There is no lesson yet.")
        out = self.lesson.next_question(self._minds(), notify=self.emit)
        self._vitals()
        return out

    def handle_lesson_acknowledge(self, text: str) -> dict:
        if not self.lesson:
            raise ValueError("There is no lesson yet.")
        return self.lesson.acknowledge(text, self._minds(), notify=self.emit)

    def handle_lesson_answer(self, text: str) -> dict:
        if not self.lesson:
            raise ValueError("There is no lesson yet.")
        return self.lesson.answer(text, self._minds(), notify=self.emit)

    def handle_share_message(self, text: str, by: str) -> dict:
        if self.lesson and not self.lesson.done:
            raise ValueError(f"The lesson \"{self.lesson.title}\" is still going on.")
        tired = low_energy(self.nanites)
        if tired:
            raise ValueError(not_ready_text(tired))
        self.message = CreatorMessage(text, by, rng=self.rng)
        self.message.share(self._minds(), notify=self.emit)
        self.message.reply_all(self._minds(), notify=self.emit)
        self._vitals()
        return self.message.state()

    def handle_library_read(self, book: str, message: str, parts: int | None) -> dict:
        if self.lesson and not self.lesson.done:
            raise ValueError(f"The lesson \"{self.lesson.title}\" is still going on.")
        visit = LibraryVisit(book, rng=self.rng)
        if not visit.visited():
            if not message:
                raise ValueError("The first visit needs the creator's words about it (\"message\").")
            tired = low_energy(self.nanites)             # everyone above 70 to start the visit
            if tired:
                raise ValueError(not_ready_text(tired))
            visit.visit(message, self._minds(), notify=self.emit)
        out = visit.read(self._minds(), notify=self.emit, max_parts=parts)
        self._vitals()
        return {**out, "said": visit.said()}

    def handle_library_questions(self, book: str) -> dict:
        if self.lesson and not self.lesson.done:
            raise ValueError(f"The lesson \"{self.lesson.title}\" is still going on.")
        tired = low_energy(self.nanites)
        if tired:
            raise ValueError(not_ready_text(tired))
        self.lesson = BookQuestions.start(book, rng=self.rng)
        self.lesson.give(self._minds(), notify=self.emit)
        return self.lesson.state()

    def handle_private_message(self, text: str, before: str, by: str) -> dict:
        if self.lesson and not self.lesson.done:
            raise ValueError(f"The lesson \"{self.lesson.title}\" is still going on.")
        self.message = CreatorMessage(text, by, rng=self.rng, to=["Moiragen"], before=before)
        self.message.share(self._minds(), notify=self.emit)
        self.message.reply_all(self._minds(), notify=self.emit)
        return self.message.state()

    def handle_talk_to_moiragen(self, text: str) -> dict:
        self.emit("chat", **{"from": "user", "to": "Moiragen", "text": text})
        self.emit("thinking", who="Moiragen", about=text)
        reply = moiragen_speaks(self.moiragen, text, task="chat", recall_about=text, situation="")
        self.moiragen.remember("chat", f"The human said: {text} | I replied: {reply}", from_who="user")
        self.moiragen.save()
        self.emit("chat", **{"from": "Moiragen", "to": "user", "text": reply})
        self._vitals()
        return {"who": "Moiragen", "reply": reply}

    def handle_question(self, text: str) -> dict:
        self.emit("question", text=text)
        self.stage.post("user", "question", text, 1.0)
        d = self.moiragen.decide(text, self.nanites, notify=self.emit)
        self.emit("decision", **d)
        self.stage.post("Moiragen", "decision",
                        f"I chose {d['chosen']}'s idea for \"{text}\": {d['reason']}", 0.9,
                        decision_id=d["id"])
        for e in after_decision(d, self.nanites, self.moiragen, self.rng):
            self._social(e)
        if d.get("changed_after"):
            # A nanite disagreed and Moiragen changed his mind: the viewer updates its card.
            self.emit("choice_changed", **d)
        self._attend()
        self._vitals()
        return d

    # ---------- one tick of life ----------

    def tick(self) -> None:
        self.tick_count += 1
        active = self.active   # False = you are away, everyone rests (see _check_presence)

        # 1. SENSE (always: the body keeps watch over the laptop)
        s = self.body.sense()
        self.last_body = s
        self.moiragen.body_note = self.body.describe(s)
        self.emit("body", **s)
        if active:
            if s["state"] != "fine":
                self.stage.post("body", s["state"], s["why"], 0.85 if s["state"] == "hot" else 0.6)
            for name in s["energy"]["tired_nanites"]:
                self.stage.post("body", "tired", f"{name} is tired.", 0.35)
            for n in self.nanites.values():
                if needs_help(n):
                    self.stage.post(n.name, "hurt", f"{n.name} is hurt (health {n.health:.0f}).", 0.75)

        # 2. PREDICT (always learns what is normal; surprises only count while you are here)
        surprises = self.predictor.check_body(s)
        if not active:
            self._maybe_write_story()   # the one thing that still happens: once a day
            self._vitals()
            return
        for sur in surprises:
            text = f"{sur['what']} was {sur['got']}, I expected about {sur['expected']}."
            self.moiragen.remember("surprise", text, **sur)
            self.emit("surprise", text=text, **sur)
            self.stage.post("predictor", "surprise", text, sur["surprise"])

        # 3. LIVE (every SOCIAL_EVERY ticks, at most SOCIAL_PER_HOUR an hour)
        if self.tick_count % SOCIAL_EVERY == 0 and self._social_allowed():
            self.social_times.append(time.time())
            for e in social_round(self.nanites, self.rng, self.stage.history):
                self._social(e)
            # Now and then a nanite explains something to Moiragen, and he says what was new (v1.7).
            if self.rng.random() < TEACH_CHANCE:
                awake = [n for n in self.nanites.values() if n.energy > TEACH_MIN_ENERGY]
                if awake:
                    e = self.moiragen.hear_explanation(self.rng.choice(awake))
                    if e:
                        log_event("social_explain_to_moiragen", e["from"], text=e["text"],
                                  reflection=e["reflection"])
                        self._social(e)

        # 4. REFLECT (on the newest decision from the last day not yet reflected on)
        day_ago = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
        unreflected = [d for d in self.moiragen.decisions.values()
                       if not d.get("reflected") and d["time"] >= day_ago]
        if unreflected:
            r = self.moiragen.reflect(unreflected[-1])
            self.emit("reflection", **r)
            if r["about_me"]:
                self.stage.post("Moiragen", "reflection", f"About me: {r['about_me']}", 0.5)

        # 5. ATTEND
        self._attend()

        # 6. STORY
        self._maybe_write_story()

        self.moiragen.save()
        for n in self.nanites.values():
            n.save()
        self._vitals()

    def _attend(self) -> None:
        """Let thoughts compete, and react to the winner."""
        winner = self.stage.compete(self.rng)
        if winner is None:
            return
        surprise = self.predictor.events.observe(winner.kind)
        if surprise is not None and surprise >= 0.85 and winner.kind != "surprise":
            expected = self.predictor.events.predict()
            log_event("event_surprise", "Moiragen", event_kind=winner.kind, surprise=surprise)
            self.emit("surprise", text=f"I did not expect '{winner.kind}' now.", surprise=surprise,
                      what="event", got=winner.kind, expected=expected)

        if (winner.importance >= INNER_THOUGHT_MIN and winner.source != "user"
                and time.time() - self.last_inner >= INNER_THOUGHT_GAP):
            self.last_inner = time.time()
            thought = self.moiragen.inner_thought(f"{winner.source}: {winner.text}")
            self.emit("inner", text=thought, about=winner.as_dict())

    def _on_spotlight(self, winner) -> None:
        """Broadcast: everyone learns what won attention; important things are remembered."""
        self.emit("stage", **winner.as_dict())
        if winner.importance >= BROADCAST_MIN:
            for n in self.nanites.values():
                if n.name != winner.source:
                    n.remember("noticed", f"Everyone's attention went to: {winner.source}: {winner.text[:150]}")

    def _maybe_write_story(self) -> None:
        """Yesterday's story if it was missed; today's after STORY_HOUR."""
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        today = date.today().isoformat()
        for day, due in ((yesterday, True), (today, datetime.now().hour >= STORY_HOUR)):
            if due and not story_path(day).exists():
                text = write_daily_story(self.moiragen, day)
                if text:
                    self.emit("story", day=day, text=text)
                    return  # one story per tick is enough work

    # ---------- running ----------

    def step(self, wait: float | None = None) -> None:
        """Handle one question if one is waiting (up to `wait` seconds), else tick."""
        self._check_presence()
        try:
            fn, args, reply = self.inbox.get(timeout=wait if wait is not None else self.tick_seconds)
        except queue.Empty:
            self.tick()
            return
        try:
            reply.put(fn(*args))
        except Exception as e:
            reply.put(e)
            raise

    def run(self) -> None:
        """The endless loop (until stop()). Errors are logged, never fatal."""
        self.emit("awake", text="Moiragen is awake.")
        failures = 0  # errors in a row
        while not self._stop.is_set():
            try:
                self.step()
                if failures:
                    self.emit("awake", text="Moiragen's brain is working again.")
                failures = 0
            except Exception as e:
                failures += 1
                if isinstance(e, BrainError):
                    text = "I can't reach my brain (is the Ollama app running?). I'll keep trying."
                else:
                    text = f"Something went wrong: {e!r}"
                # Report the first error, then only every 10th, so the log is not flooded.
                if failures == 1 or failures % 10 == 0:
                    log_event("error", "mind", text=repr(e), failures=failures)
                    self.emit("error", text=text)
                # Wait longer after each failure in a row (2s, 4s, 8s ... up to 60s).
                self._stop.wait(min(60, 2 ** failures))
        self.emit("asleep", text="Moiragen's loop stopped.")

    def start(self) -> None:
        self.journal.start()               # catches up on anything missed, then follows the log
        self._thread = threading.Thread(target=self.run, name="moiragen-mind", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 120) -> None:
        self._stop.set()
        self.inbox.put((lambda: None, (), queue.Queue(maxsize=1)))  # wake the loop if it is waiting
        if self._thread:
            self._thread.join(timeout)
        self.fall_asleep("the app is closing")      # (closing the window abruptly skips this; waking still reassures)
        self.journal.stop()
