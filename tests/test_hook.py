import json
import os
import subprocess
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "hooks", "image_compress.py")


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "shot é.png")
        image = Image.new("RGB", (640, 360), "white")
        ImageDraw.Draw(image).text((20, 20), "hello " + self.id(), fill="black")
        ImageDraw.Draw(image).rectangle((300, 100, 600, 300), fill=tuple(os.urandom(3)))
        image.save(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, choice="Cancel", prompt="describe", path=None):
        payload = {"prompt": prompt, "attachments": [
            {"type": "image", "file_path": path or self.path}]}
        return self.run_raw(payload, choice)

    def run_raw(self, payload, choice="Cancel"):
        result = subprocess.run(
            [sys.executable, HOOK], input=json.dumps(payload).encode(),
            capture_output=True, env={**os.environ, "IMGCOMPRESS_TEST": choice}, check=True)
        out = result.stdout.decode().strip()
        return json.loads(out) if out else None

    def test_text_only_passes(self):
        self.assertIsNone(self.run_raw({"prompt": "hi"}))

    def test_cancel_blocks_and_keeps_source(self):
        with open(self.path, "rb") as f:
            before = f.read()
        self.assertEqual(self.run_hook()["decision"], "block")
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_compressed_is_identical_and_can_be_resent(self):
        reason = self.run_hook("Use compressed")["reason"]
        out = reason.splitlines()[-1]
        with Image.open(out) as new, Image.open(self.path) as old:
            self.assertEqual(new.size, old.size)
            self.assertEqual(new.convert("RGBA").tobytes(), old.convert("RGBA").tobytes())
        self.assertIsNone(self.run_hook(path=out))

    def test_lossy_fallback_keeps_resolution(self):
        noise = [Image.effect_noise((400, 300), 40) for _ in range(3)]
        Image.merge("RGB", noise).save(self.path)
        out = self.run_hook("Use compressed")["reason"].splitlines()[-1]
        self.assertLess(os.path.getsize(out), os.path.getsize(self.path))
        with Image.open(out) as new:
            self.assertEqual(new.size, (400, 300))

    def test_no_display_holds_unless_original_tag(self):
        self.assertEqual(self.run_hook("NoDisplay")["decision"], "block")
        self.assertIsNone(self.run_hook("NoDisplay", prompt="describe #original"))

    def test_missing_file_blocks(self):
        self.assertEqual(self.run_hook(path=self.path + ".gone")["decision"], "block")


class InstallTest(unittest.TestCase):
    def test_install_twice_then_uninstall(self):
        with tempfile.TemporaryDirectory() as config:
            settings = os.path.join(config, "settings.json")
            other = {"hooks": [{"type": "command", "command": "echo"}]}
            with open(settings, "w") as f:
                json.dump({"theme": "dark", "hooks": {"UserPromptSubmit": [other]}}, f)
            env = {**os.environ, "CLAUDE_CONFIG_DIR": config, "PATH": ""}

            def install(*args):
                subprocess.run([sys.executable, os.path.join(ROOT, "install.py"), *args],
                               env=env, check=True, capture_output=True)
                with open(settings) as f:
                    return json.load(f)

            install()
            groups = install()["hooks"]["UserPromptSubmit"]
            self.assertEqual(len(groups), 2)
            after = install("--uninstall")
            self.assertEqual(after["hooks"]["UserPromptSubmit"], [other])
            self.assertEqual(after["theme"], "dark")


if __name__ == "__main__":
    unittest.main()
