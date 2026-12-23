"""Card P1-02 (laptop half): pictures to the model, each approved at the console (brain/vision/frames.py, approval.py,
showpicture.py; Console.confirm_numbered; the wait in the agent loop). SimBody, a fake model, a fake viewer: no network,
no window, no spend."""

from __future__ import annotations

import asyncio
import base64
import json
import time

import pytest

import brain.agent.loop as L
import brain.vision.frames as F
from brain import companion as C
from brain import obs
from brain.agent.tools import InputSource
from brain.body.base import BodyBusy, BodyError
from brain.body.sim import SimBody
from brain.body.types import Image
from brain.chat import ChatOptions, run_chat
from brain.limits import (FRAME_FRESH_S, FRAME_MAX_EDGE_PX, FRAMES_KEPT, MODEL_COPY_JPEG_QUALITY, PICTURE_AGE_NOTE_S,
                          PICTURE_APPROVAL_GRACE_S, PICTURE_APPROVAL_TIMEOUT_S, PICTURE_DELETE_RETRY_S, PICTURE_KEEP_S)
from brain.transport.protocol import now_us
from brain.vision import approval as A
from brain.vision.frames import FrameBroker, model_copy
from brain.vision.showpicture import open_picture
from fakes import run
from fakes.models import FakeModel, text_reply, tool_reply
from tests.test_agent_loop import Events, console, make
from tests.test_companion import Typed, typed_lines, with_typed
from tests.test_mic_check import _sim_config
from tests.test_talk import until

cv2 = pytest.importorskip("cv2")
LOOK = ("capture_image", {"reason": "look"})


def still(n: int = 1, *, age_s: float = 0.0) -> Image:
    return Image(f"img-{n}", "jpeg", 4, 3, b"\xff\xd8 picture %d" % n, now_us() - int(age_s * 1e6))


def blob(model: FakeModel) -> str:
    return json.dumps(model.requests[-1].messages)


def sent(model: FakeModel) -> list[bytes]:
    """The pictures in the last request, as bytes."""
    found: list[bytes] = []

    def walk(v):
        if isinstance(v, dict):
            if v.get("type") == "image":
                found.append(base64.b64decode(v["source"]["data"]))
            for x in v.values():
                walk(x)
        elif isinstance(v, list | tuple):
            for x in v:
                walk(x)

    walk(model.requests[-1].messages)
    return found


# ---- the frame broker ------------------------------------------------------------------------------------------------


class CameraBody(SimBody):
    """Counts stills, takes `slow_s` over each and refuses a second request meanwhile, as a real body does."""

    def __init__(self, slow_s: float = 0.0):
        super().__init__()
        self.slow_s, self.taken, self.edges, self.busy, self.fail = slow_s, 0, [], False, None

    async def capture_image(self, *, max_edge_px: int = 640) -> Image:
        if self.busy:
            raise BodyBusy("one at a time")
        self.busy = True
        try:
            await asyncio.sleep(self.slow_s)
        finally:
            self.busy = False
        if self.fail is not None:
            raise self.fail
        self.taken += 1
        self.edges.append(max_edge_px)
        return still(self.taken)


def test_everyone_who_asks_while_a_still_is_taken_gets_that_one_and_a_fresh_one_is_used_again():
    async def go():
        t = [100.0]
        body = CameraBody(0.02)
        broker = FrameBroker(body, now=lambda: t[0])
        a, b, c = await asyncio.gather(broker.still(), broker.still(), broker.still())
        assert a is b is c and body.taken == 1 and body.edges == [FRAME_MAX_EDGE_PX]
        t[0] += FRAME_FRESH_S - 0.01
        assert await broker.still() is a
        t[0] += 0.02
        assert (await broker.still()).image_id == "img-2"
        broker.close()

    run(go())


def test_a_still_already_old_by_its_own_time_is_not_fresh():
    async def go():
        body = CameraBody()
        broker = FrameBroker(body)
        broker._frames.append((time.monotonic(), still(9, age_s=FRAME_FRESH_S + 1)))
        assert broker.newest() is None and (await broker.still()).image_id == "img-1"
        broker.close()

    run(go())


