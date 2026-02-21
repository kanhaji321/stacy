<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12+-blue?logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/Gemini_2.5_Flash-Live_Audio-purple?logo=google&logoColor=white" />
  <img src="https://img.shields.io/badge/Platform-Arch_Linux_%2B_BSPWM-1793D1?logo=archlinux&logoColor=white" />
  <img src="https://img.shields.io/badge/License-MIT-green" />
</p>

<h1 align="center">✦ S T A C Y ✦</h1>
<p align="center"><em>A real-time voice assistant with personality, built for Arch Linux + BSPWM</em></p>

---

## What is Stacy?

Stacy is a voice-activated AI assistant that runs as a background daemon on Linux. She uses **Google's Gemini 2.5 Flash** native audio API for real-time, low-latency voice conversations — no STT/TTS pipeline, just direct audio in and audio out.

She has a full personality, opinions, moods, and a toolbox of system-level capabilities. Think Jarvis, but she lives on Arch Linux and has attitude.

## Features

- **Real-time voice conversation** — Gemini Live API with native audio streaming (16kHz in, 24kHz out)
- **Wake word activation** — "Stacy" via Picovoice Porcupine, always listening in the background
- **11 agent modules with 40+ tools** — shell commands, web search, music, browser, file manager, ADB, vision, window management, and more
- **Cross-session memory** — context persists across conversations within a daemon lifetime
- **Screen glow overlay** — animated GTK3/Cairo border glow that reflects Stacy's state (listening, speaking, processing)
- **Anti-1008 hardening** — automatic reconnection, session resumption, context window compression, silent turn recovery
- **Singleton daemon** — managed via systemd user service with IPC toggle via Unix socket
- **Noise reduction** — in-process mic noise suppression before sending audio

## Architecture

```
┌─────────────────────────────────────────────────┐
│                  StacyDaemon                     │
│  ┌───────────┐  ┌──────────┐  ┌──────────────┐ │
│  │ WakeWord  │  │   IPC    │  │  Glow Overlay │ │
│  │ (Porcupine│  │ (Unix    │  │  (GTK3/Cairo) │ │
│  │  .ppn)    │  │  Socket) │  │              │  │
│  └─────┬─────┘  └────┬─────┘  └──────────────┘ │
│        │              │                          │
│        ▼              ▼                          │
│  ┌─────────────────────────────┐                 │
│  │         Session             │                 │
│  │  ┌─────────┐ ┌───────────┐ │                 │
│  │  │  Audio  │ │  Gemini   │ │                 │
│  │  │ Service │ │  Live WS  │ │                 │
│  │  └────┬────┘ └─────┬─────┘ │                 │
│  │       │       ┌────┴────┐   │                 │
│  │       │       │ LangGraph│  │                 │
│  │       │       │ Tool     │  │                 │
│  │       │       │ Executor │  │                 │
│  │       │       └─────────┘   │                 │
│  └─────────────────────────────┘                 │
└─────────────────────────────────────────────────┘
```

## Agent Modules

| Module | Tools | Description |
|--------|-------|-------------|
| `shell` | `run_command` | Execute shell commands with timeout |
| `web_search` | `web_search` | DuckDuckGo search |
| `web_scraper` | `scrape_url` | Extract content from web pages |
| `browser` | `open_url` | Open URLs in the default browser |
| `music` | `play_music`, `stop_music`, etc. | YouTube music via tuimp |
| `file_manager` | `open_file`, `read_file`, etc. | File operations |
| `window_manager` | `focus_window`, `close_window`, etc. | BSPWM window control |
| `system` | `system_diagnostics`, `system_suspend`, etc. | System info & power management |
| `vision` | `look_at_screen`, `read_text_on_screen` | Screenshot analysis via Gemini |
| `adb` | `adb_command`, `adb_connect_wireless` | Android device control |

## Prerequisites

