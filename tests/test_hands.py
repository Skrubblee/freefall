"""Tests for drawing, dragging, waiting and effort, on a simulated PC (no questions to Claude, no real mouse).

Run:  python -m tests.test_hands
"""

from __future__ import annotations

import math
import threading
import time

from skyhand import strokes
from skyhand.actions import Stopped
from skyhand.effort import effort_for
from skyhand.quick import QuickRunner, is_release, match
from skyhand.subscription import Action, to_member
from tests import sim

results = []


def check(name: str, ok: bool, info=""):
    results.append(bool(ok))
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f"  ({info})" if info != "" else ""))


def stop_all(pc, stream):
    stream.stop()
    pc.close()


def run(ex, **kw):
    return ex.run(*to_member(Action(**kw)))


def test_geometry():
    pts = [(0, 0), (100, 80), (200, 0), (300, 90)]
    d = strokes.dense(pts)
    check("the curve goes through every point", all(min(math.dist(p, q) for q in d) < 1 for p in pts))
    square = [(0, 0), (100, 0), (100, 0), (100, 100), (100, 100), (0, 100)]
    check("a repeated point is a sharp corner", all(min(math.dist((x, 0), q) for q in strokes.dense(square)) < 0.5
                                                    for x in range(0, 101, 10)))
    path = strokes.path([(0, 0), (50, 50)])
    check("a path ends exactly on the last point", path[-1][1:] == (50, 50))
    check("one point and repeated points work", len(strokes.path([(5, 5)])) == 1
          and len(strokes.path([(5, 5), (5, 5)])) >= 1)


def test_drawing():
    app = sim.Paint()
    pc, stream, ex, stop = sim.start(app)
    ex.start_tracking()
    for r in (12, 150):  # model pixels
        app.lines.clear()
        circle = [[600 + r * math.cos(a * math.pi / 4), 400 + r * math.sin(a * math.pi / 4)] for a in range(9)]
        t = time.perf_counter()
        run(ex, action="draw", strokes=[circle])
        took = time.perf_counter() - t
        k = 1920 / 1366
        pts = app.lines[0][2]
        middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(pts, pts[1:])]
        off = max(abs(math.dist(p, (600.5 * k, 400.5 * k)) - r * k) for p in pts + middles)
        check(f"a circle with radius {r} is round", len(app.lines) == 1 and len(pts) > 15
              and off < max(2, r * k * 0.04),
              f"at most {off:.1f} px off, {len(pts)} samples, {took:.2f} s")
    app.lines.clear()
    run(ex, action="draw", strokes=[[[300, 300], [400, 350]], [[500, 300], [600, 350]], [[700, 400]]])
    check("the pen lifts between strokes, a single point is a dot", len(app.lines) == 3
          and len(app.lines[2][2]) == 1)
    check("your pointer is back where it was", pc.pos == ex.home == (960, 1060))
    app.lines.clear()
    try:
        run(ex, action="draw", strokes=[[[300, 300], [400, 350]], [[500, 300], [5000, 350]]])
        check("a bad point is refused", False)
    except ValueError:
        check("a bad point is refused before anything is drawn", not app.lines)

    ex.start_tracking()
    long = [[200 + 900 * (i % 2), 200 + 8 * i] for i in range(40)]
    threading.Timer(0.5, lambda: setattr(pc, "pos", (1500, 900))).start()
    t = time.perf_counter()
    try:
        run(ex, action="draw", strokes=[long])
        check("moving the mouse stops a stroke", False)
    except Stopped:
        check("moving the mouse stops a stroke and lifts the pen", not pc.down and stop.is_set(),
              f"{time.perf_counter() - t:.2f} s")
    stop_all(pc, stream)


def test_dragging():
    app = sim.TwoScreens()
    pc, stream, ex, stop = sim.start(app)
    ex.start_tracking()
    run(ex, action="drag", x=600, y=226, to_x=700, to_y=200, to_screen=1)
    check("a window can be dragged to the other screen", app.x < -600, f"x={app.x}")
    check("ctrl+scroll and shift+drag keep the key",
          to_member(Action(action="scroll", text="ctrl"))[1]["text"] == "ctrl"
          and to_member(Action(action="drag", x=1, y=1, to_x=2, to_y=2, text="shift"))[1]["text"] == "shift")
    stop_all(pc, stream)


