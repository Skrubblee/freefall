"""Skyhand – start with:  python -m skyhand   (or start.bat)

Controls:
  Say "Hey Claude, <command>"        -> voice command (the microphone listens locally)
  Hold left Alt (or right Ctrl)       -> voice command (release when you're done talking)
  "Hey Claude, always listen"         -> no wake word needed; it only answers when you
                                         talk to it (off: "stop always listening")
  Type in the console + Enter         -> text command
  Talk/type while it works            -> corrects or changes the task right away
  Move the mouse                      -> you take over, the agent stops
  Esc twice quickly                   -> emergency stop
  "Hold right-click", "hold W"        -> holds it until you say "release" or move the mouse
  "Pause", "scroll down", "full screen" -> quick commands: done instantly, without asking Claude
  "Remember that …" / "Forget …"      -> memory kept between sessions
  Tray icon (by the clock)            -> pause mic, always listen, memory, start with Windows
  "always" in the console             -> toggle always-listen
  "new" in the console                -> forget the earlier context
  "memory" in the console             -> show what it remembers
  "quit" in the console               -> close the program
"""

from __future__ import annotations

import argparse
import atexit
import ctypes
import math
import queue
import re
import sys
import threading
import time

from pynput import keyboard

from . import lang
from .screen import ScreenStream, make_dpi_aware


def is_user_key(injected: bool) -> bool:
    """Skyhand's own key presses are marked "injected"; everything else is you,
    even while the agent is typing or waiting (so Esc Esc always works)."""
    return not injected


STOP_WORDS = {"stopp", "stop", "sluta", "avbryt", "stanna", "stoppa", "cancel", "halt", "abort"}
ALWAYS_OFF = re.compile(
    r"\b(sluta lyssna|lyssna inte) (alltid|hela tiden)|bara (med|när jag säger) hej claude|"
    r"\b(stop|don't|do not) (always )?listening( all the time| always)?\b|only (with|when i say) hey claude")
ALWAYS_ON = re.compile(r"^\W*(lyssna (alltid|hela tiden)|alltid lyssna|always listen|listen all the time)\W*$")


