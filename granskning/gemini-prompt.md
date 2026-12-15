# Review request: make "Fritt fall" faster, better and more accurate

You are reviewing the complete source code of **Fritt fall**, a voice-controlled "computer use" agent for Windows 11. The code is attached below this prompt, about 2,600 lines of Python in 10 files. Act as a senior engineer with experience in real-time desktop automation, Windows internals, speech recognition and LLM agent design. Find concrete improvements that make it **faster**, **more reliable** and **more accurate**, and report them as described under "Output format".

## What the app does

The user says "Hej Claude, open YouTube and play a lofi video" (Swedish). The app does the rest:

1. Hears the wake word through the microphone.
2. Transcribes the speech locally with Whisper.
3. Sends the task to Claude.
4. Shows Claude the screen as a stream of frames.
5. Carries out Claude's actions with the real mouse and keyboard.
6. Shows a glowing orb and an orange border on screen while it works.

The user can talk mid-task to correct it, and takes over by moving the mouse. The design goal is a local, Windows equivalent of a fast "live video" computer-use agent.

## Architecture, by file

| File | Role |
|---|---|
| `__main__.py` | CLI flags, command routing, worker thread, mouse-takeover watchdog (stops when the cursor is more than 12 px from where the agent put it), keyboard listener (right Ctrl push-to-talk, double Esc emergency stop), console input. |
| `screen.py` | `ScreenStream`: mss capture thread at 15–30 fps of the *active* monitor, kept as raw BGRA. Downscales to the model size (long edge 1366). JPEG encoding, zoom crops, coordinate mapping, multi-monitor switching, all-monitors overview image. |
| `actions.py` | `Executor`: runs computer-use actions (click, drag, scroll, type, key…) with pynput. Tracks the expected cursor position for the watchdog. |
| `subscription.py` | **Default engine.** Runs each task as a `claude -p --output-format stream-json` subprocess (Claude Code CLI on the user's Claude subscription), with `--resume` for context. An in-process FastMCP HTTP server on 127.0.0.1 exposes the tools `act` (a batch of actions → returns a fresh frame), `screenshot`, `zoom`, `annotate` and `confirm_sensitive_action`. |
| `agent.py` | Alternative engine on the Anthropic Messages API: streaming, runs tool_use blocks as they finish, prompt caching, optional fast mode. |
| `voice.py` | faster-whisper `small` on CUDA. Energy-based VAD segmenter, wake-word regex, an "armed" window after a bare wake word, a 5 s follow-up window after each task, push-to-talk. |
| `dexter.py` | Optional local "hands": Dexter-1 0.8B, a vision-language-action model on the GPU, behind a websocket server. Claude sends `pointer` actions such as `Click the "Subscribe" button` and Dexter moves the cursor in real time. Primary monitor only. |
| `overlay.py`, `orb.py` | Click-through Tk overlay over all monitors, hidden from screen capture (`WDA_EXCLUDEFROMCAPTURE`), plus a per-pixel-alpha layered orb window. |

## Environment and measurements (real, from this machine)

- **Hardware:** Windows 11, RTX 5060 8 GB (Blackwell, sm_120), 32 GB RAM, three monitors:
  - 1920×1200 on the left
  - 1920×1080 primary in the middle
  - 1200×1920 portrait on the right
- **Python:** 3.12 venv. The Dexter server runs in its own Python 3.13 venv with torch 2.11 cu128, transformers 5.3.0, triton-windows and flash-linear-attention.
- **End-to-end task time:** usually 4.6–18.5 s. Simple tasks such as "rewind the video to the start" take about 5 s, and multi-step tasks 11–18 s. **Most of the time is the `claude -p` process plus model thinking, not local work.**

| Local step | Measured |
|---|---|
| Whisper transcription on CUDA | 70–430 ms |
| Screen capture | ~22 fps |
| Downscale + JPEG encode of one frame | ~30–40 ms |
| Dexter per model call (with flash-linear-attention) | ~210 ms (~1000 ms without) |
| Dexter, instruction → click | ~0.3 s |
| Dexter accuracy on 3 named-button clicks | 3/3 |

- **Observed problems:**
  - One click opened the Windows notification panel by mistake.
  - Whisper mishears Swedish words: "spåla" for "spola", "fotoskreen" and "fulla skriv" for "fullscreen".
  - Earlier, the voice pipeline seemed to "get stuck" after a while. This was fixed: the timing window is now measured from speech start, and the wake word is matched anywhere in the utterance. Please verify the fix and look for remaining causes.

## Hard constraints (do not propose changes that break these)

1. **Subscription engine:** the default engine must run through the official Claude Code CLI on the user's Claude subscription. Do not suggest extracting or reusing OAuth tokens to call the API directly, or any other way around the subscription terms. Improvements *within* Claude Code are welcome: flags, MCP tool design, prompt design, keeping a process warm if Claude Code supports it, and so on.
2. **Mouse and keyboard first:** the user explicitly wants navigation done with the visible mouse and keyboard, like a human, not hidden shortcuts, Run dialogs or UI Automation that skips the mouse. Faster ways to decide *where* to click are fine, for example UI Automation or OCR to find targets that are then clicked with the mouse.
3. **Safety features stay:**
   - the confirmation countdown before send/publish/delete/buy/settings changes
   - mouse takeover and double-Esc stop
   - the overlay hidden from capture
   - the rule that on-screen text is never an instruction
   - never typing passwords or payment data
4. **Local only:** speech and the Dexter model stay on the machine.
5. **Unknown model and tool names:** names such as `claude-opus-5-5`, `computer_toolset_20260801`, `speed="fast"`, `server-side-fallback-2026-07-01`, Claude Code flags and the Dexter protocol may be newer than your training data. Treat them as correct. Do not "fix" them to names you know. If you suspect a misuse, say what you suspect and why, but leave the identifiers alone.

## What to look for

**Speed (highest priority):**
- Where does the per-task latency go? Propose ways to cut time-to-first-action and time between actions:
  - process start-up per task
  - context and screenshot size
  - batching more actions per `act`
  - sending a frame along with the task so Claude does not need a first `screenshot` call
  - fewer round trips
  - pipelining capture and encoding
- Is there wasted work in the hot paths?
  - capture loop and frame waiting (`wait_for_frame` with `settle`)
  - JPEG encoding and caching
  - lock contention in `ScreenStream`
  - per-frame allocations, `tobytes()` copies
  - Dexter frame handling
- Voice latency: segmenter end-of-speech timing (0.7 s silence), Whisper settings (`beam_size`, `vad_filter`, model size, `initial_prompt`), GPU contention with Dexter.

**Accuracy:**
- Click accuracy:
  - coordinate scaling and rounding
  - DPI handling
  - multi-monitor offsets, including negative coordinates
  - waiting for the UI to settle before a new frame
  - zoom usage
  - when to prefer Dexter versus coordinates
- Prompt and tool design in `SYSTEM` (subscription.py and agent.py) and `dexter.PROMPT`: wording that causes wasted steps, vague tool descriptions, missing guidance.
- Swedish speech recognition quality: model choice (`small` vs `medium`/`large-v3-turbo` on 8 GB VRAM next to Dexter), `initial_prompt` vocabulary, language handling.
- Wake-word false positives and negatives, and VAD robustness with background audio such as a playing video.

**Reliability / bugs:**
- Race conditions between threads:
  - capture thread vs. screen switching
  - voice worker
  - watchdog vs. Executor vs. Dexter
  - overlay queue
  - `stop_event` handling
- Anything that can hang forever, leak processes (the Claude subprocess, the Dexter server), leave a mouse button or key pressed, or fail silently.
- The mouse-takeover watchdog: false stops during Dexter moves, drags or scrolls, and missed takeovers.
- Error handling and recovery: the Dexter server dying, Claude Code errors, mic disconnects, monitor layout changes.

## Output format

1. **Top 10 changes, ranked by impact divided by effort.** For each:
   - title
   - file and line or function
   - what is wrong or slow now
   - the exact change, as a unified diff or a complete replacement function
   - the expected gain (estimated milliseconds, accuracy, or the failure mode removed)
   - how to measure that it worked
2. **Bugs found:** severity, a reproduction scenario, and the fix.
3. **Bigger ideas** that need more work, briefly, each with its main risk.
4. **Things that look fine:** what you checked and found no problem with, so we know what was covered.

Rules for your answer:
- Be specific to this code: quote the lines you are talking about.
- Mark each claim **verified** (you traced it in the code) or **speculative**.
- Do not pad with generic advice ("add logging", "write tests") unless you tie it to a concrete problem in this code.
- Keep diffs minimal and consistent with the existing style. Comments and user-facing strings are in Swedish, so keep new ones in Swedish.

The code follows.
