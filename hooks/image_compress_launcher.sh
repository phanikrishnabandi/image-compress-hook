#!/bin/sh
# Usage: image_compress_launcher.sh PYTHON SCRIPT
# If the hook cannot run, text messages still go through and images are held.
input=$(cat)
if output=$(printf '%s' "$input" | "$1" "$2"); then
    printf '%s' "$output"
    exit 0
fi
if printf '%s' "$input" | grep -Eiq '"type"[[:space:]]*:[[:space:]]*"image"|\.hei[cf]"'; then
    echo "Image check could not run, so nothing was sent. Re-run install.py, or remove it with: python install.py --uninstall" >&2
    exit 2
fi
exit 0