def test_waiting():
    app = sim.SlowPage(delay=1.0)
    pc, stream, ex, stop = sim.start(app)
    time.sleep(0.2)
    run(ex, action="left_click", x=680, y=306)
    t = time.perf_counter()
    out = run(ex, action="wait", seconds=6)
    took = time.perf_counter() - t
    check("a page load is waited for, but not longer", app.page == 1 and took < 2.0, f"{out}, {took:.2f} s")
    t = time.perf_counter()
    out = run(ex, action="wait", seconds=1)
    check("nothing happening takes the full time", abs(time.perf_counter() - t - 1) < 0.2, out)
    t = time.perf_counter()
    run(ex, action="wait", seconds=0.7, exact=True)
    check("exact waits exactly", abs(time.perf_counter() - t - 0.7) < 0.1)
    threading.Timer(0.3, stop.set).start()
    t = time.perf_counter()
    try:
        run(ex, action="wait", seconds=10)
        check("a stop ends the wait", False)
    except Stopped:
        check("a stop ends the wait", time.perf_counter() - t < 0.6)
    stop_all(pc, stream)

    app = sim.Video()
    pc, stream, ex, stop = sim.start(app)
    time.sleep(1.5)
    run(ex, action="left_click", x=1100, y=250)
    t = time.perf_counter()
    out = run(ex, action="wait", seconds=5)
    check("a playing video isn't waited for", time.perf_counter() - t < 1.5, f"{out}, {time.perf_counter() - t:.2f} s")
    mark = ex.take_mark()
    check("a click on nothing is noticed next to a video", not stream.motion.changed(mark))
    check("a spot inside the video is known", stream.motion.in_motion(mark, 0.3, 0.5)
          and not stream.motion.in_motion(mark, 0.8, 0.5))
    run(ex, action="left_click", x=1000, y=535)
    check("a small reaction is noticed", stream.motion.changed(ex.mark))
    mark = ex.take_mark()
    app.playing = False
    check("pausing the video is noticed", stream.motion.changed(mark, timeout=2))
    stop_all(pc, stream)


def test_opening():
    from skyhand import windows
    pc, stream, ex, stop = sim.start(sim.Paint())
    real, opens = windows.open_windows, time.time() + 1.0
    windows.open_windows = lambda: ([("Untitled - Paint", (-1800, 100, -600, 900))] if time.time() > opens
                                    else []) + [("Some page", (0, 0, 1900, 1000))]
    try:
        t = time.perf_counter()
        out = run(ex, action="wait", window="paint", seconds=10)
        took = time.perf_counter() - t
        check("waits for the app's window and says where it is", 1 < took < 2.5 and "screen 1" in out
              and ex.opened_on == 1, f"{out}, {took:.1f} s")
        out = run(ex, action="wait", window="Photoshop", seconds=0.5)
        check("says so when no window opened", "no window" in out, out)
    finally:
        windows.open_windows = real
    stop_all(pc, stream)


