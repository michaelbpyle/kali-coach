# kali-coach

Lightweight local AI assistant for Kali Linux penetration testing. Runs entirely offline via Ollama with zero framework bloat.

## What It Does

- Interactive CLI chat with a local LLM tuned for Kali Linux tools
- Suggests commands in code blocks, then executes them on your confirmation
- Feeds command output back to the model for analysis and next-step coaching
- Streaming responses — tokens appear as they're generated
- Context compaction when conversations get long

## Requirements

- Kali Linux (or any Debian-based distro with pentesting tools installed)
- Python 3 (ships with Kali)
- [Ollama](https://ollama.ai) for local inference
- 16GB RAM recommended (runs on less with smaller models)
- No GPU required — runs on CPU

## Setup

### 1. Install Ollama

```bash
curl -fsSL https://ollama.ai/install.sh | sudo sh
```

### 2. Create the model

kali-coach uses a custom qwen3:8b variant with thinking mode disabled for faster responses.

```bash
ollama pull qwen3:8b

cat > /tmp/Modelfile << 'EOF'
FROM qwen3:8b
PARAMETER num_ctx 4096
TEMPLATE """{{- if or .System .Tools }}<|im_start|>system
{{ if .System }}{{ .System }}{{ end }}
{{- if .Tools }}

# Tools

You may call one or more functions to assist with the user query.

You are provided with function signatures within <tools></tools> XML tags:
<tools>
{{- range .Tools }}
{"type": "function", "function": {{ .Function }}}
{{- end }}
</tools>

For each function call, return a json object with function name and arguments within <tool_call></tool_call> XML tags:
<tool_call>
{"name": <function-name>, "arguments": <args-json-object>}
</tool_call>
{{- end -}}
<|im_end|>
{{ end }}
{{- range $i, $_ := .Messages }}
{{- $last := eq (len (slice $.Messages $i)) 1 -}}
{{- if eq .Role "user" }}<|im_start|>user
{{ .Content }} /no_think<|im_end|>
{{ else if eq .Role "assistant" }}<|im_start|>assistant
{{ if .Content }}{{ .Content }}
{{- else if .ToolCalls }}<tool_call>
{{ range .ToolCalls }}{"name": "{{ .Function.Name }}", "arguments": {{ .Function.Arguments }}}
{{ end }}</tool_call>
{{- end }}{{ if not $last }}<|im_end|>
{{ end }}
{{- else if eq .Role "tool" }}<|im_start|>user
<tool_response>
{{ .Content }}
</tool_response><|im_end|>
{{ end }}
{{- if and (ne .Role "assistant") $last }}<|im_start|>assistant
<think>

</think>

{{ end }}
{{- end }}"""
SYSTEM "You are a helpful Kali Linux assistant specializing in penetration testing tools and techniques."
EOF

ollama create qwen3:8b-nothin -f /tmp/Modelfile
```

### 3. Install kali-coach

```bash
curl -o ~/.local/bin/kali-coach https://raw.githubusercontent.com/michaelbpyle/kali-coach/master/kali-coach.py
chmod +x ~/.local/bin/kali-coach
```

Or clone the repo:

```bash
git clone https://github.com/michaelbpyle/kali-coach.git
cp kali-coach/kali-coach.py ~/.local/bin/kali-coach
chmod +x ~/.local/bin/kali-coach
```

### 4. Run

```bash
kali-coach
```

## Usage

```
you> how do I scan a network for active hosts?
```

The model responds with an explanation and commands in code blocks. Type `/run` to execute them with confirmation for each.

### Commands

| Command | Description |
|---------|-------------|
| `/run` | Execute the commands from the last response (confirms each one) |
| `/compact` | Free up context window when conversation gets long |
| `/quit` | Exit |

## Response Times

Depends on hardware. On a mid-range laptop CPU (no GPU):
- Simple questions: ~10 seconds
- Detailed multi-step guides: 30-90 seconds
- First query after boot is slowest (model loads into RAM)

## Customization

Edit `kali-coach.py` to change:
- `MODEL` — switch to a different Ollama model
- `SYSTEM` — customize the system prompt
- `API` — point to a different Ollama instance

## Why Not Use an Agent Framework?

Agent frameworks like Claude Code, Goose, and OpenClaw send massive system prompts (4,000-6,000+ tokens of tool schemas and instructions) that overwhelm small models on CPU. A 7-8B model spends minutes just processing the system prompt before generating a single token.

kali-coach skips all of that. The system prompt is ~200 tokens. The model writes commands naturally in code blocks. The script handles execution. Same workflow, orders of magnitude faster on local hardware.

## License

MIT