def test_a_cancelled_asker_does_not_take_the_still_from_the_others_and_an_error_reaches_them_all():
    async def go():
        body = CameraBody(0.03)
        broker = FrameBroker(body)
        first, second = asyncio.create_task(broker.still()), asyncio.create_task(broker.still())
        await asyncio.sleep(0.005)
        first.cancel()
        assert (await second).image_id == "img-1" and first.cancelled()
        body.fail = BodyBusy("camera not open")
        got = await asyncio.gather(broker.still(0), broker.still(0), return_exceptions=True)
        assert [type(e) for e in got] == [BodyBusy, BodyBusy]
        body.fail = None
        assert (await broker.still(0)).image_id == "img-2"
        broker.close()

    run(go())


def test_the_broker_holds_ten_stills_for_ten_minutes_at_most(monkeypatch):
    assert FRAMES_KEPT == 10 and PICTURE_KEEP_S == 600

    async def go():
        t = [0.0]
        broker = FrameBroker(CameraBody(), now=lambda: t[0])
        for _ in range(FRAMES_KEPT + 1):
            await broker.still(0)
        assert len(broker) == FRAMES_KEPT and broker._frames[0][1].image_id == "img-2"
        t[0] = PICTURE_KEEP_S - 1
        assert len(broker) == FRAMES_KEPT
        t[0] = PICTURE_KEEP_S
        assert len(broker) == 0
        await broker.still()
        broker.close()
        assert len(broker) == 0
        monkeypatch.setattr(F, "PICTURE_KEEP_S", 0.05)  # and by itself, with nobody asking
        idle = FrameBroker(CameraBody())
        await idle.still()
        await asyncio.sleep(0.15)
        assert not idle._frames

    run(go())


def test_the_model_copy_is_shrunk_never_enlarged_and_always_a_new_jpeg():
    import numpy as np

    png = cv2.imencode(".png", np.full((300, 400, 3), 90, np.uint8))[1].tobytes()
    image = Image("img-1", "png", 400, 300, png, 5)
    small, same = model_copy(image, 200), model_copy(image, 640)
    assert (small.width_px, small.height_px) == (200, 150) and (same.width_px, same.height_px) == (400, 300)
    for copy in (small, same):
        assert copy.encoding == "jpeg" and copy.image_id == "img-1" and copy.t_us == 5
        assert cv2.imdecode(np.frombuffer(copy.data, np.uint8), cv2.IMREAD_COLOR).shape[:2] == (copy.height_px, copy.width_px)
    assert 50 <= MODEL_COPY_JPEG_QUALITY <= 95
    with pytest.raises(BodyError) as e:
        model_copy(still(), 640)
    assert e.value.code == "bad_image"


# ---- the numbered question -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("typed, answer", [("y 2", True), ("Y2", True), (" yes 2 ", True), ("n", False), ("no", False),
                                           ("n 2", False), ("/quit", False), (None, None)])
def test_a_numbered_question_takes_only_its_own_yes(typed, answer):
    async def go():
        t = Typed()
        t.console.start()
        task = asyncio.create_task(t.console.confirm_numbered("Send it?", 2))
        await asyncio.sleep(0)
        await t.type(typed)
        assert await task is answer
        if typed == "/quit":  # still reaches whoever reads the commands
            assert await anext(t.console.lines()) == "/quit"
        await t.console.aclose()

    run(go())


@pytest.mark.parametrize("typed", ["y", "yes", "y 1", "yes 1", "n 1", "y 12", "y 2 please", "y -2", "y 02", "2", "", "ok"])
def test_an_answer_without_this_number_is_asked_again_and_never_a_yes(typed):
    async def go():
        t = Typed()
        t.console.start()
        task = asyncio.create_task(t.console.confirm_numbered("Send it?", 2, timeout_s=0.3))
        await asyncio.sleep(0)
        await t.type(typed)
        assert not task.done() and "does not answer question 2" in t.shown[-1]
        assert await task is None
        await t.console.aclose()

    run(go())


# ---- the approver ----------------------------------------------------------------------------------------------------


class Desk:
    """An approver over a typed console and a fake viewer that remembers what each file held."""

    def __init__(self, tmp_path, **kw):
        self.t = Typed()
        self.folder = tmp_path / A.LOOK_DIR
        self.seen: list[tuple[str, bytes]] = []
        self.opens = True
        self.approval = A.ConsoleApproval(tmp_path, self.t.console, self.show, live=True, run_id="r-test", **kw)

    def show(self, path):
        self.seen.append((path.name, path.read_bytes()))
        return self.opens

    async def ask(self, image):
        n = len(self.t.shown)
        task = asyncio.create_task(self.approval(image))
        await until(lambda: len(self.t.shown) > n or task.done())
        return task

    def files(self):
        """What the folder holds, without the run's lock file."""
        return sorted(p.name for p in self.folder.glob("*") if p.suffix != ".lock") if self.folder.exists() else []