- **Arch Linux** with **BSPWM** (other WMs may work with platform driver changes)
- **Python 3.12+**
- **PulseAudio** or **PipeWire** (with PulseAudio compatibility)
- **Picovoice account** — for Porcupine wake word (free tier works)
- **Google AI API key** — for Gemini access

### System packages

```bash
sudo pacman -S python gtk3 python-gobject cairo mpv
```

## Installation

```bash
git clone https://github.com/kanha321/stacy.git
cd stacy

# Create virtual environment
python -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### Environment variables

Create a `.env` file in the project root:

```env
GOOGLE_API_KEY=your_gemini_api_key
PV_ACCESS_KEY=your_picovoice_access_key
```

### Picovoice wake word model

Train a custom "Stacy" wake word model at [console.picovoice.ai](https://console.picovoice.ai/) and place the `.ppn` file in the project root.

## Usage

### Run directly

```bash
python main.py          # Normal mode
python main.py --debug  # With console logging
```

### Run as a systemd service

```bash
# Copy the service file
cp systemd/stacy.service ~/.config/systemd/user/

# Edit DISPLAY if needed (check with: echo $DISPLAY)
# Then enable and start
systemctl --user daemon-reload
systemctl --user enable stacy.service
systemctl --user start stacy.service
```

### Toggle session (keybinding)

```bash
# Send a toggle command to the running daemon
./stacy-toggle.sh
# Bind this to a key in your BSPWM/sxhkd config
```

## Configuration

All settings live in [`config.py`](config.py):

| Setting | Default | Description |
|---------|---------|-------------|
| `LIVE_MODEL` | `gemini-2.5-flash-native-audio-latest` | Gemini model for voice |
| `WAKE_WORD_SENSITIVITY` | `0.5` | Wake word detection sensitivity |
| `GLOW_BACKEND` | `gtk` | Glow overlay: `gtk`, `eww`, `both`, `none` |
| `CONTEXT_MAX_CHARS` | `32000` | Cross-session context size limit |
| `NOISE_REDUCTION_STRENGTH` | `0.5` | Mic noise suppression (0-1) |
| `MAX_RECONNECTS` | `50` | Max Gemini reconnection attempts |

## Project Structure

```
stacy-clean/
├── main.py                  # Entry point
├── config.py                # All configuration
├── run.sh                   # Launcher script (venv + exec)
├── stacy_glow_overlay.py    # GTK3 screen edge glow
├── stacy/
│   ├── persona.py           # Stacy's personality & system prompt
│   ├── log.py               # Logging setup
│   ├── core/
│   │   ├── daemon.py        # Top-level orchestrator
│   │   ├── session.py       # Gemini Live session lifecycle
│   │   ├── context.py       # Cross-session memory
│   │   ├── state.py         # State manager (OFF/LISTENING/SPEAKING/PROCESSING)
│   │   ├── ipc.py           # Unix socket IPC server
│   │   └── singleton.py     # Single-instance enforcement
│   ├── agents/
│   │   ├── graph.py         # LangGraph tool executor
│   │   ├── shell.py         # Shell command execution
│   │   ├── music.py         # Music playback
│   │   ├── vision.py        # Screen analysis
│   │   ├── adb.py           # Android device control
│   │   └── ...              # Other agent modules
│   ├── voice/
│   │   ├── audio.py         # Mic input + TTS playback
│   │   ├── gemini_live.py   # Gemini Live WebSocket client
│   │   └── wakeword.py      # Porcupine wake word detection
│   └── platform/
│       ├── interface.py      # Platform driver interface
│       ├── arch_bspwm.py     # Arch + BSPWM implementation
│       └── factory.py        # Platform detection
├── systemd/
│   └── stacy.service        # systemd user service
├── eww/                     # EWW-based glow (alternative)
├── scripts/                  # Helper scripts
└── sounds/                   # Activation chimes
```

## Created by

**Kanha** — [github.com/kanha321](https://github.com/kanha321)
