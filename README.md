# image-compress-hook

A [Claude Code](https://code.claude.com/docs/en/overview) hook that holds any
message with an attached image, shows the original and compressed size, and
lets you choose what to send.

- When the image is not downscaled, the resolution is unchanged. Lossless WebP or optimised PNG is used when it
  saves at least 10%. Otherwise a 256-colour PNG or WebP quality 90 may be
  offered, and the dialog says it loses some quality.
- To save tokens, it can offer to crop blank borders and downscale large
  images (screenshots to about 1456 px, photos to 1092 px, never below half).
  You choose each time. Token figures are estimates for high-resolution models.
- HEIC is converted on macOS with `sips`; elsewhere install `pillow-heif`.
  If attaching HEIC does nothing, paste the file path into your message.
- Compression runs on your computer. A held message does not reach the model.
- Your source image is never changed.

## System requirements

| Requirement | Details |
| --- | --- |
| Claude Code | 2.1.348 or newer (terminal or desktop Code tab). Does **not** work in ordinary Claude chat. |
| Python | 3.8 or newer |
| Pillow | 9.1 or newer |
| Disk | A few MB, plus temporary image copies |
| macOS | Nothing extra (uses `osascript` and `pbcopy`) |
| Windows 10/11 | Python from python.org with Tcl/Tk (the default), PowerShell |
| Linux | Tkinter for the dialog; `wl-clipboard`, `xclip` or `xsel` for the clipboard |

Linux packages on Debian or Ubuntu:

```
sudo apt install python3-tk python3-pip xclip
```

**Status: beta (0.1.0).** The dialog has been used by hand on macOS only. Windows and Linux are covered
only by the automated tests in `.github/workflows`, which cannot click the
dialog or use the clipboard. Reports are welcome.

## Install

```
git clone https://github.com/phanikrishnabandi/image-compress-hook.git
cd image-compress-hook
python -m pip install -r requirements.txt
python install.py
```

On macOS and Linux use `python3`. If pip says the environment is
"externally managed", create a virtual environment first and run both commands
with its Python:

```
python3 -m venv ~/.venvs/imgcompress
~/.venvs/imgcompress/bin/python -m pip install -r requirements.txt
~/.venvs/imgcompress/bin/python install.py
```

Then start a new Claude Code session. The installer backs up `settings.json`
to `settings.json.bak` and keeps your other settings and hooks.

## Use

1. Attach an image, type your prompt and send.
2. In the **Image check** dialog choose:
   - **Send original**: the message goes through unchanged.
   - **Use compressed**: nothing is sent. Your prompt and the compressed file
     path are copied to the clipboard. Remove the attachment, paste and send.
     Claude opens the file from that path (it may ask permission).
   - **Cancel** (or no answer for 2 minutes): nothing is sent.

**No display** (SSH, containers): the message is held and the sizes are shown.
Add `#original` to send the original, or remove the image and use the printed path.

## Uninstall

```
python install.py --uninstall
```

## Privacy and limits

- Compressed copies are kept in `/tmp/claude-image-compress-<user id>`
  (Windows: `%TEMP%\claude-image-compress`). Copies older than 24 hours are
  deleted the next time the hook runs.
- A blocked prompt can still appear in local transcripts and history.
- The hook sees the copy Claude Code saved, which may differ from your file.
- A hook cannot replace an attachment, so sending the compressed file takes a second send.
- Animated images are only offered as originals.
- If Python or the hook script stops working, text messages still go through and
  images are held. Re-run `install.py` to repair it. If the launcher file itself
  is deleted, remove the `image_compress` entry from `~/.claude/settings.json`.

## Test

```
python -m unittest discover -s tests -v
```

## License

MIT
