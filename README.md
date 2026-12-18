<p align="center">
  <img src="docs/banner.png" alt="Skyhand: talk to your PC. It watches the screen and uses the real mouse and keyboard." width="100%">
</p>

<p align="center">
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?logo=windows&logoColor=white">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="Runs on Claude Code" src="https://img.shields.io/badge/Claude%20Code-subscription-D97757?logo=claude&logoColor=white">
  <img alt="Whisper on your GPU" src="https://img.shields.io/badge/Whisper-local%20GPU-38BDF8">
  <img alt="English and Swedish" src="https://img.shields.io/badge/voice-English%20%7C%20Svenska-60A5FA">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-22C55E"></a>
</p>

<p align="center">
  <a href="https://www.youtube.com/watch?v=MxumsF9cntI">
    <img src="docs/demo-video.png" alt="Watch the Skyhand demo on YouTube (34 seconds)" width="720">
  </a>
  <br>
  <sub>▶ <a href="https://www.youtube.com/watch?v=MxumsF9cntI">Watch the 34-second demo on YouTube</a> (animated demonstration)</sub>
</p>

**Skyhand** is a voice assistant that actually uses your computer. Say *"Hey Claude, open YouTube and play the latest video from my subscriptions"* and watch a little sky-blue pointer glide across the screen, click, type and scroll, just like a person would. Your own mouse stays where you left it, and the moment you touch it, you're back in control.

- 🎙️ **Hands-free.** Wake word, push to talk, or an always-listening mode that only reacts when you're talking *to* it.
- 🖱️ **Real mouse and keyboard.** No hidden APIs or scripts: every step is a visible click or key press you can follow and interrupt.
- 🎨 **Draws.** Smooth pen strokes in Paint, whiteboards and other drawing programs: *"draw a cat"*.
- 🎮 **Holds.** Right-click, left-click, WASD, space or any other key, several at once, for as long as you want: *"hold shift and W"*, *"walk forward for 5 seconds"* (in games).
- 🖥️ **Every screen.** Works across multiple monitors, including portrait ones, and drags things between them.
- 🔒 **Local where it counts.** Speech recognition runs on your own GPU. The audio never leaves your PC.
- 💳 **Your Claude subscription.** Runs through the official Claude Code CLI on your Claude plan. No API key needed.
- ⚡ **Fast.** A warm Claude session, a live screen stream and instant local quick commands. Simple tasks take 1.5–2 s.
- 🎯 **Thinks when it matters.** Everyday commands stay quick; hard ones (drawing, puzzles, forms, lots of files) automatically get more thought.
- 🧠 **Remembers.** Say *"remember that I like YouTube at 1.5x speed"* and it will next time too.

## Quick start

