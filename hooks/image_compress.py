#!/usr/bin/env python3
"""Claude Code UserPromptSubmit hook: compress attached images before sending.

A message with an image is held until you choose what to send. Compression is
runs locally, keeps the same width x height and never modifies the source image.
Lossless methods are tried first; a lossy one is offered only when needed. Works on macOS, Windows and Linux.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

BASE = tempfile.gettempdir() if os.name == "nt" else "/tmp"
# One folder per user, because /tmp is shared on macOS and Linux.
SUFFIX = "" if os.name == "nt" else f"-{os.getuid()}"
WORK = os.path.join(BASE, "claude-image-compress" + SUFFIX)
APPROVED = os.path.join(WORK, "approved.txt")
TIMEOUT = 120  # seconds a dialog waits before cancelling
TEST = os.environ.get("IMGCOMPRESS_TEST")


class NoDisplay(Exception):
    """No window can be shown (SSH session, container, missing Tk)."""


def block(reason):
    print(json.dumps({"decision": "block", "reason": reason}))
    sys.exit(0)


def human(n):
    return f"{n / 1048576:.2f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB"


def pixel_id(img):
    """Identifies an image by its pixels, so a re-encoded copy still matches."""
    data = img.convert("RGBA").tobytes()
    return f"{img.width}x{img.height}:{hashlib.sha256(data).hexdigest()}"


def approved_ids():
    try:
        with open(APPROVED, encoding="utf-8") as f:
            return set(f.read().split())
    except FileNotFoundError:
        return set()


def approve(keys):
    with open(APPROVED, "a", encoding="utf-8") as f:
        f.write("".join(k + "\n" for k in keys))


def prepare_folder():
    os.makedirs(WORK, mode=0o700, exist_ok=True)
    if os.name != "nt" and (os.path.islink(WORK) or os.stat(WORK).st_uid != os.getuid()):
        block("Image check: the temp folder is not safe, so nothing was sent.")


def compress(img, name, original_size):
    """Return (size, path, lossy) for the version to offer, or None.

    A pixel-identical version is preferred if it saves at least 10%. Otherwise
    the smallest version overall is offered and marked as lossy when it is.
    """
    from PIL import Image

    target = pixel_id(img)
    keep = {"icc_profile": img.info["icc_profile"]} if img.info.get("icc_profile") else {}
    attempts = [
        ("webp", "webp", False, {"lossless": True, "method": 6, "exact": True}),
        ("png", "png", False, {"optimize": True}),
        ("256.png", "png", True, {"optimize": True}),
        ("q90.webp", "webp", True, {"quality": 90, "method": 6}),
    ]
    exact, lossy = [], []
    for suffix, fmt, is_lossy, options in attempts:
        path = os.path.join(WORK, f"{name}_compressed.{suffix}")
        try:
            source = img
            if suffix == "256.png":
                # Method 2 is fast octree, the one that accepts transparency.
                source = img.convert("RGBA").quantize(colors=256, method=2)
            source.save(path, format=fmt, **options, **keep)
            with Image.open(path) as check:
                if check.size != img.size:
                    continue
                identical = pixel_id(check) == target
        except (OSError, ValueError, KeyError):
            continue
        result = (os.path.getsize(path), path, not identical)
        if identical:
            exact.append(result)
        elif is_lossy:
            lossy.append(result)
    if exact and min(exact)[0] <= original_size * 0.9:
        return min(exact)
    smallest = min(exact + lossy, default=None)
    return smallest if smallest and smallest[0] <= original_size * 0.9 else None


def mac_dialog(message, buttons):
    names = ", ".join(json.dumps(b) for b in buttons)
    script = (
        "on run argv\n"
        'set r to display dialog (item 1 of argv) with title "Image check" '
        f"buttons {{{names}}} giving up after {TIMEOUT}\n"
        'if gave up of r then return "Cancel"\n'
        "return button returned of r\n"
        "end run"
    )
    result = subprocess.run(["osascript", "-e", script, message],
                            capture_output=True, text=True)
    if result.returncode == 0:
        return result.stdout.strip()
    if "-128" in result.stderr:  # the user pressed Cancel
        return "Cancel"
    raise NoDisplay()


def tk_dialog(message, buttons):
    try:
        import tkinter as tk

        root = tk.Tk()
    except Exception as error:
        raise NoDisplay() from error
    answer = ["Cancel"]

    def choose(value):
        answer[0] = value
        root.destroy()

    root.title("Image check")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    tk.Label(root, text=message, justify="left", padx=24, pady=16).pack()
    row = tk.Frame(root, pady=12)
    row.pack()
    for name in buttons:
        tk.Button(row, text=name, width=16,
                  command=lambda n=name: choose(n)).pack(side="left", padx=6)
    root.protocol("WM_DELETE_WINDOW", lambda: choose("Cancel"))
    root.after(TIMEOUT * 1000, lambda: choose("Cancel"))
    root.mainloop()
    return answer[0]


def dialog(message, buttons):
    # Test switch: it can only force outcomes that keep the message held.
    if TEST in ("Cancel", "Use compressed"):
        return TEST
    if TEST == "NoDisplay":
        raise NoDisplay()
    if sys.platform == "darwin":
        return mac_dialog(message, buttons)
    return tk_dialog(message, buttons)


def to_clipboard(text):
    """Copy text to the clipboard. Returns False if no clipboard tool works."""
    if TEST:
        return False
    if sys.platform == "darwin":
        commands = [["pbcopy"]]
    elif os.name == "nt":
        commands = [["powershell", "-NoProfile", "-Command",
                     "[Console]::InputEncoding=[Text.Encoding]::UTF8; "
                     "Set-Clipboard -Value ([Console]::In.ReadToEnd())"]]
    else:
        commands = [["wl-copy"], ["xclip", "-selection", "clipboard"],
                    ["xsel", "--clipboard", "--input"]]
    for command in commands:
        if not shutil.which(command[0]):
            continue
        try:
            # No captured pipes: Linux clipboard tools stay running.
            subprocess.run(command, input=text.encode("utf-8"), check=True,
                           timeout=15, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,
                           env={**os.environ, "LC_CTYPE": "UTF-8"})
            return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def handle(images, prompt):
    try:
        from PIL import Image
    except ImportError:
        block("Image check: Pillow is not installed, so nothing was sent. "
              "Run: python -m pip install Pillow")
    prepare_folder()
    chosen, originals = [], []
    for number, item in enumerate(images, 1):
        source = item.get("file_path")
        if not source or not os.path.isfile(source):
            block("Image check: the image could not be read, so nothing was sent.")
        size = os.path.getsize(source)
        with Image.open(source) as img:
            img.load()
            key = pixel_id(img)
            if key in approved_ids():
                continue
            animated = getattr(img, "is_animated", False)
            best = None if animated else compress(img, f"{key[-12:]}_{number}", size)
            dims = f"{img.width}x{img.height}"

        head = f"Image {number} of {len(images)}\n\nOriginal: {human(size)}, {dims}\n"
        if best:
            saved = (1 - best[0] / size) * 100
            message = (head + f"Compressed: {human(best[0])}, {dims} "
                       f"({saved:.0f}% smaller)\n"
                       + ("Slight quality loss: check small text.\n" if best[2]
                          else "Lossless: every pixel is the same.\n")
                       + "\nWhich one do you want to send?")
            buttons = ["Cancel", "Send original", "Use compressed"]
        else:
            message = head + "No version at least 10% smaller is possible."
            buttons = ["Cancel", "Send original"]

        try:
            answer = dialog(message, buttons)
        except NoDisplay:
            if "#original" not in prompt:
                extra = f"\nCompressed file: {best[1]}" if best else ""
                block("Image check: no window can be shown here, so nothing was "
                      "sent.\n" + message + extra + "\nTo send the original, add "
                      "#original to your message. To send the compressed file, "
                      "remove the image and include its path instead.")
            answer = "Send original"

        if answer == "Use compressed" and best:
            with Image.open(best[1]) as out:
                approve([pixel_id(out)])
            chosen.append(best[1])
        elif answer == "Send original":
            originals.append(key)
        else:
            block("Image check: cancelled. Nothing was sent.")

    if chosen:
        approve(originals)
        text = re.sub(r"\[Image #\d+\]", "", prompt).strip()
        copied = to_clipboard("\n".join(([text] if text else []) + chosen))
        keys = "Cmd+V" if sys.platform == "darwin" else "Ctrl+V"
        how = (f"Your prompt and the compressed file path are on the clipboard. "
               f"Remove the attached image, paste ({keys}) and send."
               if copied else
               "Remove the attached image, add this path to your prompt and send.")
        if originals:
            how += " Re-attach any image you chose to send as original."
        block("Image check: nothing was sent. " + how + "\n" + "\n".join(chosen))


def main():
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
        images = [a for a in data.get("attachments") or []
                  if a.get("type") == "image"]
        if images:
            handle(images, data.get("prompt") or "")
    except Exception as error:
        if '"image"' in raw:
            block(f"Image check failed, so nothing was sent: {error}")


if __name__ == "__main__":
    main()