def main():
    ap = argparse.ArgumentParser(prog="skyhand", description="Voice-controlled computer use for Windows")
    ap.add_argument("--language", "--sprak", default="en", choices=sorted(lang.SPEECH),
                    help="the language you speak: en (default), sv, or auto")
    ap.add_argument("--engine", "--motor", default="subscription",
                    choices=["subscription", "api", "prenumeration"],
                    help="subscription = through Claude Code on your Claude subscription (default); "
                         "api = straight to the Claude API (faster, billed per token)")
    ap.add_argument("--claude", default=None, help="path to claude.exe (found automatically otherwise)")
    ap.add_argument("--login", "--logga-in", action="store_true",
                    help="log Skyhand in with the Claude account it should use (separate login)")
    ap.add_argument("--fastest", "--snabbast", action="store_true",
                    help="API mode only: fast mode (speed=fast, about twice the price per token)")
    ap.add_argument("--model", "--modell", default=None,
                    help="default: 'opus' in subscription mode, 'claude-opus-5-5' in API mode")
    ap.add_argument("--effort", default="auto", choices=["auto", "low", "medium", "high"],
                    help="how much Claude thinks: auto = fast for simple commands, more for hard ones")
    ap.add_argument("--whisper", default="large-v3-turbo",
                    help="Whisper model: large-v3-turbo (best), small (faster), base, medium, large-v3")
    ap.add_argument("--fps", type=int, default=15)
    ap.add_argument("--no-fallback", "--utan-fallback", action="store_true",
                    help="API mode: turn off the server-side fallback model for declined requests")
    ap.add_argument("--no-voice", "--utan-rost", action="store_true", help="no microphone at all")
    ap.add_argument("--follow-up", "--lyssna-efter", type=float, default=5.0,
                    help="seconds it keeps listening without the wake word after a task (0 = off)")
    ap.add_argument("--dexter", action="store_true",
                    help="let Dexter-1 (a small local model on the GPU) drive the mouse")
    ap.add_argument("--no-wake-word", "--utan-vakeord", action="store_true",
                    help='don\'t listen for "Hey Claude" (push to talk only)')
    ap.add_argument("--always-listen", "--alltid-lyssna", action="store_true",
                    help='listen all the time without "Hey Claude"; it only reacts when you talk to it')
    ap.add_argument("--real-mouse", "--min-mus", action="store_true",
                    help="move your own mouse pointer instead of Skyhand's own pointer")
    ap.add_argument("--background", "--bakgrund", action="store_true",
                    help="no console (used by autostart); output goes to the log file")
    ap.add_argument("--no-tray", "--utan-ikon", action="store_true", help="no icon by the clock")
    args = ap.parse_args()
    if args.engine == "prenumeration":
        args.engine = "subscription"
    lang.set_language(args.language)
    if args.background or sys.stdout is None or sys.stdin is None:
        from .tray import log_to_file
        log_to_file()
        args.background = True

    if args.login:
        from .subscription import DEFAULT_CONFIG_DIR, find_claude, login
        login(args.claude or find_claude(), DEFAULT_CONFIG_DIR)
        return

    make_dpi_aware()  # must happen before any window or screen capture is created

    from .actions import Executor, cursor_pos
    from .overlay import Overlay

    stop_event = threading.Event()
    dexter = None
    screen = ScreenStream(fps=30 if args.dexter else args.fps).start()
    bx0, by0, bx1, by1 = screen.bounds  # the overlay covers all screens; the orb sits on the primary
    overlay = Overlay(bx0, by0, bx1 - bx0, by1 - by0, primary=screen.primary)
    executor = Executor(screen, stop_event, on_click=overlay.ripple, cursor=overlay,
                        own_cursor=not args.real_mouse)
    if args.engine == "api":
        from .agent import Agent
        args.model = args.model or "claude-opus-5-5"
        agent = Agent(screen, executor, overlay, stop_event, model=args.model,
                      fast=args.fastest, effort=args.effort, fallbacks=not args.no_fallback)
    else:
        from .subscription import SubscriptionAgent
        args.model = args.model or "opus"
        if args.dexter:
            from .dexter import DexterHands
            dexter = DexterHands(screen, executor, stop_event)
            dexter.start_in_background()
        agent = SubscriptionAgent(screen, executor, overlay, stop_event, model=args.model,
                                  claude_path=args.claude, dexter=dexter, effort=args.effort)
    atexit.register(executor.end_task)  # no key may stay down when the program ends …
    on_close = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(  # … or its window is closed
        lambda event: (event != 0 and executor.end_task(), 0)[1])
    ctypes.windll.kernel32.SetConsoleCtrlHandler(on_close, 1)
    commands: queue.Queue[str] = queue.Queue()
    from .quick import QuickRunner, is_release
    quick = QuickRunner(screen, executor, overlay, stop_event, dexter=dexter)
    # Anything new you say ends a long hold (a held mouse button or key).
    executor.interrupted = lambda: (not agent.pending.empty()
                                    or (quick.running and not commands.empty()))

    print(f"{len(screen.monitors)} screen(s): {screen.layout_text()}. "
          f"Starting on {screen.active.label(len(screen.monitors))}.")
    print(f"Spoken language: {lang.reply_language()}.")
    if args.engine == "api":
        print(f"API mode: {args.model}, effort {args.effort}, "
              f"{'FAST' if args.fastest else 'normal'} speed")
    else:
        acc = agent.account
        if acc:
            print(f"Subscription mode through Claude Code, model {args.model}, account: "
                  f"{acc.get('email')} ({acc.get('subscriptionType')})")
        else:
            print("Skyhand isn't logged in yet. Quit and run:  start.bat --login")

    def stop(reason: str):
        running = agent.running or quick.running
        if (running or executor.holding) and not stop_event.is_set():
            print(f"[skyhand] {reason}")
            stop_event.set()
        if not running:
            executor.release_all()

    def lets_go(text: str) -> bool:
        """Something is held down and you want it released."""
        # Also right after a hold: Claude may be about to start the next one.
        held = executor.holding or (agent.running and time.time() - executor.held_at < 5)
        return held and is_release(text)

    def command(text: str):
        text = text.strip()
        if not text:
            return
        if text.lower().strip(".!?,;\"' ") in STOP_WORDS:
            stop("Stop command.")
            return
        if lets_go(text):
            stop("Let go.")
            return
        low = text.lower()
        if voice and ALWAYS_OFF.search(low):
            voice.set_always(False)
            return
        if voice and ALWAYS_ON.search(low):
            voice.set_always(True)
            return
        if voice and voice.gate is not None:
            voice.gate.note_task(text)
        if agent.running:
            agent.pending.put(text)  # correction in the middle of the task
            overlay.status(f"Got it: {text}", "thinking")
        else:
            commands.put(text)

    # ---- worker thread ----
    def worker():
        while True:
            text = commands.get()
            if text is None:
                return
            print(f"[you] {text}")
            if quick.run(text):  # simple commands are done right away, without Claude
                getattr(agent, "notes", []).extend(quick.take_notes())
            else:
                agent.run_task(text)
            while not agent.pending.empty():  # things said right as it finished
                said = agent.pending.get_nowait()
                if not stop_event.is_set():  # after a stop, old corrections must not run
                    commands.put(said)
            if voice and commands.empty() and not stop_event.is_set():
                voice.follow_up(args.follow_up)  # keep talking without "Hey Claude"

    threading.Thread(target=worker, name="agent", daemon=True).start()

    # ---- take over with the mouse ----
    def watchdog():
        while True:
            time.sleep(0.04)
            if not agent.running or executor.moving_mouse or executor.expected is None:
                continue
            x, y = cursor_pos()
            ex, ey = executor.expected
            if math.hypot(x - ex, y - ey) > 12:
                stop("You moved the mouse – you're in control.")
                executor.expected = None

    threading.Thread(target=watchdog, name="watchdog", daemon=True).start()

    # ---- voice ----
    def make_gate():
        from .intent import IntentGate
        from .subscription import DEFAULT_CONFIG_DIR, claude_env, find_claude
        import tempfile
        from pathlib import Path
        return IntentGate(args.claude or find_claude(), claude_env(DEFAULT_CONFIG_DIR),
                          Path(tempfile.gettempdir()))

    voice = None
    if not args.no_voice:
        try:
            from .voice import Voice
            voice = Voice(on_text=command, on_status=overlay.status, model_size=args.whisper,
                          wake_word=not args.no_wake_word, on_level=overlay.level,
                          gate_factory=make_gate, always=args.always_listen, urgent=lets_go)
        except Exception as e:  # e.g. the audio library is missing
            print(f"[voice] Voice control is off ({e}). You can still type commands.")
            voice = None

    # ---- keyboard: push to talk and double Esc ----
    last_esc = [0.0]

    real_key = is_user_key
    ptt_keys = {keyboard.Key.ctrl_r, keyboard.Key.alt_l}
    ptt_key = [None]  # the key being held to talk right now
    kb = keyboard.Controller()

    def on_press(key, injected=False):
        if not real_key(injected):
            return
        if key in ptt_keys and voice:
            if ptt_key[0] is None:  # not on key repeat while it's held
                ptt_key[0] = key
                if key == keyboard.Key.alt_l:
                    # A lone Alt press opens the menu bar in Windows; an unused key
                    # (VK 0xE8) turns it into a combination so no menu opens.
                    kb.tap(keyboard.KeyCode.from_vk(0xE8))
                voice.start()
            return
        if ptt_key[0] is not None and voice:  # Alt+Tab, Ctrl+C …: a shortcut, not talking
            ptt_key[0] = None
            voice.cancel()
        if key == keyboard.Key.esc:
            now = time.time()
            if now - last_esc[0] < 0.5:
                stop("Emergency stop (Esc Esc).")
            last_esc[0] = now

    def on_release(key, injected=False):
        if key == ptt_key[0] and voice and not injected:
            ptt_key[0] = None
            voice.stop()

    keyboard.Listener(on_press=on_press, on_release=on_release, daemon=True).start()

    # ---- the console ----
    def console():
        print(__doc__)
        while True:
            try:
                line = input("> ")
            except EOFError:
                break
            low = line.strip().lower()
            if low in ("quit", "exit", "avsluta"):
                break
            if low in ("always", "alltid"):
                if voice:
                    voice.set_always(not voice.always)
                continue
            if low in ("memory", "minne"):
                from .memory import load, memory_path
                items = load()
                print(f"[memory] {memory_path()}:" + "".join(f"\n  - {x}" for x in items)
                      if items else '[memory] Empty. Say "Remember that …" and it will save it.')
                continue
            if low in ("new", "ny"):
                agent.reset()
                print("[skyhand] Context cleared.")
                continue
            command(line)
        stop_event.set()
        overlay.quit()

    if not args.background:
        threading.Thread(target=console, name="console", daemon=True).start()

    # ---- tray icon ----
    tray = None
    if not args.no_tray:
        def quit_all():
            stop_event.set()
            overlay.quit()
        try:
            from .tray import Tray
            tray = Tray(voice, agent, quit_all, sys.argv[1:])
            tray.start()
        except Exception as e:
            print(f"[skyhand] No tray icon ({e}).")
            tray = None

    try:
        overlay.run()  # tkinter has to run in the main thread
    except KeyboardInterrupt:  # Ctrl+C in the console: quit quietly
        pass
    stop_event.set()
    executor.end_task()
    if tray:
        tray.stop()
    screen.stop()
    if getattr(agent, "dexter", None):
        agent.dexter.stop()


if __name__ == "__main__":
    main()