def test_hold_phrases():
    R, L, M = "right", "left", "middle"
    for text, button, keys, seconds in (
        ("Håll in högerklick.", R, None, 600), ("Kan du hålla in höger musknapp?", R, None, 600),
        ("håll in högerfläck", R, None, 600), ("Håll in vänsterklick i 5 sekunder", L, None, 5),
        ("håll nere vänster", L, None, 600), ("Håll in mushjulet", None, None, None),
        ("Håll in W", None, "w", 600), ("Håll in dubbel-V i tio sekunder.", None, "w", 10),
        ("Håll in W och D", None, "w+d", 600), ("Håll in space", None, "space", 600),
        ("Håll in mellanslag i 2,5 sekunder", None, "space", 2.5), ("håll in W, shift och space", None, "shift+w+space", 600),
        ("Håll in shift, W och vänsterklick i en minut, tack", L, "shift+w", 60),
        ("Håll in vänsterpil", None, "left", 600), ("håll W nere", None, "w", 600),
        ("Håll in F5", None, "f5", 600), ("håll in E tills jag säger stopp", None, "e", 600),
        ("Hold right click", R, None, 600), ("Hold down the left mouse button for 3 seconds", L, None, 3),
        ("Hold W", None, "w", 600), ("hold shift and W for 2.5 seconds", None, "shift+w", 2.5),
        ("please hold down the spacebar", None, "space", 600), ("hold right arrow", None, "right", 600),
        ("Håll in middle click", M, None, 600),
        ("Okej bror, håll inne W hela tiden", None, "w", 600), ("Kan du typ hålla in W-knappen i typ 10 sek?", None, "w", 10),
        ("Håll in högra musknappen i en halv minut", R, None, 30), ("Håll in mellanslagstangenten", None, "space", 600),
        ("Tryck in och håll vänsterklicken åt mig", L, None, 600), ("hold the W button", None, "w", 600),
        ("håll in både W och space…", None, "w+space", 600), ("håll in W:et", None, "w", 600),
        # These are for Claude, or for nobody:
        ("Håll i nu!", None, None, None), ("Hold left", None, None, None), ("Håll höger nu", None, None, None),
        ("håll käften", None, None, None), ("håll i dig", None, None, None), ("hold on", None, None, None),
        ("håll in WASD", None, None, None), ("håll in W en stund", None, None, None),
        ("håll in höger och vänster", None, None, None), ("hold the door", None, None, None),
    ):
        q = match(text, game=False)
        got = (q.hold["button"], q.hold["text"], q.hold["duration"]) if q and q.hold else (None, None, None)
        check(f"hold: {text}", got == (button, keys, seconds), got if got != (button, keys, seconds) else "")
    for text, keys, seconds in (
        ("Gå framåt", "w", 600), ("gå bakåt i tre sekunder", "s", 3), ("Gå till vänster", "a", 600),
        ("gå åt höger", "d", 600), ("Spring framåt", "shift+w", 600), ("gå snett framåt höger", "w+d", 600),
        ("gå lite framåt", "w", 1), ("Gå upp och vänster i 2 sekunder", "w+a", 2), ("gå rakt fram", "w", 600),
        ("Walk forward", "w", 600), ("go left for 2 seconds", "a", 2), ("run forward", "shift+w", 600),
        ("go back", "s", 600), ("walk forward a bit", "w", 1), ("gå framåt och bakåt", None, None),
        ("gå lite framåt i 5 sekunder", "w", 5), ("Gå tillbaka", "s", 600), ("Fortsätt gå framåt", "w", 600),
        ("Keep running forward", "shift+w", 600), ("Go ahead", None, None), ("go right ahead", None, None),
        ("gå ner i storlek", None, None), ("gå till Timpa", None, None), ("gå runt", None, None),
    ):
        q = match(text, game=True)
        got = (q.hold["text"], q.hold["duration"]) if q and q.hold else (None, None)
        check(f"walk: {text}", got == (keys, seconds), got if got != (keys, seconds) else "")
    check("without a game, \"gå framåt\" goes to Claude and \"go back\" to the browser",
          match("gå framåt", game=False) is None and match("go back", game=False).dexter)
    check("in a game there is no Back button", match("bakåt", game=True) is None and match("bakåt", game=False).dexter)
    check("old quick commands still work", match("Pausa videon").dexter and match("scrolla ner").scroll == "down")
    check("letting go", all(map(is_release, ("Släpp högerklick", "släpp W", "stop holding shift and W", "release space",
                                             "sluta hålla in W", "Släpp!", "Stopp, stopp!", "Okej stopp", "Stopp bror",
                                             "Släpp W nu", "Släpp höger klick, tack", "Kan du släppa W?", "Sluta gå framåt",
                                             "let go", "släpp upp", "avbryt", "release the key", "stanna här", "stå still")))
          and not any(map(is_release, ("släpp låten", "release notes", "släpp in katten"))))


