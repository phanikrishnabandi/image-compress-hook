#!/usr/bin/env python3
"""Install or remove the image-compress hook for Claude Code.

    python install.py              install or update
    python install.py --uninstall  remove
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
SETTINGS = os.path.join(CONFIG, "settings.json")
TARGET = os.path.join(CONFIG, "hooks", "image_compress.py")
LAUNCHER_NAME = "image_compress_launcher." + ("ps1" if os.name == "nt" else "sh")
LAUNCHER = os.path.join(CONFIG, "hooks", LAUNCHER_NAME)


def ours(hook):
    text = " ".join([hook.get("command", "")] + list(hook.get("args", [])))
    return "image_compress" in os.path.basename(text.strip().strip('"'))


def load():
    if not os.path.exists(SETTINGS):
        return {}
    with open(SETTINGS, encoding="utf-8-sig") as f:
        text = f.read()
    try:
        return json.loads(text) if text.strip() else {}
    except json.JSONDecodeError as error:
        sys.exit(f"{SETTINGS} is not valid JSON ({error}). Nothing was changed.")


def save(settings):
    os.makedirs(CONFIG, exist_ok=True)
    if os.path.exists(SETTINGS):
        shutil.copy2(SETTINGS, SETTINGS + ".bak")
    # Write beside the file and swap, so an interruption cannot truncate it.
    temporary = SETTINGS + ".tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    os.replace(temporary, SETTINGS)


def without_ours(settings):
    hooks = settings.get("hooks", {})
    groups = []
    for group in hooks.get("UserPromptSubmit", []):
        rest = [h for h in group.get("hooks", []) if not ours(h)]
        if rest:
            groups.append({**group, "hooks": rest})
    if groups:
        hooks["UserPromptSubmit"] = groups
    else:
        hooks.pop("UserPromptSubmit", None)
    if not hooks:
        settings.pop("hooks", None)
    return settings


def check_requirements():
    if sys.version_info < (3, 8):
        sys.exit("Python 3.8 or newer is required.")
    try:
        from PIL import features
    except ImportError:
        sys.exit(f'Pillow is missing. Run: "{sys.executable}" -m pip install Pillow')
    if not features.check("webp"):
        print("Note: this Pillow has no WebP support, so only PNG will be tried.")
    if sys.platform != "darwin":
        try:
            import tkinter  # noqa: F401
        except ImportError:
            print("Note: Tkinter is missing, so no dialog can be shown (see README).")
    claude = shutil.which("claude")
    if claude:
        out = subprocess.run([claude, "--version"], capture_output=True, text=True).stdout
        try:
            version = tuple(int(p) for p in out.split()[0].split("."))
        except (IndexError, ValueError):
            version = None
        if version and version < (2, 1, 348):
            sys.exit(f"Claude Code 2.1.348 or newer is required (found {out.strip()}).")
    else:
        print("Note: 'claude' is not on PATH. Make sure it is version 2.1.348 or newer.")


def main():
    if "--uninstall" in sys.argv[1:]:
        save(without_ours(load()))
        for path in (TARGET, LAUNCHER):
            if os.path.exists(path):
                os.remove(path)
        print("Removed. Start a new Claude Code session.")
        return
    check_requirements()
    settings = without_ours(load())
    os.makedirs(os.path.dirname(TARGET), exist_ok=True)
    shutil.copy2(os.path.join(HERE, "hooks", "image_compress.py"), TARGET)
    shutil.copy2(os.path.join(HERE, "hooks", LAUNCHER_NAME), LAUNCHER)
    if os.name == "nt":
        command, args = "powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass",
                                           "-File", LAUNCHER, sys.executable, TARGET]
    else:
        command, args = "/bin/sh", [LAUNCHER, sys.executable, TARGET]
    entry = {"type": "command", "command": command, "args": args,
             "timeout": 600, "onFailure": "block"}
    settings.setdefault("hooks", {}).setdefault("UserPromptSubmit", []).append({"hooks": [entry]})
    save(settings)
    print(f"Installed. Settings: {SETTINGS}\nStart a new Claude Code session.")


if __name__ == "__main__":
    main()