@pytest.mark.parametrize("typed, ok, outcome", [("y 1", True, "approved"), ("n", False, "refused"),
                                                (None, False, "no_answer")])
def test_the_exact_picture_is_shown_asked_about_and_deleted_whatever_the_answer(tmp_path, typed, ok, outcome):
    async def go():
        d = Desk(tmp_path)
        d.t.console.start()
        image = still()
        task = await d.ask(image)
        assert d.seen == [("picture-1_r-test.jpg", image.data)] and d.files() == ["picture-1_r-test.jpg"]
        assert "picture 1" in d.t.shown[0] and "Anthropic" in d.t.shown[0]
        await d.t.type(typed)
        assert await task is ok and d.files() == []
        await d.t.console.aclose()

    with Events() as ev:
        run(go())
    e, = ev.types("picture.approval")
    assert e["f"]["outcome"] == outcome and e["f"]["number"] == 1


def test_a_late_yes_to_the_last_picture_does_not_approve_the_next_one(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "PICTURE_APPROVAL_TIMEOUT_S", 0.15)

    async def go():
        d = Desk(tmp_path)
        d.t.console.start()
        assert await (await d.ask(still(1))) is False  # nobody answered in time
        second = await d.ask(still(2))
        await d.t.type("y 1", "y", "yes")  # typed for the first; the second question is on the screen by now
        assert not second.done() and await second is False
        monkeypatch.setattr(A, "PICTURE_APPROVAL_TIMEOUT_S", 5.0)
        third = await d.ask(still(3))
        await d.t.type("y 3")
        assert await third is True
        await d.t.console.aclose()

    run(go())
    assert 10 <= PICTURE_APPROVAL_TIMEOUT_S <= 300 and PICTURE_APPROVAL_TIMEOUT_S < PICTURE_KEEP_S


def test_a_picture_that_cannot_be_shown_or_asked_about_is_withheld_without_a_question(tmp_path):
    async def go():
        d = Desk(tmp_path)
        assert await d.approval(still()) is False and d.seen == []  # the console is not being read yet
        d.t.console.start()
        d.opens = False
        assert await d.approval(still()) is False and d.files() == []
        png = Image("img-2", "png", 4, 3, b"x")
        assert await d.approval(png) is False and len(d.seen) == 1
        d.opens = True
        d.folder.rmdir()
        d.folder.write_text("a file where the folder should be")
        assert await d.approval(still()) is False
        await d.t.type(None)
        assert await d.approval(still()) is False  # the end of input: nobody can answer
        assert d.t.shown == [] and len(d.seen) == 1
        await d.t.console.aclose()

    with Events() as ev:
        run(go())
    assert [e["f"]["outcome"] for e in ev.types("picture.approval")] == ["nobody_to_ask", "not_shown", "not_shown",
                                                                    "not_shown", "nobody_to_ask"]


def test_a_cancelled_question_deletes_its_picture_and_says_so(tmp_path):
    async def go():
        d = Desk(tmp_path)
        d.t.console.start()
        task = await d.ask(still())
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and d.files() == [] and "withdrawn" in d.t.shown[-1]
        await d.t.console.aclose()

    run(go())


def test_a_picture_that_cannot_be_deleted_is_tried_again_and_a_crash_leftover_goes_at_the_start(tmp_path, monkeypatch):
    assert 1 <= PICTURE_DELETE_RETRY_S <= 60
    monkeypatch.setattr(A, "PICTURE_DELETE_RETRY_S", 0.05)
    (tmp_path / A.LOOK_DIR).mkdir()
    (tmp_path / A.LOOK_DIR / "picture-7_r-old.jpg").write_bytes(b"left by a crash")
    (tmp_path / A.LOOK_DIR / "notes.txt").write_text("not ours")
    held = [True]
    real = type(tmp_path).unlink

    def unlink(self, missing_ok=False):
        if held[0]:
            raise PermissionError("in use")
        real(self, missing_ok=missing_ok)

    async def go():
        A.sweep_leftovers(tmp_path)
        d = Desk(tmp_path)
        assert d.files() == ["notes.txt"]
        d.t.console.start()
        monkeypatch.setattr(type(tmp_path), "unlink", unlink)
        task = await d.ask(still())
        await d.t.type("n")
        assert await task is False and "picture-1_r-test.jpg" in d.files()
        assert [p.name for p in d.approval.close()] == ["picture-1_r-test.jpg"]
        held[0] = False
        d.approval._retry()
        await until(lambda: d.files() == ["notes.txt"])
        assert d.approval.close() == []
        await d.t.console.aclose()

    with Events() as ev:
        run(go())
    assert len(ev.types("picture.file_kept")) == 1


