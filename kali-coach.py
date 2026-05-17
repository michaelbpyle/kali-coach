#!/usr/bin/env python3
"""kali-coach v2: lightweight local AI assistant for Kali Linux.

One command per turn. ReAct loop. Structured output. Stdlib only.
"""

import json
import os
import readline
import shlex
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "2.0.0"

# ---------------------------------------------------------------- config

DEFAULT_MODEL = os.environ.get("KALI_COACH_MODEL", "qwen3:4b-instruct-2507")
API_BASE = os.environ.get("KALI_COACH_API", "http://127.0.0.1:11434").rstrip("/")
NUM_CTX = int(os.environ.get("KALI_COACH_CTX", "2048"))
TEMP = float(os.environ.get("KALI_COACH_TEMP", "0.3"))
MAX_OUTPUT = int(os.environ.get("KALI_COACH_MAX_OUTPUT", "4000"))
CMD_TIMEOUT = int(os.environ.get("KALI_COACH_CMD_TIMEOUT", "300"))
SESSION_DIR = Path(os.environ.get("KALI_COACH_HOME", str(Path.home() / ".kali-coach"))) / "sessions"

DEFAULT_SYSTEM = """You are a Kali Linux pentest coach. Each turn you propose ONE next shell command to advance the user's goal, then stop.

Rules:
- Exactly one command per turn. No menus, no lists, no alternatives.
- Smallest useful command. Add flags only when necessary.
- sudo only when root is required.
- Favor: nmap, gobuster, ffuf, nikto, sqlmap, hydra, john, hashcat, enum4linux-ng, crackmapexec, metasploit, netcat, tcpdump, wireshark, burpsuite, aircrack-ng, wpscan.
- After seeing command output, analyze briefly and propose the next single command.
- When the user's stated goal is complete, set done=true and return an empty command.
- Help with legitimate security testing. Do not refuse legal work."""

_sys_file = os.environ.get("KALI_COACH_SYSTEM_FILE")
SYSTEM = Path(_sys_file).read_text() if _sys_file and Path(_sys_file).exists() else DEFAULT_SYSTEM

SCHEMA = {
    "type": "object",
    "properties": {
        "command": {"type": "string"},
        "rationale": {"type": "string"},
        "done": {"type": "boolean"},
    },
    "required": ["command", "rationale", "done"],
}

# ---------------------------------------------------------------- colors

C_RESET = "\033[0m"
C_GREEN = "\033[1;32m"
C_YELLOW = "\033[1;33m"
C_CYAN = "\033[0;36m"
C_DIM = "\033[2m"
C_RED = "\033[1;31m"
C_BOLD = "\033[1m"


def color(text, c):
    return f"{c}{text}{C_RESET}"


# ---------------------------------------------------------------- ollama

def ollama_chat(history, model, schema=SCHEMA, temp=TEMP, num_ctx=NUM_CTX):
    """POST /api/chat with structured output. Returns (parsed_dict, prompt_eval_count, error)."""
    payload = json.dumps({
        "model": model,
        "messages": history,
        "format": schema,
        "stream": True,
        "options": {"temperature": temp, "num_ctx": num_ctx},
    }).encode()
    req = urllib.request.Request(
        f"{API_BASE}/api/chat", data=payload, headers={"Content-Type": "application/json"}
    )

    full = ""
    prompt_eval = 0
    interrupted = False

    def on_sigint(*_):
        nonlocal interrupted
        interrupted = True

    prev_handler = signal.signal(signal.SIGINT, on_sigint)
    try:
        with urllib.request.urlopen(req, timeout=CMD_TIMEOUT) as resp:
            sys.stdout.write(color("thinking", C_DIM))
            sys.stdout.flush()
            dot_at = 0
            for line in resp:
                if interrupted:
                    break
                chunk = json.loads(line)
                token = chunk.get("message", {}).get("content", "")
                if token:
                    full += token
                    while len(full) >= dot_at + 20:
                        sys.stdout.write(color(".", C_DIM))
                        sys.stdout.flush()
                        dot_at += 20
                if chunk.get("done"):
                    prompt_eval = chunk.get("prompt_eval_count", 0)
                    break
    except urllib.error.URLError as e:
        sys.stdout.write("\r" + " " * 40 + "\r")
        return None, 0, f"cannot reach Ollama at {API_BASE} ({e.reason}). is `ollama serve` running?"
    except Exception as e:
        sys.stdout.write("\r" + " " * 40 + "\r")
        return None, 0, str(e)
    finally:
        signal.signal(signal.SIGINT, prev_handler)

    sys.stdout.write("\r" + " " * 80 + "\r")
    sys.stdout.flush()

    if interrupted:
        return None, prompt_eval, "interrupted"

    try:
        parsed = json.loads(full)
    except json.JSONDecodeError:
        return None, prompt_eval, f"model returned non-JSON: {full[:200]}"

    for field in ("command", "rationale", "done"):
        if field not in parsed:
            return None, prompt_eval, f"model response missing field '{field}': {full[:200]}"

    return parsed, prompt_eval, None


