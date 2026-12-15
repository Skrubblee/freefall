# Fritt fall – Implementation Plan (Speed, Accuracy & Reliability Fixes)

Implement a set of targeted speed, accuracy, and reliability improvements across `fritt_fall/`. Work methodically, keep diffs minimal and idiomatic to the existing codebase, and keep all new comments and user-facing strings in Swedish.

## Hard constraints (do NOT violate)
1. **Official Claude Code CLI only** for the default subscription engine (`subscription.py`). Do not extract/reuse OAuth tokens or bypass the subscription.
2. **Mouse and keyboard first:** keep all navigation using visible mouse and keyboard actions (no hidden shortcuts, Run dialogs, or UIA actions that skip the mouse).
3. **Preserve all safety features:** the 4 s confirmation countdown before sensitive actions, mouse takeover, double-Esc emergency stop, `WDA_EXCLUDEFROMCAPTURE` on overlay & orb, prompt-injection rule (on-screen text is never instructions), and never typing passwords/payment data.
4. **Local only:** Whisper and Dexter stay local.
5. **Do not rename newer identifiers:** leave `claude-opus-5-5`, `computer_toolset_20260801`, `speed="fast"`, `server-side-fallback-2026-07-01`, and existing Dexter protocol types untouched.

---

## Step 0: Verify local CLI capabilities first
Before editing `subscription.py`, run `claude --help` (and check the installed `claude` version) to verify support for:
- `--effort`
- `--system-prompt`
- `--disable-slash-commands`
- `--input-format stream-json` (including sending Anthropic `image` content blocks in NDJSON user messages to a persistent subprocess)

Use only flags verified as supported on the installed CLI. If `--input-format stream-json` with image blocks is not supported on this version, keep the warm-process / per-task path working cleanly and report what was supported.

---

## Phase 1: Critical safety, watchdog, and Dexter bug fixes

1. **Fix broken `Esc Esc` emergency stop, PTT, and mouse watchdog during `executor.busy`** (`fritt_fall/__main__.py`, `fritt_fall/actions.py`, `fritt_fall/dexter.py`):
   - In `__main__.py`, change `real_key(injected)` to `return not injected` (remove `and not executor.busy`, which currently disables `Esc Esc` and `Right Ctrl` during `wait`, `type`, `hold_key`, `drag`, and Dexter `pointer()`).
   - In `actions.py`, add `self.moving_mouse = False` on `Executor`, set it `True` only during cursor-moving actions (`*click`, `mouse_move`, `left_click_drag`, `scroll`) and during `DexterHands.pointer()`, and update `watchdog()` in `__main__.py` to check `executor.moving_mouse` instead of `executor.busy` so mouse takeover works during `wait`, `type`, and `hold_key`.
   - Inside `left_click_drag`'s interpolation loop in `actions.py`, check `math.dist(cursor_pos(), self.expected) > 12` before each step; if exceeded, set `stop_event` and raise `Stopped()`.
   - Don't update `self.last_action_time` after `wait` actions (avoids adding an extra 150 ms `settle` after an explicit wait).
   - In `__main__.py`:
     - Update `STOP_WORDS` check to strip `".!?,;\"' "` (currently misses trailing `,` and `?`).
     - In `worker()`, when draining `agent.pending` after `agent.run_task(text)`, **discard** queued items if `stop_event.is_set()` instead of promoting them into `commands`.

2. **Fix stuck keys/buttons & edge cases in `actions.py`**:
   - Track pressed keys/mouse buttons (including `left_mouse_down`) on `Executor` and add a `release_all()` method called from `finally:` in both `SubscriptionAgent.run_task()` and `Agent.run_task()`.
   - Wrap `key` press/release and `_with_modifiers` in `try/finally` tracking only keys actually pressed so an exception mid-combo never leaves a modifier stuck.
   - Fix `parse_combo("+")` (currently raises `ValueError("Tom tangentkombination")`).
   - Validate missing coordinates in `mouse_move` and `left_click_drag` with clear `ValueError` messages instead of `TypeError`.

3. **Fix Dexter false takeover, stuck buttons, monitor mapping, and process cleanup** (`fritt_fall/dexter.py`):
   - Store `self.desktop = desktop` on `DexterHands`.
   - Add `WindowsDesktop.begin_action()` that sets `self.last_physical = cursor_pos()` and `self.takeover = None`, and call it at the start of `DexterHands.pointer()` (fixes guaranteed false takeover after any user mouse movement or `Executor` click).
   - At the top of `WindowsDesktop.apply()`, check `if self.stop_event.is_set(): self.release_all(); return`.
   - In `DexterHands.pointer()`'s `finally:`, always call `self.desktop.release_all()` so timeouts or `Esc Esc` never leave a mouse button pressed.
   - Fix `WindowsDesktop.position()` to compute coordinates relative to `self.screen.primary` rather than `self.screen.active`.
   - In `DexterServer`, register `atexit.register(self.stop)`, close `self.log` in `stop()`, and wait briefly after `terminate()` before falling back to `kill()`.