def test_holding():
    from pynput.keyboard import Key, KeyCode
    from pynput.mouse import Button
    pc, stream, ex, stop = sim.start(sim.Paint())
    W, D = KeyCode.from_vk(0x57), KeyCode.from_vk(0x44)
    for button in (Button.right, Button.left, Button.middle):
        pc.log.clear()
        ex.start_tracking()
        run(ex, action="hold", button=button.name, x=600, y=400, seconds=0.5)
        what, seconds, _ = pc.log[0]
        check(f"holds {button.name}-click", what is button and abs(seconds - 0.5) < 0.1 and not pc.pressed,
              f"{seconds:.2f} s")
    pc.log.clear()
    run(ex, action="hold", text="shift+w", button="left", seconds=1)
    down = {k: (round(s, 1), n) for k, s, n in pc.log}
    check("holds Shift, W and left-click together", set(down) == {Key.shift, W, Button.left}
          and all(abs(s - 1) < 0.15 for s, _ in down.values()), down)
    check("only the last key repeats, like on a keyboard", down[W][1] > 4 and down[Key.shift][1] == 0, down)
    run(ex, action="hold", text="w+d")
    check("without a time it stays down", set(pc.pressed) == {W, D} and ex.holding)
    run(ex, action="left_click", x=600, y=400)
    check("other actions work meanwhile", {W, D} <= set(pc.pressed))
    run(ex, action="release")
    check("release lets go of everything", not pc.pressed and not ex.holding)

    def during(action, seconds=30, **kw):
        """Does something 0.4 s into a hold. Returns how long the hold lasted."""
        ex.start_tracking()
        threading.Timer(0.4, action).start()
        t = time.perf_counter()
        try:
            run(ex, action="hold", text="w", button="right", seconds=seconds, **kw)
        except Stopped:
            pass
        ex.release_all()
        return time.perf_counter() - t

    took = during(stop.set)
    check("a stop lets go at once", took < 0.6 and not pc.pressed, f"{took:.2f} s")
    stop.clear()
    took = during(lambda: setattr(pc, "position", (300, 300)))
    check("moving the mouse lets go at once", took < 0.6 and not pc.pressed and stop.is_set(), f"{took:.2f} s")
    stop.clear()
    took = during(ex.release_all)
    check("released from outside: the hold ends and presses nothing more", took < 0.6 and not pc.pressed, f"{took:.2f} s")
    took = during(ex.end_task)
    late = ""
    try:
        run(ex, action="hold", text="w", seconds=2)
    except Stopped:
        late = "refused"
    check("after the task, a late action can't press anything", took < 0.6 and late and not pc.pressed, f"{took:.2f} s")
    said = []
    ex.interrupted = lambda: bool(said)
    took = during(lambda: said.append("go left"))
    check("saying something new lets go, without stopping the task", took < 0.6 and not pc.pressed
          and not stop.is_set(), f"{took:.2f} s")
    said.clear()

    quick = QuickRunner(stream, ex, sim.Quiet(), stop)
    pc.log.clear()
    pc.position = (700, 500)
    check("the spoken command holds where your pointer is", quick.run("Håll in högerklick i 1 sekund")
          and pc.log[0][0] is Button.right and abs(pc.log[0][1] - 1) < 0.15 and pc.pos == (700, 500)
          and quick.take_notes() == ["held right-click"])
    ex.start_tracking()
    try:
        run(ex, action="hold", seconds=1)
        check("hold without anything to hold is refused", False)
    except ValueError:
        check("hold without anything to hold is refused", not pc.pressed)
    stop_all(pc, stream)


def test_answers():
    """What Claude gets back from act (starts Claude Code, but never asks it anything)."""
    import queue

    import anyio

    from skyhand.subscription import SubscriptionAgent, find_claude
    try:
        find_claude()
    except FileNotFoundError:
        print("skip (Claude Code isn't installed)")
        return
    app = sim.SlowPage()
    pc, stream, ex, stop = sim.start(app)
    agent = SubscriptionAgent(stream, ex, sim.Quiet(), stop)
    agent._events = queue.Queue()
    ex.start_tracking()

    def act(x, y, **kw):
        out = anyio.run(lambda: agent.mcp.call_tool(
            "act", {"actions": [{"action": "left_click", "x": x, "y": y}], **kw}))
        out = out[0] if isinstance(out, tuple) else out
        return " ".join(c.text for c in out if c.type == "text"), sum(c.type == "image" for c in out)

    text, images = act(200, 600, done="Opened.")
    check("a missed click never counts as done", "Nothing on the screen changed" in text
          and images == 1 and agent._early is None)
    text, images = act(200, 600, look=[480, 140, 900, 260])
    check("look adds an enlarged picture", images == 2 and "Enlarged" in text)
    text, images = act(200, 600, look=[2000, 2000, 2100, 2100])
    check("a bad look says that the actions did run", images == 1 and "The actions were run" in text)
    act(680, 306, done="Opened.")
    check("a click that hits can finish the task", agent._early == "Opened.")
    agent.shutdown()
    stop_all(pc, stream)


def test_effort():
    for text in ("Pausa videon", "Öppna YouTube", "Pause the video", "Open Spotify and play some jazz",
                 "sätt på nästa video", "Vad står det här?"):
        check(f"fast: {text}", effort_for(text) == "low")
    for text in ("Rita en katt i Paint", "Draw a house", "lös det här sudokut", "Sort my downloads by size",
                 "Det funkade inte", "Öppna mejlet och sen kopiera koden och sedan klistra in den"):
        check(f"more thought: {text}", effort_for(text) == "medium")
    check("asked to think carefully", effort_for("Tänk noga och fyll i formuläret") == "high")
    check("a fixed level always wins", effort_for("Draw a house", "low") == "low")


if __name__ == "__main__":
    for test in (test_geometry, test_drawing, test_dragging, test_waiting, test_opening, test_hold_phrases,
                 test_holding, test_answers, test_effort):
        print(f"\n{test.__name__}")
        test()
    print(f"\n{sum(results)}/{len(results)} passed")
    raise SystemExit(0 if all(results) else 1)
