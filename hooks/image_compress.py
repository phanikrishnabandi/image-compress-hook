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
import time

__version__ = "0.1.0"
MAX_AGE = 24 * 3600  # temporary copies older than this are deleted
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


def cleanup():
    """Delete old temporary copies. Runs on every message; never blocks one."""
    try:
        if os.path.islink(WORK) or not os.path.isdir(WORK):
            return
        if os.name != "nt" and os.stat(WORK).st_uid != os.getuid():
            return
        limit = time.time() - MAX_AGE
        with os.scandir(WORK) as entries:
            for entry in entries:
                if entry.is_file(follow_symlinks=False) and entry.stat().st_mtime < limit:
                    os.remove(entry.path)
    except OSError:
        pass


def prepare_folder():
    os.makedirs(WORK, mode=0o700, exist_ok=True)
    if os.name != "nt" and (os.path.islink(WORK) or os.stat(WORK).st_uid != os.getuid()):
        block("Image check: the temp folder is not safe, so nothing was sent.")


def tokens(width, height):
    """Estimated image tokens on high-resolution Claude models (28px patches)."""
    scale = min(1.0, 2576 / max(width, height))
    while True:
        w, h = max(1, int(width * scale)), max(1, int(height * scale))
        count = -(-w // 28) * -(-h // 28)
        if count <= 4784:
            return count
        scale *= 0.99


def shrink(img):
    """Crop blank borders, then downscale. Returns (image, list of changes)."""
    from PIL import Image, ImageChops

    out, notes = img, []
    rgb = img.convert("RGB")
    background = Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))
    difference = ImageChops.difference(rgb, background).convert("L")
    box = difference.point(lambda v: 255 if v > 8 else 0).getbbox()
    transparent = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
    if box and not transparent:
        box = (max(0, box[0] - 16), max(0, box[1] - 16),
               min(img.width, box[2] + 16), min(img.height, box[3] + 16))
        if (box[2] - box[0]) * (box[3] - box[1]) <= img.width * img.height * 0.9:
            out = img.crop(box)
            notes.append("blank borders cropped")

    # Screenshots repeat a few colours and need more pixels for small text.
    sample = rgb.resize((200, 200), Image.NEAREST)
    common = sum(c for c, _ in sorted(sample.getcolors(40000), reverse=True)[:16])
    screenshot = common >= 0.6 * 40000
    limit = 1456 if screenshot else 1092
    # Never go below half size, so text does not become unreadable.
    scale = max(0.5, limit / max(out.size))
    if scale < 0.95:
        out = out.convert("RGBA" if transparent else "RGB").resize(
            (round(out.width * scale), round(out.height * scale)), Image.LANCZOS)
        notes.append(("screenshot" if screenshot else "photo")
                     + f" downscaled to {scale:.0%}")
    return out, notes


def to_jpeg(source, name):
    """Convert HEIC to JPEG with macOS sips. Returns the new path or None."""
    path = os.path.join(WORK, f"{name}_converted.jpg")
    if shutil.which("sips"):
        result = subprocess.run(["sips", "-s", "format", "jpeg", source, "--out", path],
                                capture_output=True)
        if result.returncode == 0:
            return path
    try:
        import pillow_heif
        from PIL import Image

        pillow_heif.register_heif_opener()
        with Image.open(source) as img:
            img.convert("RGB").save(path, quality=92)
        return path
    except (ImportError, OSError, ValueError):
        return None


def compress(img, name, original_size, required=False):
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
    if required:
        return min(exact) if exact and min(exact)[0] <= original_size else smallest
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
        from PIL import Image, ImageOps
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
        heic = source.lower().endswith((".heic", ".heif"))
        opened = source
        if heic:
            stamp = hashlib.sha256(source.encode()).hexdigest()[:12]
            opened = to_jpeg(source, stamp)
            if not opened:
                block("Image check: HEIC could not be converted, so nothing was "
                      "sent. Run: python -m pip install pillow-heif")
        with Image.open(opened) as raw:
            raw.load()
            key = pixel_id(raw)
            if key in approved_ids() and not heic:
                continue
            animated = getattr(raw, "is_animated", False)
            # Re-encoding drops EXIF, so apply the camera rotation first.
            img = raw if animated else ImageOps.exif_transpose(raw)
            small, notes = (img, []) if animated else shrink(img)
            before = tokens(*img.size)
            after = tokens(*small.size)
            fewer = bool(notes) and after <= before * 0.9
            if not fewer:
                small, notes = img, []
                after = before
            best = None if animated else compress(
                small, f"{key[-12:]}_{number}", size, required=fewer or heic)
            dims = f"{img.width}x{img.height}"
            new_dims = f"{small.width}x{small.height}"

        head = (f"Image {number} of {len(images)}\n\n"
                f"Original: {human(size)}, {dims}, about {before} tokens\n")
        if best:
            message = (head + f"Smaller: {human(best[0])}, {new_dims}, "
                       f"about {after} tokens\n"
                       + (f"Changes: {', '.join(notes)}\n" if notes else
                          "Same resolution, so tokens are unchanged.\n")
                       + ("Slight quality loss: check small text.\n"
                          if best[2] or notes else "Lossless.\n")
                       + "\nWhich one do you want to send?")
            buttons = ["Cancel", "Send original", "Use compressed"]
        else:
            message = head + "No smaller version is worth offering."
            buttons = ["Cancel", "Send original"]
        if heic:  # Claude cannot read HEIC, so the original is not an option.
            buttons = ["Cancel", "Use compressed"]

        try:
            answer = dialog(message, buttons)
        except NoDisplay:
            if "#original" not in prompt:
                extra = f"\nCompressed file: {best[1]}" if best else ""
                block("Image check: no window can be shown here, so nothing was "
                      "sent.\n" + message + extra + "\nTo send the original, add "
                      "#original to your message. To send the compressed file, "
                      "remove the image and include its path instead.")
            answer = "Use compressed" if heic else "Send original"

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
    raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace")
    cleanup()
    try:
        data = json.loads(raw)
        prompt = data.get("prompt") or ""
        images = [a for a in data.get("attachments") or []
                  if a.get("type") == "image" or str(a.get("file_path", ""))
                  .lower().endswith((".heic", ".heif"))]
        # A HEIC file path typed or pasted into the message is converted too.
        found = re.findall(r"""'([^'\n]+\.hei[cf])'|"([^"\n]+\.hei[cf])"|((?:\\ |\S)+\.hei[cf])\b""",
                           prompt, re.IGNORECASE)
        for groups in found:
            text = next(g for g in groups if g)
            path = os.path.expanduser(text if os.name == "nt" else text.replace("\\ ", " "))
            if os.path.isfile(path):
                images.append({"type": "image", "file_path": path})
                for quoted in (f"'{text}'", f'"{text}"', text):
                    prompt = prompt.replace(quoted, "")
        if images:
            handle(images, prompt)
    except Exception as error:
        if '"image"' in raw:
            block(f"Image check failed, so nothing was sent: {error}")


if __name__ == "__main__":
    main()