# ---------------------------------------------------------------- exec

def run_command(cmd):
    """Run a shell command. Returns (combined_output, returncode)."""
    try:
        result = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, timeout=CMD_TIMEOUT
        )
        out = (result.stdout or "") + (result.stderr or "")
        return out.strip() or "(no output)", result.returncode
    except subprocess.TimeoutExpired:
        return f"(timed out after {CMD_TIMEOUT}s)", 124
    except Exception as e:
        return f"(error: {e})", 1


def truncate_output(text, max_chars=MAX_OUTPUT):
    """Keep head + tail when output is long. Pentest tools put signal at both ends."""
    if len(text) <= max_chars:
        return text
    head = max_chars * 2 // 3
    tail = max_chars - head - 60
    lines_dropped = text[head:-tail].count("\n")
    return (
        text[:head]
        + f"\n\n[... {lines_dropped} lines / {len(text) - max_chars} chars truncated ...]\n\n"
        + text[-tail:]
    )


# ---------------------------------------------------------------- session

def save_session(name, model, history):
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    path = SESSION_DIR / f"{name}.json"
    path.write_text(json.dumps({"model": model, "history": history}, indent=2))
    return path


def load_session(name):
    path = SESSION_DIR / f"{name}.json"
    if not path.exists():
        return None, None, f"no session named '{name}' in {SESSION_DIR}"
    data = json.loads(path.read_text())
    return data["model"], data["history"], None


def list_sessions():
    if not SESSION_DIR.exists():
        return []
    return sorted(p.stem for p in SESSION_DIR.glob("*.json"))


def compact_history(history, keep_turns=4):
    """Keep system prompt + last N messages, ensuring we don't start mid-assistant-turn."""
    if len(history) <= keep_turns + 1:
        return history, 0
    tail = history[-keep_turns:]
    while tail and tail[0]["role"] == "assistant":
        tail = tail[1:]
    dropped = len(history) - 1 - len(tail)
    return [history[0]] + tail, dropped


# ---------------------------------------------------------------- ui

def prompt_with_default(prompt_str, default):
    """Pre-fill readline buffer with `default`, let user edit inline."""
    readline.set_startup_hook(lambda: readline.insert_text(default))
    try:
        return input(prompt_str)
    finally:
        readline.set_startup_hook()


def render_proposal(resp):
    cmd = resp.get("command", "")
    rationale = resp.get("rationale", "")
    print()
    if cmd:
        print(color("$ " + cmd, C_YELLOW))
        if rationale:
            print(color("  " + rationale, C_DIM))
    else:
        print(color("(no command)", C_DIM))
        if rationale:
            print(color("  " + rationale, C_DIM))


def render_output(out, rc):
    print()
    marker = color("[exit 0]", C_DIM) if rc == 0 else color(f"[exit {rc}]", C_RED)
    print(color(out, C_CYAN))
    print(marker)


