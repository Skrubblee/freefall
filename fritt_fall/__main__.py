"""Fritt fall – starta med:  python -m fritt_fall

Styrning:
  Säg "Hej Claude, <kommando>"     → röstkommando (mikrofonen lyssnar lokalt)
  Håll in vänster Alt (el. höger Ctrl) → röstkommando (släpp när du pratat klart)
  "Hej Claude, lyssna alltid"      → inget väckningsord behövs; den svarar bara när
                                     du pratar med den (av: "sluta lyssna hela tiden")
  Skriv i konsolen + Enter         → textkommando
  Prata/skriv medan den jobbar     → rättar eller ändrar uppgiften direkt
  Rör musen                        → du tar över, agenten stannar
  Esc två gånger snabbt            → nödstopp
  "alltid" i konsolen              → slå på/av alltid-lyssna-läget
  "Pausa", "scrolla ner", "helskärm" → snabbkommandon: görs direkt, utan att fråga Claude
  "Kom ihåg att …" / "Glöm …"      → minne som sparas mellan gångerna (~/.fritt-fall/minne.md)
  Ikonen vid klockan               → pausa mikrofonen, alltid lyssna, minnet, starta med Windows
  "ny" i konsolen                  → glöm tidigare sammanhang
  "minne" i konsolen               → visa vad den kommer ihåg
  "avsluta" i konsolen             → stäng programmet
"""

from __future__ import annotations

import argparse
import math
import queue
import re
import sys
import threading
import time

from pynput import keyboard

from .screen import ScreenStream, make_dpi_aware

def is_user_key(injected: bool) -> bool:
    """Fritt falls egna knapptryck märks som "injected"; allt annat är du,
    även medan agenten skriver eller väntar (så Esc Esc alltid fungerar)."""
    return not injected


STOP_WORDS = {"stopp", "stop", "sluta", "avbryt", "stanna", "stoppa"}