@pytest.mark.parametrize("live", [True, False])
def test_the_question_says_how_long_an_approved_picture_is_sent_again(tmp_path, live):
    async def go():
        d = Desk(tmp_path)
        d.approval.live = live
        d.t.console.start()
        task = await d.ask(still())
        asked = " ".join(d.t.shown)
        assert "sent again with your later questions" in asked and f"up to {PICTURE_KEEP_S / 60:g} minutes" in asked
        await d.t.type("n")
        await task
        await d.t.console.aclose()

    run(go())


@pytest.mark.parametrize("command", ["info", "health"])
def test_every_command_deletes_what_a_crash_left_but_not_a_running_brains_picture(tmp_path, monkeypatch, command):
    import brain.__main__ as M

    monkeypatch.setattr(M, "load_config", lambda: _sim_config(tmp_path))
    monkeypatch.setattr("brain.egress.install_guard", lambda policy: None)
    look = tmp_path / A.LOOK_DIR
    look.mkdir()
    (look / "picture-7_r-old.jpg").write_bytes(b"left by a crash")
    (look / "run-r-old.lock").write_bytes(b"")

    async def go():
        d = Desk(tmp_path)  # another brain, its question waiting
        d.t.console.start()
        task = await d.ask(still())
        M.main([command])
        assert sorted(p.name for p in look.iterdir()) == ["picture-1_r-test.jpg", "run-r-test.lock"]
        await d.t.type("n")
        await task
        assert list(look.iterdir()) == [] and d.approval.close() == []
        await d.t.console.aclose()

    run(go())