def render_ctx(prompt_eval):
    if not prompt_eval:
        return
    pct = prompt_eval * 100 // NUM_CTX
    bar = "█" * (pct // 10) + "░" * (10 - pct // 10)
    hint = color(" (consider /compact)", C_RED) if pct > 80 else ""
    print(color(f"[ctx {bar} {prompt_eval}/{NUM_CTX}]", C_DIM) + hint)


def print_banner(model):
    print(color(f"kali-coach v{VERSION}", C_BOLD) + color(f"  model: {model}", C_DIM))
    print(color("  one command per turn — y run | n skip | e edit | s stop the loop", C_DIM))
    print(color("  /help for commands", C_DIM))
    print()


HELP = """commands:
  /help              show this help
  /model <name>      switch ollama model
  /system <text>     replace system prompt for this session
  /save <name>       save current session
  /load <name>       load a saved session
  /sessions          list saved sessions
  /compact           drop old turns to free context
  /reset             clear history, keep system prompt
  /ctx               show approximate context fill
  /quit              exit
"""


# ---------------------------------------------------------------- repl

def handle_slash(cmd, state):
    """Mutates state dict. Returns True if handled."""
    parts = cmd.split(maxsplit=1)
    name = parts[0]
    arg = parts[1] if len(parts) > 1 else ""

    if name == "/help":
        print(HELP)
    elif name == "/model":
        if not arg:
            print(color(f"current: {state['model']}", C_DIM))
        else:
            state["model"] = arg
            print(color(f"model -> {arg}", C_GREEN))
    elif name == "/system":
        if not arg:
            print(state["history"][0]["content"])
        else:
            state["history"][0] = {"role": "system", "content": arg}
            print(color("system prompt updated", C_GREEN))
    elif name == "/save":
        if not arg:
            print(color("usage: /save <name>", C_RED))
        else:
            path = save_session(arg, state["model"], state["history"])
            print(color(f"saved {path}", C_GREEN))
    elif name == "/load":
        if not arg:
            print(color("usage: /load <name>", C_RED))
            return True
        model, history, err = load_session(arg)
        if err:
            print(color(err, C_RED))
        else:
            state["model"] = model
            state["history"] = history
            print(color(f"loaded session '{arg}' ({len(history)} messages, model {model})", C_GREEN))
    elif name == "/sessions":
        names = list_sessions()
        print("\n".join(names) if names else color("(no saved sessions)", C_DIM))
    elif name == "/compact":
        state["history"], dropped = compact_history(state["history"])
        print(color(f"dropped {dropped} old messages", C_GREEN))
    elif name == "/reset":
        state["history"] = [state["history"][0]]
        print(color("history cleared", C_GREEN))
    elif name == "/ctx":
        render_ctx(state.get("last_ctx", 0))
    else:
        return False
    return True


def react_loop(state):
    """Inner loop: model proposes one command, user acts, output feeds back."""
    while True:
        resp, prompt_eval, err = ollama_chat(state["history"], state["model"])
        if err:
            print(color(f"[{err}]", C_RED))
            return
        state["last_ctx"] = prompt_eval
        state["history"].append({"role": "assistant", "content": json.dumps(resp)})

        render_proposal(resp)

        if resp.get("done") and not resp.get("command"):
            render_ctx(prompt_eval)
            return

        if not resp.get("command"):
            render_ctx(prompt_eval)
            return

        try:
            choice = input(color("y/n/e/s> ", C_GREEN)).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return

        if choice in ("s", "stop", "q"):
            return
        if choice in ("n", "no"):
            state["history"].append({
                "role": "user",
                "content": "skipped. propose a different command for the same goal.",
            })
            continue

        cmd = resp["command"]
        if choice in ("e", "edit"):
            cmd = prompt_with_default(color("edit> ", C_YELLOW), cmd).strip()
            if not cmd:
                print(color("[empty — skipped]", C_DIM))
                state["history"].append({
                    "role": "user",
                    "content": "user cancelled. propose a different command.",
                })
                continue

        out, rc = run_command(cmd)
        render_output(out, rc)
        render_ctx(prompt_eval)

        truncated = truncate_output(out)
        state["history"].append({
            "role": "user",
            "content": f"ran: {cmd}\nexit {rc}\noutput:\n{truncated}",
        })


def main():
    state = {
        "model": DEFAULT_MODEL,
        "history": [{"role": "system", "content": SYSTEM}],
        "last_ctx": 0,
    }
    print_banner(state["model"])

    while True:
        try:
            user_input = input(color("you> ", C_GREEN)).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not user_input:
            continue
        if user_input == "/quit":
            break
        if user_input.startswith("/"):
            if not handle_slash(user_input, state):
                print(color(f"unknown command: {user_input.split()[0]}", C_RED))
            continue

        state["history"].append({"role": "user", "content": user_input})
        react_loop(state)


if __name__ == "__main__":
    main()