def main():
    ap = argparse.ArgumentParser(prog="fritt_fall", description="Röststyrd computer use för Windows")
    ap.add_argument("--motor", default="prenumeration", choices=["prenumeration", "api"],
                    help="prenumeration = via Claude Code på din Claude-prenumeration; "
                         "api = direkt mot Claude API (snabbare, betalas per token)")
    ap.add_argument("--claude", default=None, help="sökväg till claude.exe (hittas annars automatiskt)")
    ap.add_argument("--logga-in", action="store_true",
                    help="logga in Fritt fall med det Claude-konto du vill använda (egen inloggning)")
    ap.add_argument("--snabbast", action="store_true",
                    help="snabbläge (speed=fast, kostar ungefär dubbelt så mycket per token)")
    ap.add_argument("--modell", default=None,
                    help="standard: 'opus' i prenumerationsläget, 'claude-opus-5-5' i API-läget")
    ap.add_argument("--effort", default="low", choices=["low", "medium", "high"])
    ap.add_argument("--whisper", default="large-v3-turbo",
                    help="large-v3-turbo (bäst på svenska), small (snabbare), base, medium, large-v3")
    ap.add_argument("--sprak", default="sv", help="talspråk för Whisper, 'auto' för att gissa")
    ap.add_argument("--fps", type=int, default=15)
    ap.add_argument("--utan-fallback", action="store_true",
                    help="stäng av serverns reservmodell vid avböjda förfrågningar")
    ap.add_argument("--utan-rost", action="store_true")
    ap.add_argument("--lyssna-efter", type=float, default=5.0,
                    help="sekunder den lyssnar utan väckningsord efter en uppgift (0 = av)")
    ap.add_argument("--dexter", action="store_true",
                    help="låt Dexter-1 (lokal modell på grafikkortet) sköta musen")
    ap.add_argument("--utan-vakeord", action="store_true",
                    help='lyssna inte efter "Hej Claude" (bara vänster Alt eller höger Ctrl)')
    ap.add_argument("--alltid-lyssna", action="store_true",
                    help="lyssna hela tiden utan \"Hej Claude\"; reagerar bara när du pratar med den")
    ap.add_argument("--min-mus", action="store_true",
                    help="flytta din vanliga muspekare som förut i stället för Fritt falls egen pekare")
    ap.add_argument("--bakgrund", action="store_true",
                    help="utan konsol (används av autostarten); utskrifter går till ~/.fritt-fall/fritt-fall.log")
    ap.add_argument("--utan-ikon", action="store_true", help="ingen ikon i aktivitetsfältet")
    args = ap.parse_args()
    if args.bakgrund or sys.stdout is None or sys.stdin is None:
        from .tray import log_to_file
        log_to_file()
        args.bakgrund = True

    if args.logga_in:
        from .subscription import DEFAULT_CONFIG_DIR, find_claude, login
        login(args.claude or find_claude(), DEFAULT_CONFIG_DIR)
        return

    make_dpi_aware()  # måste ske innan något fönster eller skärmfångst skapas

    from .actions import Executor, cursor_pos
    from .overlay import Overlay

    stop_event = threading.Event()
    dexter = None
    screen = ScreenStream(fps=30 if args.dexter else args.fps).start()
    bx0, by0, bx1, by1 = screen.bounds  # overlayn täcker alla skärmar, orben sitter på huvudskärmen
    overlay = Overlay(bx0, by0, bx1 - bx0, by1 - by0, primary=screen.primary)
    executor = Executor(screen, stop_event, on_click=overlay.ripple, cursor=overlay,
                        own_cursor=not args.min_mus)
    if args.motor == "api":
        from .agent import Agent
        args.modell = args.modell or "claude-opus-5-5"
        agent = Agent(screen, executor, overlay, stop_event, model=args.modell,
                      fast=args.snabbast, effort=args.effort, fallbacks=not args.utan_fallback)
    else:
        from .subscription import SubscriptionAgent
        args.modell = args.modell or "opus"
        if args.dexter:
            from .dexter import DexterHands
            dexter = DexterHands(screen, executor, stop_event)
            dexter.start_in_background()
        agent = SubscriptionAgent(screen, executor, overlay, stop_event, model=args.modell,
                                  claude_path=args.claude, dexter=dexter, effort=args.effort)
    commands: queue.Queue[str] = queue.Queue()
    from .quick import QuickRunner
    quick = QuickRunner(screen, executor, overlay, stop_event, dexter=dexter)

    print(f"{len(screen.monitors)} skärm(ar): {screen.layout_text()}. Börjar på {screen.active.label(len(screen.monitors))}.")
    if args.motor == "api":
        print(f"API-läge: {args.modell}, effort {args.effort}, "
              f"{'SNABBAST' if args.snabbast else 'normal'} hastighet")
    else:
        acc = agent.account
        if acc:
            print(f"Prenumerationsläge via Claude Code, modell {args.modell}, konto: "
                  f"{acc.get('email')} ({acc.get('orgName')}, {acc.get('subscriptionType')})")
        else:
            print("Fritt fall är inte inloggat än. Avsluta och kör:  python -m fritt_fall --logga-in")

    def stop(reason: str):
        if (agent.running or quick.running) and not stop_event.is_set():
            print(f"[fritt fall] {reason}")
            stop_event.set()

    def command(text: str):
        text = text.strip()
        if not text:
            return
        if text.lower().strip(".!?,;\"' ") in STOP_WORDS:
            stop("Stopp-kommando.")
            return
        low = text.lower()
        if voice and re.search(r"\b(sluta lyssna|lyssna inte) (alltid|hela tiden)|bara (med|när jag säger) hej claude", low):
            voice.set_always(False)
            return
        if voice and re.search(r"^\W*(lyssna (alltid|hela tiden)|alltid lyssna)\W*$", low):
            voice.set_always(True)
            return
        if voice and voice.gate is not None:
            voice.gate.note_task(text)
        if agent.running:
            agent.pending.put(text)  # rättelse mitt i uppgiften
            overlay.status(f"Uppfattat: {text}", "thinking")
        else:
            commands.put(text)

    # ---- arbetstråd ----
    def worker():
        while True:
            text = commands.get()
            if text is None:
                return
            print(f"[du] {text}")
            if quick.run(text):  # enkla kommandon görs direkt, utan Claude
                getattr(agent, "notes", []).extend(quick.take_notes())
            else:
                agent.run_task(text)
            while not agent.pending.empty():  # sådant som sades precis när den blev klar
                said = agent.pending.get_nowait()
                if not stop_event.is_set():  # efter ett stopp ska gamla rättelser inte köras
                    commands.put(said)
            if voice and commands.empty() and not stop_event.is_set():
                voice.follow_up(args.lyssna_efter)  # fortsätt prata utan "Hej Claude"

    threading.Thread(target=worker, name="agent", daemon=True).start()

    # ---- ta över med musen ----
    def watchdog():
        while True:
            time.sleep(0.04)
            if not agent.running or executor.moving_mouse or executor.expected is None:
                continue
            x, y = cursor_pos()
            ex, ey = executor.expected
            if math.hypot(x - ex, y - ey) > 12:
                stop("Du rörde musen – du har kontrollen.")
                executor.expected = None

    threading.Thread(target=watchdog, name="watchdog", daemon=True).start()

    # ---- röst ----
    def make_gate():
        from .intent import IntentGate
        from .subscription import DEFAULT_CONFIG_DIR, claude_env, find_claude
        import tempfile
        from pathlib import Path
        return IntentGate(args.claude or find_claude(), claude_env(DEFAULT_CONFIG_DIR),
                          Path(tempfile.gettempdir()))

    voice = None
    if not args.utan_rost:
        try:
            from .voice import Voice
            voice = Voice(on_text=command, on_status=overlay.status, model_size=args.whisper,
                          language=None if args.sprak == "auto" else args.sprak,
                          wake_word=not args.utan_vakeord, on_level=overlay.level,
                          gate_factory=make_gate, always=args.alltid_lyssna)
        except Exception as e:  # t.ex. ljudbiblioteket saknas
            print(f"[röst] Röststyrning är avstängd ({e}). Du kan fortfarande skriva kommandon.")
            voice = None

    # ---- tangentbord: tryck-för-att-prata och dubbel-Esc ----
    last_esc = [0.0]

    real_key = is_user_key
    ptt_keys = {keyboard.Key.ctrl_r, keyboard.Key.alt_l}
    ptt_key = [None]  # knappen som hålls in just nu för att prata
    kb = keyboard.Controller()

    def on_press(key, injected=False):
        if not real_key(injected):
            return
        if key in ptt_keys and voice:
            if ptt_key[0] is None:  # inte vid tangentrepetition medan knappen hålls
                ptt_key[0] = key
                if key == keyboard.Key.alt_l:
                    # Ett ensamt Alt-tryck öppnar menyraden i Windows; en oanvänd tangent
                    # (VK 0xE8) gör det till en kombination så att ingen meny öppnas.
                    kb.tap(keyboard.KeyCode.from_vk(0xE8))
                voice.start()
            return
        if ptt_key[0] is not None and voice:  # Alt+Tab, Ctrl+C …: ett kortkommando, inte prat
            ptt_key[0] = None
            voice.cancel()
        if key == keyboard.Key.esc:
            now = time.time()
            if now - last_esc[0] < 0.5:
                stop("Nödstopp (Esc Esc).")
            last_esc[0] = now

    def on_release(key, injected=False):
        if key == ptt_key[0] and voice and not injected:
            ptt_key[0] = None
            voice.stop()

    keyboard.Listener(on_press=on_press, on_release=on_release, daemon=True).start()

    # ---- konsolen ----
    def console():
        print(__doc__)
        while True:
            try:
                line = input("> ")
            except EOFError:
                break
            low = line.strip().lower()
            if low in ("avsluta", "quit", "exit"):
                break
            if low == "alltid":
                if voice:
                    voice.set_always(not voice.always)
                continue
            if low == "minne":
                from .memory import MEMORY_FILE, load
                items = load()
                print(f"[minne] {MEMORY_FILE}:" + "".join(f"\n  - {x}" for x in items)
                      if items else "[minne] Tomt. Säg \"Kom ihåg att …\" så sparar den det.")
                continue
            if low == "ny":
                agent.reset()
                print("[fritt fall] Sammanhanget är rensat.")
                continue
            command(line)
        stop_event.set()
        overlay.quit()

    if not args.bakgrund:
        threading.Thread(target=console, name="console", daemon=True).start()

    # ---- ikon i aktivitetsfältet ----
    tray = None
    if not args.utan_ikon:
        def quit_all():
            stop_event.set()
            overlay.quit()
        try:
            from .tray import Tray
            tray = Tray(voice, agent, quit_all, sys.argv[1:])
            tray.start()
        except Exception as e:
            print(f"[fritt fall] Ingen ikon i aktivitetsfältet ({e}).")
            tray = None

    try:
        overlay.run()  # tkinter måste köras i huvudtråden
    except KeyboardInterrupt:  # Ctrl+C i konsolen: avsluta tyst
        pass
    if tray:
        tray.stop()
    screen.stop()
    if getattr(agent, "dexter", None):
        agent.dexter.stop()


if __name__ == "__main__":
    main()
