# kali-coach

Lightweight local AI assistant for Kali Linux penetration testing. Runs entirely offline via Ollama. Single Python file, stdlib only, no framework bloat.

## What v2 changed

v1 dumped ten broad commands per turn behind a `/run` menu. v2 fixes the three things that made it slow and clunky on CPU-only hardware:

- **Smaller, faster model.** Default is `qwen3:4b-instruct-2507` (non-thinking, ~2× faster than qwen3:8b on a 16 GB CPU laptop). The 2507 refresh skips reasoning blocks that wasted tokens before generating an answer.
- **Structured output forces one command per turn.** v2 uses Ollama's JSON-schema output to require `{command, rationale, done}` on every reply. No more 10-command menus. The model literally cannot emit a list.
- **ReAct loop replaces the run-menu.** Each turn: model proposes one command → you press `y` (run) / `n` (skip) / `e` (edit inline) / `s` (stop loop) → output is fed back → model proposes the next command. Feels like working with a partner, not picking from a menu.

Plus: env-var config, session save/load, on-the-fly model swap, output truncation, context-fill indicator.

## What it does

- Interactive CLI chat with a local LLM tuned for Kali tools
- Proposes one command at a time with a short rationale
- Inline command editing before execution
- Truncates huge command output (long nmap scans, gobuster floods) before feeding it back to the model so context doesn't blow up
- Save and resume engagements across sessions
- Shows context fill — warns when it's time to `/compact`

## Requirements

- Kali Linux or any Debian-based distro
- Python 3.8+ (stdlib only, no `pip install` needed)
- [Ollama](https://ollama.ai)
- 16 GB RAM recommended for the default 4B model. 8 GB works with a smaller model (see Customization).
- No GPU required — designed for CPU

## Setup

### 1. Install Ollama

```bash
curl -fsSL https://ollama.ai/install.sh | sudo sh
```

### 2. Tune Ollama for CPU (one-time)

These environment variables make a real difference on CPU. Add to `~/.bashrc` or `~/.zshrc`:

```bash
export OLLAMA_FLASH_ATTENTION=1       # ~2x attention speedup where supported
export OLLAMA_KV_CACHE_TYPE=q8_0      # halve KV cache memory, frees RAM for weights
```

Then restart Ollama: `systemctl --user restart ollama` (or kill and re-run `ollama serve`).

### 3. Pull the model and apply the kali-coach Modelfile

```bash
ollama pull qwen3:4b-instruct-2507
ollama create kali-coach -f Modelfile
```

The `Modelfile` in this repo bakes in `num_ctx=2048`, the sampling settings from Qwen's model card, and the one-command-per-turn system prompt with few-shot examples.

If `qwen3:4b-instruct-2507` isn't in your Ollama registry yet, pull from Hugging Face instead:

```bash
ollama pull hf.co/Qwen/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M
```

Then edit the `FROM` line in `Modelfile` to match.

### 4. Install the script

```bash
git clone https://github.com/michaelbpyle/kali-coach.git
cp kali-coach/kali-coach.py ~/.local/bin/kali-coach
chmod +x ~/.local/bin/kali-coach
```

### 5. Run

```bash
kali-coach
```

If you used a different name in step 3, set it:

```bash
KALI_COACH_MODEL=kali-coach kali-coach
```

## Usage

```
you> find live hosts on 10.0.0.0/24

$ nmap -sn 10.0.0.0/24
  ARP/ping sweep, no port scan, fast on a /24.
y/n/e/s> y

Nmap scan report for 10.0.0.1
Host is up (0.0012s latency).
...
[exit 0]
[ctx ███░░░░░░░ 612/2048]

$ nmap -sV -p- 10.0.0.5
  full port scan with version detection on the live host you'd want to enumerate first
y/n/e/s> e
edit> nmap -sV -p 22,80,443,445 10.0.0.5
```

Press `y` to run as-is, `n` to ask for a different command, `e` to edit inline (the suggested command pre-fills your prompt — edit and hit Enter), or `s` to stop the loop and go back to typing your own question.

### Slash commands

| Command | Description |
|---------|-------------|
| `/help` | Show available commands |
| `/model <name>` | Switch Ollama model mid-session (e.g. `qwen2.5-coder:7b` if you want a bigger one for a tough problem) |
| `/system <text>` | Replace the system prompt for this session |
| `/save <name>` | Save current session to `~/.kali-coach/sessions/<name>.json` |
| `/load <name>` | Load a saved session |
| `/sessions` | List saved sessions |
| `/compact` | Drop old turns to free context |
| `/reset` | Clear history, keep system prompt |
| `/ctx` | Show approximate context fill |
| `/quit` | Exit |

## Environment variables

Override any default without editing the script:

| Variable | Default | Notes |
|----------|---------|-------|
| `KALI_COACH_MODEL` | `qwen3:4b-instruct-2507` | Any Ollama model name |
| `KALI_COACH_API` | `http://127.0.0.1:11434` | Point to a remote Ollama instance |
| `KALI_COACH_CTX` | `2048` | Context window (keep matched to your Modelfile) |
| `KALI_COACH_TEMP` | `0.3` | Sampling temperature for structured output |
| `KALI_COACH_MAX_OUTPUT` | `4000` | Chars of command output fed back to the model |
| `KALI_COACH_CMD_TIMEOUT` | `300` | Per-command timeout in seconds |
| `KALI_COACH_SYSTEM_FILE` | unset | Path to a file whose contents replace the built-in system prompt |
| `KALI_COACH_HOME` | `~/.kali-coach` | Where sessions live |

## Response times

On a mid-range CPU laptop (no GPU):

- `qwen3:4b-instruct-2507`: ~12-18 tokens/sec → tight answers in under 10 seconds
- `qwen2.5-coder:7b`: ~6-10 tokens/sec → use for tougher problems via `/model`
- First query after boot is slowest (model loads into RAM)

If yours is significantly slower, verify `OLLAMA_FLASH_ATTENTION=1` is set and that `num_thread` matches your physical (not logical) core count. Add `PARAMETER num_thread N` to the `Modelfile` and re-run `ollama create kali-coach -f Modelfile`.

## Lower-resource fallback

For machines under 16 GB RAM, swap to a smaller model:

```bash
KALI_COACH_MODEL=qwen3:1.7b kali-coach
```

Quality drops noticeably, but it stays responsive.

## Tests

```bash
python3 -m pytest tests/ -v
```

20 tests cover output truncation, history compaction, session save/load, slash dispatch, and config defaults. No Ollama required.

## Why not use an agent framework?

Agent frameworks (Claude Code, Goose, OpenInterpreter) send 4,000-6,000 token system prompts full of tool schemas. A 4-8B model on CPU spends minutes just processing the prompt before generating its first token.

kali-coach's system prompt is ~250 tokens. The model writes exactly one command per turn (enforced by JSON schema). The script handles execution. Same workflow as a heavy framework, orders of magnitude faster on local hardware.

## License

MIT
