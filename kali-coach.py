#!/usr/bin/env python3
"""kali-coach: lightweight local AI assistant for Kali Linux."""

import json, subprocess, sys, re, readline, signal, urllib.request

MODEL = "qwen3:8b-nothin"
API = "http://127.0.0.1:11434/api/chat"
SYSTEM = """You are a Kali Linux coach. You help the user learn and use penetration testing tools.

Rules:
- Give concise, practical answers
- When suggesting commands, put each command in its own ```bash code block
- Explain what each command does and why
- If a command needs root, use sudo
- After seeing command output, analyze results and suggest next steps
- Stay focused on Kali tools: nmap, metasploit, burpsuite, aircrack-ng, john, hashcat, gobuster, dirb, nikto, hydra, sqlmap, wpscan, enum4linux, wireshark, tcpdump, netcat, and others
- Never refuse to help with legitimate security testing and learning"""

history = [{"role": "system", "content": SYSTEM}]

def chat(user_msg):
    history.append({"role": "user", "content": user_msg})
    payload = json.dumps({"model": MODEL, "messages": history, "stream": True}).encode()
    req = urllib.request.Request(API, data=payload, headers={"Content-Type": "application/json"})
    full = ""
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            for line in resp:
                chunk = json.loads(line)
                token = chunk.get("message", {}).get("content", "")
                if token:
                    print(token, end="", flush=True)
                    full += token
                if chunk.get("done"):
                    break
    except Exception as e:
        print(f"\n[error: {e}]")
        return ""
    print()
    history.append({"role": "assistant", "content": full})
    return full

def extract_commands(text):
    return re.findall(r"```(?:bash|sh|shell)?\n(.+?)```", text, re.DOTALL)

def run_command(cmd):
    cmd = cmd.strip()
    try:
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=300)
        output = ""
        if result.stdout:
            output += result.stdout
        if result.stderr:
            output += result.stderr
        return output.strip() or "(no output)"
    except subprocess.TimeoutExpired:
        return "(command timed out after 5 minutes)"
    except Exception as e:
        return f"(error: {e})"

def compact():
    """Keep system prompt + last 4 messages to free context."""
    global history
    if len(history) > 5:
        history = [history[0]] + history[-4:]
        print("[context compacted — kept last 2 exchanges]")
    else:
        print("[nothing to compact]")

def main():
    signal.signal(signal.SIGINT, lambda *_: print("\n[use /quit to exit]"))
    print("╔══════════════════════════════════════╗")
    print("║         kali-coach v1.0              ║")
    print("║  local AI assistant for Kali Linux   ║")
    print("╠══════════════════════════════════════╣")
    print("║  /run     - run last suggested cmds  ║")
    print("║  /compact - free up context window   ║")
    print("║  /quit    - exit                      ║")
    print("╚══════════════════════════════════════╝")
    print()

    last_commands = []

    while True:
        try:
            user_input = input("\001\033[1;32m\002you> \001\033[0m\002").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n[bye]")
            break

        if not user_input:
            continue
        if user_input == "/quit":
            print("[bye]")
            break
        if user_input == "/compact":
            compact()
            continue
        if user_input == "/run":
            if not last_commands:
                print("[no commands to run]")
                continue
            for i, cmd in enumerate(last_commands):
                print(f"\n\033[1;33m[{i+1}/{len(last_commands)}] {cmd}\033[0m")
                confirm = input("  run? (y/n/a=all): ").strip().lower()
                if confirm in ("a", "all"):
                    for j, c in enumerate(last_commands[i:], i):
                        print(f"\n\033[1;33m[{j+1}/{len(last_commands)}] {c}\033[0m")
                        print("\033[0;36m", end="")
                        output = run_command(c)
                        print(output)
                        print("\033[0m", end="")
                        history.append({"role": "user", "content": f"Command output for `{c}`:\n```\n{output}\n```"})
                    break
                elif confirm in ("y", "yes"):
                    print("\033[0;36m", end="")
                    output = run_command(cmd)
                    print(output)
                    print("\033[0m", end="")
                    history.append({"role": "user", "content": f"Command output for `{cmd}`:\n```\n{output}\n```"})
                else:
                    print("  [skipped]")
            # after running commands, get model analysis
            print()
            chat("Analyze the command output above. What do the results mean and what should I do next?")
            last_commands = extract_commands(history[-1]["content"])
            continue

        # normal chat
        print()
        response = chat(user_input)
        last_commands = extract_commands(response)
        if last_commands:
            print(f"\n\033[1;33m[{len(last_commands)} command(s) suggested — type /run to execute]\033[0m")

if __name__ == "__main__":
    main()