def test_the_viewer_opens_only_a_jpg_file_that_is_there(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr("os.startfile", lambda p: opened.append(p), raising=False)
    for name in ("a.exe", "a.jpg.lnk", "a.png"):
        (tmp_path / name).write_bytes(b"x")
        assert open_picture(tmp_path / name) is False
    assert open_picture(tmp_path / "missing.jpg") is False and opened == []
    (tmp_path / "a.jpg").write_bytes(b"x")
    assert open_picture(tmp_path / "a.jpg") is True and len(opened) == 1

    def no_viewer(p):
        raise OSError("no application")

    monkeypatch.setattr("os.startfile", no_viewer, raising=False)
    assert open_picture(tmp_path / "a.jpg") is False


# ---- the wait in the agent loop --------------------------------------------------------------------------------------


def test_the_time_a_person_takes_is_not_the_turns_and_the_bytes_asked_about_are_the_bytes_sent(monkeypatch):
    monkeypatch.setattr(L, "MAX_TURN_SECONDS", 0.6)
    monkeypatch.setattr(L, "TURN_GRACE_S", 0.1)

    async def go():
        model = FakeModel([tool_reply(LOOK), tool_reply(LOOK), text_reply("A card.")])
        agent, body, _, _ = make(model)
        asked = []

        async def slow(image):
            asked.append(image.data)
            await asyncio.sleep(0.5)  # twice: together longer than the whole turn and its grace
            return True

        agent.approve_picture = slow
        async with body:
            r = await agent.run_turn(console("look twice"))
        assert r.outcome == "ok" and sent(model) == asked and len(asked) == 2
        assert all(data.startswith(b"\xff\xd8") for data in asked)

    run(go())


@pytest.mark.parametrize("answer", ["hangs", False, "yes", 1, None])
def test_no_answer_and_anything_but_true_withhold_and_nobody_is_asked_again_in_the_turn(monkeypatch, answer):
    monkeypatch.setattr(L, "PICTURE_APPROVAL_TIMEOUT_S", 0.05)
    monkeypatch.setattr(L, "PICTURE_APPROVAL_GRACE_S", 0.05)
    assert PICTURE_APPROVAL_GRACE_S > 0

    async def go():
        model = FakeModel([tool_reply(LOOK), tool_reply(LOOK), text_reply("I can't see."), tool_reply(LOOK), text_reply("No.")])
        agent, body, _, _ = make(model)
        asked = []

        async def approve(image):
            asked.append(image)
            if answer == "hangs":
                await asyncio.sleep(60)
            return answer

        agent.approve_picture = approve
        async with body:
            r = await agent.run_turn(console("look"))
            assert r.outcome == "ok" and len(asked) == 1 and sent(model) == []
            assert blob(model).count("is not shown to you") == 2 and blob(model).count("not approved at the console") == 2
            await agent.run_turn(console("look again"))  # a new question may ask again
        assert len(asked) == 2

    run(go())


@pytest.mark.parametrize("where", ["tool", "input"])
def test_an_interrupt_withdraws_the_question_and_no_call_follows(where):
    async def go():
        model = FakeModel([tool_reply(LOOK)] if where == "tool" else [])
        agent, body, _, _ = make(model)
        waiting, ended = asyncio.Event(), []

        async def approve(image):
            waiting.set()
            try:
                await asyncio.sleep(60)
            finally:
                ended.append(1)

        agent.approve_picture = approve
        async with body:
            images = (await body.capture_image(),) if where == "input" else ()
            turn = asyncio.create_task(agent.run_turn(L.TurnInput("look", InputSource.LOCAL_CONSOLE, "look", images)))
            await asyncio.wait_for(waiting.wait(), 5)
            assert await agent.interrupt() is True
            r = await asyncio.wait_for(turn, 5)
        assert r.outcome == "cancelled" and ended == [1] and len(model.requests) == (1 if where == "tool" else 0)

    run(go())


def test_cancelling_the_turn_itself_is_not_mistaken_for_a_withdrawn_question():
    async def go():
        agent, body, _, _ = make(FakeModel([tool_reply(LOOK)]))
        waiting = asyncio.Event()

        async def approve(image):
            waiting.set()
            await asyncio.sleep(60)

        agent.approve_picture = approve
        async with body:
            turn = asyncio.create_task(agent.run_turn(console("look")))
            await asyncio.wait_for(waiting.wait(), 5)
            turn.cancel()
            await asyncio.gather(turn, return_exceptions=True)
        assert turn.cancelled()

    run(go())


def test_an_old_picture_comes_with_its_age():
    async def go():
        model = FakeModel([], default=text_reply("ok"))
        agent, _, _, _ = make(model)
        agent.approve_picture = lambda image: True
        await agent.run_turn(L.TurnInput("look", InputSource.LOCAL_CONSOLE, "look", (still(1, age_s=40),)))
        assert "taken 40 seconds ago" in blob(model)
        agent.reset()
        await agent.run_turn(L.TurnInput("look", InputSource.LOCAL_CONSOLE, "look", (still(2),)))
        assert "seconds ago" not in blob(model)
        assert 1 <= PICTURE_AGE_NOTE_S <= 10

    run(go())


def test_an_approved_picture_leaves_the_conversation_after_its_time_even_when_nothing_happens(monkeypatch):
    monkeypatch.setattr(L, "PICTURE_KEEP_S", 0.1)

    async def go():
        model = FakeModel([], default=text_reply("ok"))
        agent, _, _, _ = make(model)
        agent.approve_picture = lambda image: True
        await agent.run_turn(L.TurnInput("look", InputSource.LOCAL_CONSOLE, "look", (still(),)))
        kept = agent._kept[0]
        assert len(sent(model)) == 1 and '"image"' in json.dumps(kept.messages)
        await asyncio.sleep(0.25)
        assert '"image"' not in json.dumps(kept.messages) and L.IMAGE_REMOVED_NOTE in json.dumps(kept.messages)

    run(go())


def test_a_picture_due_in_the_middle_of_a_turn_goes_when_the_turn_ends(monkeypatch):
    async def go():
        seen = []
        model = FakeModel([text_reply("ok"), lambda request: (step(request), tool_reply(("get_body_status", {})))[1],
                           lambda request: (step(request), text_reply("done"))[1]])
        agent, body, _, _ = make(model)
        agent.approve_picture = lambda image: True

        def step(request):
            seen.append(json.dumps(request.messages).count('"type": "image"'))
            monkeypatch.setattr(L, "PICTURE_KEEP_S", 0.0)  # it falls due after the first call
            agent._drop_old_pictures()

        async with body:
            await agent.run_turn(L.TurnInput("look", InputSource.LOCAL_CONSOLE, "look", (still(),)))
            await agent.run_turn(console("status?"))
        assert seen == [1, 1] and '"image"' not in json.dumps(agent._kept[0].messages)

    run(go())


# ---- chat and talk, end to end ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("typed, count", [("y 1", 1), ("n", 0)])
@pytest.mark.parametrize("first", ["/look what is it?", "look around"])
def test_chat_shows_asks_and_sends_only_what_was_approved(tmp_path, monkeypatch, typed, count, first):
    model = FakeModel([tool_reply(LOOK), text_reply("I see.")] if first.startswith("look") else [text_reply("I see.")])
    monkeypatch.setattr("brain.agent.scripted.ScriptedModel", lambda: model)
    shown: list[bytes] = []
    out: list[str] = []

    async def go():
        q: asyncio.Queue = asyncio.Queue()
        body = SimBody()
        task = asyncio.create_task(run_chat(_sim_config(tmp_path), body, options=ChatOptions(trace=False), out=out.append,
                                            lines=typed_lines(q), show_picture=lambda p: shown.append(p.read_bytes()) or True))
        q.put_nowait(first)
        await until(lambda: any("to approve, n to refuse" in line for line in out))
        q.put_nowait(typed)
        await until(lambda: any("[t-1 " in line for line in out))
        q.put_nowait("/quit")
        assert await asyncio.wait_for(task, 20) == 0
        assert L.ASKING_LINE in " ".join(s[1] for s in body.spoken)

    run(go())
    assert sent(model) == shown * count and len(shown) == 1
    assert any("nothing leaves this computer" in line for line in out)  # not --live: the question says so
    assert list((tmp_path / A.LOOK_DIR).iterdir()) == []


def test_with_nobody_at_the_console_chat_withholds_and_opens_nothing(tmp_path, monkeypatch):
    model = FakeModel([tool_reply(LOOK), text_reply("I can't see.")])
    monkeypatch.setattr("brain.agent.scripted.ScriptedModel", lambda: model)
    monkeypatch.setattr("os.startfile", lambda p: pytest.fail("a window was opened"), raising=False)
    out: list[str] = []

    async def lines():
        yield "look"
        yield "y 1"
        yield None

    assert run(run_chat(_sim_config(tmp_path), SimBody(), options=ChatOptions(trace=False), lines=lines(), out=out.append)) == 0
    assert any("all withheld" in line for line in out) and sent(model) == []


@pytest.mark.parametrize("tty, asks", [(True, True), (False, False), (None, False)])
def test_only_a_console_someone_types_at_can_approve(monkeypatch, tty, asks):
    class In:
        def isatty(self):
            return tty

    monkeypatch.setattr("sys.stdin", None if tty is None else In())
    assert C.someone_types_here() is asks


def test_talk_asks_at_the_console_and_a_press_withdraws_the_question(tmp_path, monkeypatch):
    import brain.talk as T

    model = FakeModel([tool_reply(LOOK), tool_reply(LOOK), text_reply("A card.")])
    shown: list[bytes] = []
    real = T.run_talk
    monkeypatch.setattr(T, "run_talk", lambda *a, **k: real(*a, show_picture=lambda p: shown.append(p.read_bytes()) or True, **k))

    async def script(q, body, out, stop):
        def questions():
            return sum("to approve, n to refuse" in line for line in out)

        await until(lambda: body.streams)
        body.say()
        await until(lambda: questions() == 1)
        body.say()  # speaks again instead of answering
        await until(lambda: any("question 1 is withdrawn" in line for line in out))
        await until(lambda: questions() == 2)
        q.put_nowait("y 1")
        await until(lambda: any("does not answer question 2" in line for line in out))
        q.put_nowait("y 2")
        await until(lambda: any("agent> A card." in line for line in out))
        q.put_nowait("/quit")

    code, out, events, _ = with_typed(monkeypatch, tmp_path, script, model=model)
    assert code == 0 and len(shown) == 2 and sent(model) == [shown[1]]
    assert any("Anthropic" in line for line in out)  # the paid model: the question says where it would go
    assert [e["f"]["outcome"] for e in events if e["type"] == "picture.approval"] == ["withdrawn", "approved"]
    assert obs.LOG.run_id not in "".join(line for line in out)