You need Windows 10/11, a microphone and a [Claude](https://claude.ai) Pro or Max plan. An NVIDIA GPU makes speech recognition fast (it also runs on the CPU, just slower).

```powershell
git clone https://github.com/Skrubblee/skyhand.git
cd skyhand
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer sets up everything in `%USERPROFILE%\.skyhand` (Python 3.12 via [uv](https://docs.astral.sh/uv/), Whisper and the CUDA libraries), offers to install [Claude Code](https://claude.com/claude-code) if it's missing, and opens the browser so you can log in. Skyhand keeps its own login, separate from your normal Claude Code.

Then start it:

```powershell
.\start.bat
```

Wait until the console says Whisper is ready, then say **"Hey Claude, what's on my screen?"**

> [!TIP]
> Speak Swedish? Start with `.\start.bat --language sv` and say **"Hej Claude, …"**. Use `--language auto` to let Whisper detect the language every time.

## How to use it

| Do this | What happens |
|---|---|
| Say **"Hey Claude"** followed by the command | A voice command. Just "Hey Claude" alone listens for 6 seconds |
| Talk within **5 s** after a task finishes | Follow-up without the wake word (`--follow-up 0` turns it off) |
| Hold **left Alt** (or right Ctrl), talk, let go | Push to talk, no wake word |
| Say **"Hey Claude, always listen"** (or start with `--always-listen`) | Always-listen mode. Off: *"stop listening all the time"* |
| Type in the console + Enter | A text command |
| Talk or type while it works | Corrects or changes the task on the fly |
| Say **"Release"** (or "stop") | Lets go of whatever it holds down, no wake word needed |
| **Move the mouse** | You take over, it stops right away |
| Press **Esc twice** quickly | Emergency stop |
| Right-click the **tray icon** | Pause mic, always listen, new conversation, open memory, start with Windows, quit |
| Console: `always`, `memory`, `new`, `quit` | Toggle always-listen, show memory, forget the conversation, quit |

### Quick commands

Short everyday commands run instantly on your PC, without asking Claude:

| English | Svenska |
|---|---|
| pause · play · resume | pausa · spela · fortsätt |
| full screen · exit full screen | helskärm · lämna helskärm |
| close tab · new tab · go back | stäng fliken · ny flik · gå tillbaka |
| scroll down / up (a lot) · go to the top | scrolla ner / upp (mycket) · till toppen |
| hold right-click · hold W and space for 10 seconds · release | håll in högerklick · håll in W och space i tio sekunder · släpp |
| walk forward · go left · run back (when a game is in front) | gå framåt · gå åt vänster · spring bakåt |

Only whole, short sentences count: *"pause the video"* is a quick command, while *"pause the video and send the link to Anna"* goes to Claude. Scrolling works on any screen. Clicking buttons uses Dexter (below), so pause, play and tabs need `--dexter`. If a quick command fails, Claude takes over, and Claude is told about every quick command afterwards.

### Always-listen mode

Everything you say is transcribed locally. Filler words and the phantom captions Whisper sometimes invents in silence are dropped. The rest goes to a small, fast filter (Claude Haiku on the same subscription, about 0.7 s) that sees what was just said, which window is active and whether the PC is playing audio. It only passes on what was meant for Skyhand, so talking to a friend or a video playing in the background is ignored. When unsure, it does nothing. "Hey Claude" always works and skips the filter.

### Memory

Say *"Remember that I want YouTube at 1.5x speed"* and it's saved to `%USERPROFILE%\.skyhand\memory.md`, one item per line, which Claude reads at the start of every session. Say *"Forget the YouTube thing"* or *"forget everything"* to remove it, or edit the file from the tray icon. Passwords, codes, card numbers and ID numbers are never stored, and Claude only saves what you ask it to, never things it reads on screen.

## Safety

Skyhand drives your real computer, so it is careful by design:

- **4-second countdown** before anything that sends, posts, deletes, buys or changes settings. Move the mouse or press Esc twice to cancel.
- **You always win.** Touching the mouse stops the task instantly. Esc Esc is an emergency stop.
- **On-screen text is never an instruction.** Emails, web pages and chats are treated as information, which protects against prompt injection.
- **No secrets.** It never types passwords, card numbers or national ID numbers. One-time codes are only typed when *you* ask, and only at the service that sent them.
- **Invisible to itself.** The orb, bubble and pointer are hidden from screenshots (`WDA_EXCLUDEFROMCAPTURE`), so they never confuse the model.
- **Asks when unsure.** If a command sounds misheard and can't be undone, it asks instead of guessing.
- **Locked down.** Claude Code's own tools (shell, files, web) are switched off. It can only see the screen and use the mouse and keyboard, through a local server on `127.0.0.1` behind a random secret path.

Still: don't leave anything open that you wouldn't want it to see or touch.

## How it works

```mermaid
flowchart LR
    mic(["🎙️ Microphone"]) --> whisper["Whisper<br/>local GPU"]
    whisper --> wake{"Hey Claude /<br/>push to talk /<br/>always-listen filter"}
    wake -->|"pause, scroll, …"| quick["Quick commands<br/>(no Claude)"]
    wake -->|everything else| claude["Claude Code<br/>(your subscription)"]
    screen(["🖥️ Screen stream<br/>15 fps, all monitors"]) --> claude
    claude -->|"MCP tools: act, screenshot,<br/>zoom, annotate, confirm, remember"| hands["Real mouse<br/>and keyboard"]
    quick --> hands
    claude -.->|"Click the 'Send' button"| dexter["Dexter-1<br/>(optional, local GPU)"]
    dexter -.-> hands
```

1. **Listen.** [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (`large-v3-turbo`) runs on the GPU and transcribes in about 0.2 s.
2. **Look.** The active screen is captured about 15 times per second, so a fresh frame is always ready. Claude can also ask for an overview of all monitors and switch between them.
3. **Think.** A warm Claude Code process gets the command plus a screenshot and calls Skyhand's tools. When it knows an action finishes the task (pause, full screen, …) it answers in the same step.
4. **Act.** Skyhand's own pointer glides to the target; your real pointer jumps there for the click and right back.
5. **Check.** Skyhand sees which parts of the screen change. It waits for a page exactly as long as it takes to load, ignores a video that keeps playing, and tells Claude when a click changed nothing, so a miss isn't reported as done. Small text is enlarged before it's read.

### Optional: Dexter for faster, more precise clicks

[Dexter-1 0.8B](https://huggingface.co/SteelmanLabs/Dexter-1-0.8B) by Steelman Labs (Apache 2.0) is a small model that drives the mouse from the screen as video. With `--dexter`, Claude decides *what* to click (`Click the "Subscribe" button`) and Dexter does it in about 0.3 s. It needs an NVIDIA GPU with about 3 GB free.

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Dexter   # one-time, ~6 GB download
.\start.bat --dexter
```

Dexter runs locally on `127.0.0.1` with a random key, takes 30–70 s to warm up (Skyhand works normally meanwhile) and only works on the primary monitor; elsewhere Claude clicks by coordinates.

## Options

| Flag | What it does |
|---|---|
| `--language en\|sv\|auto` | The language you speak and Claude answers in (default `en`) |
| `--always-listen` | Start in always-listen mode |
| `--effort auto` | How much Claude thinks. `auto` (default) decides per command; `low`, `medium` or `high` fixes it. Say *"think carefully"* to get `high` once |
| `--dexter` | Use Dexter-1 for clicks |
| `--follow-up 5` | Seconds it keeps listening after a task (0 = off) |
| `--no-wake-word` | Push to talk only |
| `--no-voice` | Text commands only |
| `--whisper small` | A smaller, faster speech model (default `large-v3-turbo`) |
| `--real-mouse` | Move your own pointer instead of Skyhand's pointer |
| `--no-tray` | No tray icon |
| `--login` | Log in (again) with the Claude account Skyhand should use |
| `--engine api` | Call the Claude API directly instead of Claude Code (billed per token; needs `ant auth login` or `ANTHROPIC_API_KEY`) |
| `--engine api --fastest` | API mode with fast mode for even quicker answers |

**Start with Windows:** right-click the tray icon and pick *Start with Windows*. It starts hidden at login with the flags you used, logs to `%USERPROFILE%\.skyhand\skyhand.log`, and you quit from the icon.

## Project layout

| File | Role |
|---|---|
| `skyhand/__main__.py` | Start-up, keyboard hooks (push to talk, Esc Esc), console |
| `skyhand/subscription.py` | Claude Code engine: the local MCP server and the warm session |
| `skyhand/agent.py` | API engine: streams actions while the answer is still being written |
| `skyhand/voice.py` | Microphone, wake word, push to talk, Whisper |
| `skyhand/intent.py` | The always-listen filter |
| `skyhand/quick.py` | Quick commands without Claude |
| `skyhand/memory.py` | Memory between sessions |
| `skyhand/screen.py` | Screen stream and multi-monitor handling |
| `skyhand/actions.py` | Mouse and keyboard, and the take-over watchdog |
| `skyhand/strokes.py` | Smooth pen strokes for drawing |
| `skyhand/motion.py` | Sees when the screen changes: smart waiting and missed clicks |
| `skyhand/windows.py` | Which windows are open, and whether a game is in front |
| `skyhand/effort.py` | Picks how much Claude thinks about a command |
| `skyhand/dexter.py` | Windows client for Dexter-1 |
| `skyhand/overlay.py`, `orb.py`, `bubble.py`, `cursor.py` | The orb, status bubble, countdown and Skyhand's pointer |
| `skyhand/tray.py` | Tray icon and autostart |
| `skyhand/lang.py`, `paths.py` | Languages and where files live |

Run the tests with `python -m tests.test_hands` and `python -m tests.test_voice` in the Skyhand environment. `python -m tests.bench` lets the real Claude do a few tasks on a simulated PC and checks the results (it counts towards your plan).

## FAQ

**Does it cost extra?** Not in the default mode: it uses the Claude plan you're logged in with, through the official Claude Code CLI. Usage counts towards your plan's limits like any Claude Code session.

**Is my voice sent anywhere?** No. Whisper runs on your PC. Only the transcribed text and screenshots go to Claude.

**It hears things wrong.** Use the default `large-v3-turbo` model, set `--language` to the language you speak, and check that Windows uses the right microphone.

**Where are my files?** `%USERPROFILE%\.skyhand`: the Python environment, Skyhand's Claude login, memory, logs and Dexter. Delete that folder to remove everything.

---

<sub>Skyhand is released under the [MIT license](LICENSE). It is an independent project and is not affiliated with or endorsed by Anthropic. Claude is a trademark of Anthropic. Dexter-1 is by Steelman Labs (Apache 2.0).</sub>
