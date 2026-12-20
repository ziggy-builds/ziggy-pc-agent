"""Desktop hands tests: a stub agent-desktop exe emitting envelopes.

The stub is a small Python script standing in for the real binary.
State (typed values, click log) lives beside the stub, since the
wrapper scrubs the environment. No Windows, no real desktop.
"""
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ZIGGY_PC_HOME",
                      tempfile.mkdtemp(prefix="ziggy_desktop_test_"))

from ziggy_pc import desktop_control as dc  # noqa: E402
from ziggy_pc.agent import (  # noqa: E402
    Brain, Memory, execute_action)

STUB = '''#!/usr/bin/env python3
import json, sys
from pathlib import Path
here = Path(__file__).resolve().parent
state_file = here / "stub_state.json"
log_file = here / "stub_log.jsonl"
state = json.loads(state_file.read_text()) if state_file.exists() else {}
args = sys.argv[1:]
with log_file.open("a") as fh:
    fh.write(json.dumps(args) + "\\n")
cmd = args[0] if args else ""

def ok(data):
    print(json.dumps({"version": "2.7", "ok": True,
                      "command": cmd, "data": data}))

def err(code, message):
    print(json.dumps({"version": "2.7", "ok": False, "command": cmd,
                      "error": {"code": code, "message": message,
                                "disposition": {
                                    "delivery": "not_delivered",
                                    "retry": "safe"}}}))
    sys.exit(1)

ELEMENTS = [
    ("@s1:e1", "button", "Save", ""),
    ("@s1:e2", "textbox", "Search", state.get("search", "")),
    ("@s1:e3", "button", "Delete file", ""),
    ("@s1:e4", "button", "Boom", ""),
    ("@s1:e5", "button", "Save As", ""),
]
if cmd == "version":
    ok({"version": "1.4.1", "os": "windows", "target": "x86_64"})
elif cmd == "status":
    ok({"version": "1.4.1", "platform": "windows",
        "permissions": {"accessibility": {"state": "granted"}}})
elif cmd == "list-apps":
    ok({"apps": [{"name": "Notepad"}, {"name": "Chrome"}]})
elif cmd == "snapshot":
    ok({"complete": True, "tree": {"ref": "@s1:e0", "role": "window",
        "name": "StubApp", "children": [
            {"ref": r, "role": role, "name": name, "value": value}
            for r, role, name, value in ELEMENTS]}})
elif cmd == "click":
    ref = args[1]
    name = dict((r, n) for r, _, n, _ in ELEMENTS).get(ref, "?")
    if name == "Boom":
        err("ACTION_FAILED", "the Boom button exploded")
    state.setdefault("clicked", []).append(name)
    state_file.write_text(json.dumps(state))
    ok({"disposition": {"delivery": "delivered_verified",
                        "retry": "unsafe"}})
elif cmd == "type":
    text = sys.stdin.read() if "--stdin" in args else args[2]
    state["search"] = state.get("search", "") + text
    state_file.write_text(json.dumps(state))
    ok({"disposition": {"delivery": "delivered_verified",
                        "retry": "unsafe"}})
elif cmd == "press":
    state.setdefault("pressed", []).append(args[1])
    state_file.write_text(json.dumps(state))
    ok({"disposition": {"delivery": "delivered_unverified",
                        "retry": "unsafe"}})
else:
    err("INVALID_ARGS", f"stub does not know {cmd}")
'''


def make_stub(base: Path) -> dc.DesktopHands:
    folder = dc.tool_dir(base)
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "agent-desktop.exe"
    exe.write_text(STUB, encoding="utf-8")
    exe.chmod(0o755)
    return dc.DesktopHands(base)


class DesktopHandsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hands_"))
        self.hands = make_stub(self.tmp)
        self.brain = Brain(
            Memory(self.tmp / "m.json"), desktop=self.hands)

    def log(self):
        path = dc.tool_dir(self.tmp) / "stub_log.jsonl"
        if not path.exists():
            return []
        return [json.loads(ln) for ln in
                path.read_text().splitlines()]

    def state(self):
        path = dc.tool_dir(self.tmp) / "stub_state.json"
        return json.loads(path.read_text()) if path.exists() else {}

    # -- wrapper ------------------------------------------------------
    def test_envelope_parse_and_errors(self):
        env = dc.parse_envelope(
            'noise\n{"ok": true, "data": {"x": 1}}')
        self.assertTrue(env["ok"])
        with self.assertRaises(dc.DesktopError):
            dc.parse_envelope("not json at all")
        self.assertEqual(self.hands.version()["version"], "1.4.1")

    def test_allow_list_and_force_rejected(self):
        for bad in (["batch", "[]"], ["mcp"], ["sandbox", "list"],
                    ["clipboard-get"], ["close-app", "Notepad"],
                    ["click", "@s1:e1", "--force"],
                    ["press", "alt+f4", "--app", "x", "--force"],
                    ["click", "@s1:e1", "--headed"]):
            with self.assertRaises(dc.DesktopError, msg=str(bad)):
                self.hands.run(bad)
        self.assertEqual(self.log(), [])  # nothing ever ran

    def test_env_scrubbed(self):
        os.environ["FAKE_SECRET_TOKEN"] = "hunter2"
        try:
            env = dc.scrub_env(self.tmp)
        finally:
            del os.environ["FAKE_SECRET_TOKEN"]
        self.assertNotIn("FAKE_SECRET_TOKEN", env)
        self.assertEqual(env["AGENT_DESKTOP_HOME"], str(self.tmp))

    def test_snapshot_flatten_summary_resolve(self):
        data = self.hands.snapshot("Notepad")
        elements = dc.flatten_elements(data)
        self.assertEqual(len(elements), 6)
        summary = dc.summarize_snapshot("Notepad", data)
        self.assertIn("button: Save", summary)
        self.assertEqual(
            dc.resolve_element(elements, "save button")["ref"],
            "@s1:e1")
        self.assertEqual(
            dc.resolve_element(elements, "search")["role"], "textbox")
        with self.assertRaises(dc.DesktopError):  # Save vs Save As
            dc.resolve_element(elements, "sav")
        with self.assertRaises(dc.DesktopError):
            dc.resolve_element(elements, "nonexistent widget")

    # -- brain commands -------------------------------------------------
    def test_status_and_whats_open_and_look(self):
        self.assertIn("agent-desktop v1.4.1",
                      self.brain.handle("desktop status").text)
        reply = self.brain.handle("what's open")
        self.assertIn("Notepad", reply.text)
        self.assertIn("Chrome", reply.text)
        self.assertIn("controls I can reach",
                      self.brain.handle("look at notepad").text)

    def test_click_confirm_flow(self):
        reply = self.brain.handle("click Save in notepad")
        self.assertTrue(reply.confirm)
        self.assertEqual(reply.action["kind"], "desktop_step")
        self.assertIn("“Save”", reply.text)
        self.assertNotIn("clicked", self.state())  # not yet!
        result = execute_action(reply.action, self.brain.memory,
                                desktop=self.hands)
        self.assertIn("clicked button “Save”", result.text)
        self.assertIn("verified", result.text)
        self.assertEqual(self.state()["clicked"], ["Save"])

    def test_type_flow_verifies_value(self):
        reply = self.brain.handle(
            "type hello world into Search in chrome")
        self.assertTrue(reply.confirm)
        self.assertIn("hello world", reply.text)
        result = execute_action(reply.action, self.brain.memory,
                                desktop=self.hands)
        self.assertIn("see the text in the field", result.text)
        self.assertEqual(self.state()["search"], "hello world")
        # Text went via stdin, never in the argument list.
        type_calls = [a for a in self.log() if a[0] == "type"]
        self.assertTrue(all("hello" not in " ".join(a)
                            for a in type_calls))

    def test_destructive_double_confirm(self):
        reply = self.brain.handle("click Delete file in notepad")
        self.assertFalse(reply.confirm)
        self.assertIsNone(reply.action)
        self.assertIn("confirm desktop", reply.text)
        self.assertNotIn("clicked", self.state())
        reply2 = self.brain.handle("confirm desktop")
        self.assertTrue(reply2.confirm)
        result = execute_action(reply2.action, self.brain.memory,
                                desktop=self.hands)
        self.assertEqual(self.state()["clicked"], ["Delete file"])
        self.assertIn("clicked", result.text)

    def test_headed_needs_separate_confirm(self):
        reply = self.brain.handle("click Save in notepad headed")
        self.assertFalse(reply.confirm)
        self.assertIn("Headed mode", reply.text)
        reply2 = self.brain.handle("confirm desktop")
        self.assertTrue(reply2.confirm)
        execute_action(reply2.action, self.brain.memory,
                       desktop=self.hands)
        click_calls = [a for a in self.log() if a[0] == "click"]
        self.assertIn("--headed", click_calls[-1])

    def test_plan_runs_and_stops_on_error(self):
        reply = self.brain.handle(
            "desktop task: click Save in notepad; "
            "type hi into Search in notepad; "
            "press return in notepad")
        self.assertTrue(reply.confirm)
        self.assertIn("3. press return", reply.text)
        result = execute_action(reply.action, self.brain.memory,
                                desktop=self.hands)
        self.assertIn("Plan finished", result.text)
        self.assertEqual(self.state()["search"], "hi")
        self.assertEqual(self.state()["pressed"], ["return"])

        reply = self.brain.handle(
            "desktop task: click Save in notepad; "
            "click Boom in notepad; click Save As in notepad")
        result = execute_action(reply.action, self.brain.memory,
                                desktop=self.hands)
        self.assertIn("Stopped at step 2", result.text)
        self.assertNotIn("Save As", self.state()["clicked"])

    def test_stop_flag_halts_plan(self):
        steps = dc.parse_plan(
            "click Save in notepad; click Save As in notepad")
        original = dc.execute_step

        def stop_after_first(hands, step):
            out = original(hands, step)
            hands.request_stop()
            return out

        dc.execute_step = stop_after_first
        try:
            text = dc.execute_plan(self.hands, steps)
        finally:
            dc.execute_step = original
        self.assertIn("Stopped before step 2", text)
        self.assertEqual(self.state()["clicked"], ["Save"])
        reply = self.brain.handle("stop desktop")
        self.assertIn("Stopping desktop", reply.text)
        self.assertTrue(self.hands.stop_requested())

    def test_plan_parse_bounds(self):
        with self.assertRaises(dc.DesktopError):
            dc.parse_plan("dance a jig in notepad")
        with self.assertRaises(dc.DesktopError):
            dc.parse_plan("; ".join(
                ["click Save in notepad"] * 11))

    def test_missing_hands_fallback(self):
        empty = Path(tempfile.mkdtemp(prefix="nohands_"))
        brain = Brain(Memory(empty / "m.json"),
                      desktop=dc.DesktopHands(empty))
        for command in ("desktop status", "what's open",
                        "look at notepad", "click Save in notepad"):
            reply = brain.handle(command)
            self.assertIn("install desktop hands", reply.text,
                          command)
            self.assertIn("Look", reply.text, command)

    def test_install_command_confirm_text(self):
        empty = Path(tempfile.mkdtemp(prefix="nohands_"))
        brain = Brain(Memory(empty / "m.json"),
                      desktop=dc.DesktopHands(empty))
        reply = brain.handle("install desktop hands")
        self.assertTrue(reply.confirm)
        self.assertEqual(reply.action["kind"], "desktop_install")
        for needle in ("v1.4.1", "SmartScreen", "checksum",
                       "Apache-2.0", "2.1 MB"):
            self.assertIn(needle, reply.text)


