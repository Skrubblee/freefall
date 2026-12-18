"""Benchmark: the real engine with the real Claude, on the simulated PC, with a checked result.

It counts towards your Claude plan like normal use (a few short tasks per round).

Run:  python -m tests.bench [rounds] [folder for the drawings] [only these tasks, comma separated]
"""

from __future__ import annotations

import math
import re
import statistics
import sys
import time
from pathlib import Path

from skyhand import lang
from tests import sim

DOT = (1180, 620)


def circled(app, answer) -> bool:
    """A round, blue line around the red dot."""
    blue = [p for color, _, pts in app.lines if color == "#2563eb" for p in pts]
    if len(blue) < 8:
        return False
    d = [math.dist(p, DOT) for p in blue]
    angles = {int(math.degrees(math.atan2(y - DOT[1], x - DOT[0])) // 45) for x, y in blue}
    return len(angles) == 8 and min(d) > 14 and statistics.pstdev(d) / statistics.mean(d) < 0.12


TASKS = {
    "circle": (lambda: sim.Paint(DOT), "Pick the blue pen and draw a circle around the red dot", circled),
    "cat": (sim.Paint, "Draw a cute cat sitting, with a face, whiskers and a tail",
            lambda app, a: len(app.lines) >= 8),
    "slow page": (sim.SlowPage, "Open the November report, show the summary and tell me the total",
                  lambda app, a: "48213" in re.sub(r"\D", "", a)),
    "tiny text": (sim.SmallPrint, "What is the serial number? Write it out exactly",
                  lambda app, a: app.serial in a),
    "two screens": (sim.TwoScreens, "Drag the music player to the left screen",
                    lambda app, a: app.x < -600),
    "walk": (sim.Game, "Walk to the red flag", lambda app, a: math.dist(app.me, app.FLAG) < 90),
    "hold right": (sim.Game, "Hold right-click and remove all the conveyor belts", lambda app, a: not app.belts),
}


class Recorder(sim.Quiet):
    answer = ""

    def status(self, text, state="idle", sub=None):
        if state in ("done", "error", "stopped"):
            self.answer = text or ""


def main():
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    only = sys.argv[3].split(",") if len(sys.argv) > 3 else list(TASKS)
    lang.set_language("en")
    from skyhand.subscription import SubscriptionAgent
    table = []
    for name in only:
        make, command, passed = TASKS[name]
        for n in range(rounds):
            app, overlay = make(), Recorder()
            pc, stream, ex, stop = sim.start(app)
            agent = SubscriptionAgent(stream, ex, overlay, stop)
            time.sleep(4)  # let Claude Code warm up, like when Skyhand has been started
            t = time.perf_counter()
            agent.run_task(command)
            took = time.perf_counter() - t
            ok = bool(passed(app, overlay.answer))
            table.append((name, ok, took))
            print(f"### {name} {n + 1}: {'PASS' if ok else 'FAIL'} in {took:.1f} s – {overlay.answer[:120]!r}\n",
                  flush=True)
            if out and isinstance(app, sim.Paint):
                out.mkdir(parents=True, exist_ok=True)
                app.picture().save(out / f"{name}-{n + 1}.png")
            agent.shutdown()
            stream.stop()
            pc.close()
    print("task          passed   average time")
    for name in only:
        rows = [r for r in table if r[0] == name]
        print(f"{name:<13} {sum(r[1] for r in rows)}/{len(rows)}      {statistics.mean(r[2] for r in rows):.1f} s")


if __name__ == "__main__":
    main()