---

## Phase 2: Subscription engine speed (highest priority)

4. **Pass `--effort`, replace `--append-system-prompt` with `--system-prompt`, and disable slash commands** (`fritt_fall/__main__.py`, `fritt_fall/subscription.py`):
   - Pass `effort=args.effort` into `SubscriptionAgent(...)` and include `"--effort", self.effort` in the `claude` command.
   - Replace `"--append-system-prompt"` with `"--system-prompt"` and add `"--disable-slash-commands"` (once verified in Step 0).

5. **Persistent warm `claude` subprocess + initial screenshot with every task** (`fritt_fall/subscription.py`, `fritt_fall/__main__.py`):
   - Wait for the FastMCP HTTP port (`127.0.0.1:self.port`) to accept TCP connections before spawning `claude`.
   - Keep a warm persistent `claude -p --input-format stream-json --output-format stream-json --verbose` process (started in the background in `__init__` if logged in, and respawned in the background after kills/errors).
   - For each task in `run_task()`, write an NDJSON `{"type": "user", "message": {"role": "user", "content": [text_block, image_block]}}` line containing the task, active screen description, Dexter readiness status (when `--dexter` is enabled), and a fresh JPEG frame (`self.screen.model_frame_block(after=0.0)`), then read stdout until the `"result"` event (without killing the process between normal tasks).
   - Update `SYSTEM` in `subscription.py` to state that each command already arrives with a fresh screenshot of the active screen so Claude should go straight to `act` without calling `screenshot` first, and explicitly state never to place a sensitive click in the same turn as `confirm_sensitive_action`.
   - Track `self.images` with a `max_images = 40` limit (like `Agent`) and reset the warm session between tasks once exceeded.
   - Ensure `errlog` and `self.proc` are always cleanly closed on stop/error/exit, and clean up `self.mcp_config` (`mcp-{pid}.json`) on shutdown / `atexit`.

6. **Tighten MCP tool schema and `dexter.PROMPT`** (`fritt_fall/subscription.py`, `fritt_fall/dexter.py`):
   - Split `Action` into `BaseAction` (without `pointer`, `instruction`, `until_done`) and `PointerAction` (with them), and register `act` using `BaseAction` when `self.dexter is None` so `pointer` isn't exposed when Dexter is off.
   - Update `dexter.PROMPT` to:
     - Explicitly require `until_done=true` for Dexter drags and scrolls.
     - Clarify when to use `pointer` (named buttons, icons, tabs, links, small targets on primary screen) vs. coordinates (`x, y` for unlabeled positional targets like video scrubbers, non-primary screens, or while Dexter is starting).

---

## Phase 3: Click accuracy & `ScreenStream` hot paths / recovery

7. **Improve click accuracy & prevent accidental corner/notification-panel clicks** (`fritt_fall/screen.py`, `fritt_fall/actions.py`, `fritt_fall/subscription.py`):
   - In `ScreenStream.to_screen()`, reject clearly out-of-bounds coordinates (`x < -4 or x > self.model_w + 3 or y < -4 or y > self.model_h + 3`) with a descriptive `ValueError` showing the valid range instead of silently clamping into `(model_w - 1, model_h - 1)` (Windows 11 notification panel corner). Use pixel-center mapping `int((x + 0.5) * self.sx)` / `int((y + 0.5) * self.sy)` after small-margin clamping.
   - In `Executor._move()`, re-issue `self.mouse.position = (sx, sy)` once if `cursor_pos() != (sx, sy)` (handles Windows 11 cross-DPI `SetCursorPos` offset), then set `self.expected = cursor_pos()`.
   - Add a 15 ms `_sleep(0.015)` between `_move(*p)` and click (lets hover controls / window hit-testing settle) and a 40 ms pause in `subscription.py`'s `act()` after a click when more actions follow in the same batch (prevents dropped leading characters in `[click, type]` batches).
   - In `subscription.py`'s `zoom()`, include text describing the exact cropped model-coordinate range `x=..`, `y=..` alongside the zoomed image and reminding Claude to click in full-image coordinates.