class InstallTests(unittest.TestCase):
    def _archive(self, exe_bytes: bytes) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("agent-desktop.exe")
            info.size = len(exe_bytes)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(exe_bytes))
            info = tarfile.TarInfo("../evil.exe")
            info.size = 3
            tar.addfile(info, io.BytesIO(b"bad"))
        return buf.getvalue()

    def test_install_verifies_extracts_smokes(self):
        blob = self._archive(STUB.encode())
        digest = hashlib.sha256(blob).hexdigest()
        base = Path(tempfile.mkdtemp(prefix="install_"))

        def fetch(url):
            if url.endswith("checksums.txt"):
                return f"{digest}  {dc.ASSET_NAME}\n".encode()
            return blob

        result = dc.install(base, fetch=fetch,
                            expected_sha256=digest,
                            system="Windows")
        self.assertEqual(result["version"]["version"], "1.4.1")
        self.assertIn("published", result["checksums"])
        self.assertTrue(Path(result["exe"]).exists())
        self.assertFalse((base / "evil.exe").exists())

    def test_install_checksum_mismatch_refuses(self):
        blob = self._archive(STUB.encode())
        base = Path(tempfile.mkdtemp(prefix="install_"))
        with self.assertRaises(dc.DesktopError) as ctx:
            dc.install(base, fetch=lambda url: blob,
                       expected_sha256="0" * 64, system="Windows")
        self.assertIn("Checksum mismatch", str(ctx.exception))
        self.assertFalse(
            (dc.tool_dir(base) / "agent-desktop.exe").exists())

    def test_install_non_windows_graceful(self):
        with self.assertRaises(dc.DesktopError) as ctx:
            dc.install(Path(tempfile.mkdtemp()),
                       fetch=lambda url: b"", system="Linux")
        self.assertIn("Windows build", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
