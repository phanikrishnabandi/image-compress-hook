import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "hooks", "image_compress.py")


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "shot é.png")
        image = Image.new("RGB", (640, 360), "white")
        ImageDraw.Draw(image).rectangle((0, 0, 639, 359), outline="black")
        image.putpixel((0, 0), (255, 255, 255))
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

    def test_large_screenshot_uses_fewer_pixels(self):
        image = Image.new("RGB", (2400, 1600), "white")
        ImageDraw.Draw(image).rectangle((100, 100, 2300, 1500), outline="black", width=8)
        ImageDraw.Draw(image).text((200, 200), self.id(), fill="black")
        image.save(self.path)
        reason = self.run_hook("Use compressed")["reason"]
        with Image.open(reason.splitlines()[-1]) as new:
            self.assertLess(new.width, 2400)
            self.assertGreaterEqual(new.width, 1100)

    @unittest.skipUnless(sys.platform == "darwin", "needs macOS sips")
    def test_heic_path_in_prompt_is_converted(self):
        heic = os.path.join(self.tmp.name, "my photo.heic")
        subprocess.run(["sips", "-s", "format", "heic", self.path, "--out", heic],
                       check=True, capture_output=True)
        out = self.run_raw({"prompt": f"look at '{heic}'"}, "Use compressed")
        with Image.open(out["reason"].splitlines()[-1]) as new:
            self.assertIn(new.format, ("WEBP", "PNG"))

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


class CleanupTest(unittest.TestCase):
    def test_only_old_copies_are_deleted(self):
        sys.path.insert(0, os.path.join(ROOT, "hooks"))
        import image_compress as hook

        hook.prepare_folder()
        old = os.path.join(hook.WORK, "test_old_compressed.png")
        new = os.path.join(hook.WORK, "test_new_compressed.png")
        for path in (old, new):
            with open(path, "w") as f:
                f.write("x")
        past = time.time() - hook.MAX_AGE - 60
        os.utime(old, (past, past))
        hook.cleanup()
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new))
        os.remove(new)


class LauncherTest(unittest.TestCase):
    TEXT = {"prompt": "hello é"}
    IMAGE = {"prompt": "hi", "attachments": [{"type": "image", "file_path": "missing.png"}]}

    def launch(self, payload, python):
        name = os.path.join(ROOT, "hooks", "image_compress_launcher.")
        if os.name == "nt":
            command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                       "-File", name + "ps1", python, HOOK]
        else:
            command = ["/bin/sh", name + "sh", python, HOOK]
        return subprocess.run(command, input=json.dumps(payload, ensure_ascii=False).encode(),
                              capture_output=True, env={**os.environ, "IMGCOMPRESS_TEST": "Cancel"})

    def test_working_hook(self):
        result = self.launch(self.TEXT, sys.executable)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, b""))
        result = self.launch(self.IMAGE, sys.executable)
        self.assertEqual(json.loads(result.stdout)["decision"], "block")

    def test_missing_python_holds_images_only(self):
        missing = os.path.join(ROOT, "no-such-python")
        self.assertEqual(self.launch(self.TEXT, missing).returncode, 0)
        self.assertEqual(self.launch(self.IMAGE, missing).returncode, 2)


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