8. **Fix `ScreenStream` copies, thread safety, crash recovery, and screen-switch double wait** (`fritt_fall/screen.py`, `fritt_fall/subscription.py`, `fritt_fall/agent.py`):
   - Remove `.tobytes()` copies in `wait_for_frame()` and `latest_small_bgra()` (pass `arr` directly to `Image.frombuffer`, and return `arr` directly in `latest_small_bgra()` when `(w, h) == (mw, mh)`).
   - Guard `sct.grab()` in `_run()` with `try/except Exception:` + `self._stop.wait(0.25)` so `Win+L`, UAC prompts, sleep/wake, or monitor glitches don't kill the capture thread.
   - Protect `_pil_cache`, `_small_cache`, and `(self.model_w, self.model_h)` reads/writes under `self._lock`, and capture `switched_at = time.time()` in a local variable in `set_screen()` before releasing the lock.
   - Remove the redundant `self.executor.last_action_time = time.time()` in `SubscriptionAgent._switch()` and `Agent._switch_screen()` (since `set_screen()` already waited for a fresh frame).
   - In `agent.py:_turn()`, add `"switch_screen"` to `if last_name not in ("screenshot", "zoom", "switch_screen")` to avoid attaching duplicate screenshots after monitor switches.
   - Add a `jpeg_bytes(img)` helper on `ScreenStream` to eliminate unnecessary base64 encode→decode round-trips in `subscription.py`'s `screenshot(overview=True)` and `zoom()`.

---

## Phase 4: Voice latency, Swedish accuracy, and stuck-pipeline fixes

9. **Fix `Segmenter` and `Voice.follow_up()` bugs + improve Swedish/Swenglish recognition** (`fritt_fall/voice.py`, `fritt_fall/__main__.py`):
   - In `Segmenter.feed()`, only append to `self.history` and recompute `self.noise` when `not self.buf` so continuous speech doesn't poison the noise floor.
   - Add `Segmenter.reset()` and call it (plus `self._armed_until = 0`) in `Voice.start()` when PTT starts.
   - In `Voice.follow_up()`'s `expire()`, do **not** zero `self._armed_until` (keep `started < self._armed_until` working for commands that started before the deadline), and only clear the overlay status if `self._armed_until == until and not self._ptt and not self._segmenter.buf`.
   - Reduce `Segmenter` default `silence_s` from `0.7` to `0.45`.
   - Add a Swedish/Swenglish `DOMAIN_PROMPT` covering common computer/media words (`spola tillbaka`, `spola fram`, `fullscreen`, `helskärm`, `YouTube`, `scrolla`, `pausa`, `stäng fliken`, `stopp`, `avbryt`, etc.) and pass it in `_transcribe()` for both wake (prefixed with `"Hej Claude, "`) and PTT.
   - Pass `vad_parameters={"min_speech_duration_ms": 120, "min_silence_duration_ms": 300}` to `self.model.transcribe()` so short words like `"stopp"` aren't clipped.
   - Try `("cuda", "int8_float16")` before `("cuda", "float16")` in `Voice._load()` and update `--whisper` default in `__main__.py` to `"large-v3-turbo"` (keep `--whisper small` working via flag; verify `large-v3-turbo` loads cleanly on this machine's RTX 5060 with `int8_float16`).

---

## Phase 5: Overlay & Orb polish

10. **Reduce `orb.py` CPU/GDI churn and fix `overlay.py` edge cases** (`fritt_fall/orb.py`, `fritt_fall/overlay.py`):
    - In `Orb.__init__()`, precompute the 300×300 normalized radial distance field once (replacing `_gradients` cache thrashing) and allocate one persistent GDI `HDC`/`HBITMAP` DIB section reused by `_push()` (releasing handles in a `close()` method called from `Overlay._on_quit()`).
    - Slow idle orb redraws to `250 ms` (and `40 ms` while active).
    - In `Overlay`:
      - Track `self._closed = True` in `_on_quit()` so `_pump()` doesn't call `self.root.after()` on a destroyed root.
      - Cancel `self._status_job` when `state == "listening"` even if `text is None`.
      - Guard `self.c.bbox(t)` against `None` (e.g., empty `annotate` label) and wrap `_pump()` event dispatch in `try/except` so one bad event never kills the overlay loop.

---

## Phase 6: Verification
After implementing the changes, run verification checks using the project's venv (`%USERPROFILE%\.fritt-fall\venv\Scripts\python.exe`):
1. Syntax/import check across all modules in `fritt_fall/`.
2. Write and run focused unit tests (without sending real global mouse/keyboard events or burning paid tokens—mock `pynput`/`mss`/subprocess where needed) verifying:
   - `Segmenter` does not raise `noise` during active speech and finishes after ~0.45 s silence.
   - `Voice.follow_up()` accepts a command whose `started` is at 4.0 s even if transcription finishes at 7.5 s (after `expire()` ran at 6.0 s).
   - `ScreenStream.to_screen()` rejects `(1900, 1050)` with `ValueError` instead of clamping to `(1919, 1079)`.
   - `parse_combo("+")` works and `Executor.release_all()` releases held buttons/keys.
   - `WindowsDesktop.begin_action()` resets `last_physical` so moving the mouse between tasks does not trigger a false takeover.
   - `real_key(injected=False)` returns `True` even while `executor.busy` is `True`.
3. Test live Claude Code startup/flag compatibility (`claude --help` + a quick dry run of the warm `stream-json` subprocess if logged in) and report exact measured timings and any caveats.
