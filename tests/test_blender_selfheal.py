import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ZIGGY_PC_HOME",
                      tempfile.mkdtemp(prefix="ziggy_heal_"))

from ziggy_pc import agent as A  # noqa: E402
from ziggy_pc.status import STATUS  # noqa: E402

# Cat's actual crash (2026-12-20, Blender 5.3): coder emitted the
# Blender 3.x Principled input name.
FAILING_SCRIPT = (
    "import bpy\n"
    "bpy.ops.object.select_all(action='SELECT')\n"
    "bpy.ops.object.delete()\n"
    "bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 1.7))\n"
    "head_mat = bpy.data.materials.new('Skin')\n"
    "head_mat.use_nodes = True\n"
    "head_mat_node_tree = head_mat.node_tree\n"
    'head_mat_node_tree.nodes["Principled BSDF"]'
    '.inputs["Subsurface"].default_value = 0.5\n'
    "bsdf = head_mat_node_tree.nodes['Principled BSDF']\n"
    "bsdf.inputs['Specular'].default_value = 0.4\n"
    "bsdf.inputs.get('Transmission').default_value = 0.1\n"
    'bsdf.inputs["Clearcoat"].default_value = 0.2\n'
    "bsdf.inputs['Base Color'].default_value = (0.5, 0.6, 0.7, 1)\n")

TRACEBACK = (
    "Traceback (most recent call last):\n"
    '  File "build.py", line 25, in <module>\n'
    '    head_mat_node_tree.nodes["Principled BSDF"]'
    '.inputs["Subsurface"].default_value = 0.5\n'
    "KeyError: 'bpy_prop_collection[key]: key \"Subsurface\" "
    "not found'")

FIXED_CODE = ("```python\nimport bpy\n"
              "bpy.ops.mesh.primitive_uv_sphere_add("
              "location=(0, 0, 1.7))\n"
              "m = bpy.data.materials.new('Skin')\n"
              "m.use_nodes = True\n"
              "set_input(principled(m), 'Subsurface Weight', 0.5)\n"
              "```")


class PreflightTests(unittest.TestCase):
    def test_cat_failing_script_patched(self):
        patched, notes = A.preflight_blender_script(FAILING_SCRIPT)
        self.assertNotIn('inputs["Subsurface"]', patched)
        self.assertIn('inputs["Subsurface Weight"]', patched)
        self.assertIn("inputs['Specular IOR Level']", patched)
        self.assertIn("inputs.get('Transmission Weight')", patched)
        self.assertIn('inputs["Coat Weight"]', patched)
        # Untouched names stay untouched.
        self.assertIn("inputs['Base Color']", patched)
        self.assertTrue(any("Subsurface" in n for n in notes))
        compile(patched, "<blender>", "exec")
        self.assertEqual(A.validate_blender_script(patched), [])

    def test_helper_injected_once_and_guards(self):
        patched = A.prepare_blender_script(FAILING_SCRIPT)
        self.assertEqual(patched.count("def set_input"), 1)
        again = A.prepare_blender_script(patched)
        self.assertEqual(again.count("def set_input"), 1)

        class Sock:
            default_value = None

        class Node:
            type = "BSDF_PRINCIPLED"

            def __init__(self):
                self.inputs = {"Subsurface Weight": Sock()}

        ns = {}
        exec(A.SET_INPUT_HELPER, ns)
        node = Node()
        # Old 3.x name resolves through the alias.
        self.assertTrue(ns["set_input"](node, "Subsurface", 0.5))
        self.assertEqual(
            node.inputs["Subsurface Weight"].default_value, 0.5)
        # Unknown socket: quiet no-op, never KeyError.
        self.assertFalse(ns["set_input"](node, "Nope", 1))

    def test_coder_prompt_teaches_current_names(self):
        for name in ("Subsurface Weight", "Specular IOR Level",
                     "Transmission Weight", "Coat Weight",
                     "Sheen Weight", "Emission Color",
                     "set_input", "principled(material)"):
            self.assertIn(name, A.BLENDER_CODE_SYSTEM)
        self.assertIn("DO NOT EXIST", A.BLENDER_CODE_SYSTEM)


class SelfHealTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="ziggy_heal_case_"))
        os.environ["ZIGGY_PC_HOME"] = str(self.home)
        self.script = self.home / "freeform_test.py"
        self.script.write_text(FAILING_SCRIPT, encoding="utf-8")

    def _brain(self, prompts):
        class BrainStub:
            def llm_code(self, prompt, system=None):
                prompts.append(prompt)
                return FIXED_CODE
        return BrainStub()

    def test_crash_heals_and_renders(self):
        prompts, pill_labels, runs = [], [], []

        def fake_run(cmd, timeout=600):
            runs.append(cmd)
            out = Path(cmd[cmd.index("--out") + 1])
            if len(runs) == 1:
                # Preflight already renamed the crashed line in
                # the runnable copy.
                runnable = (out / "build.py").read_text(
                    encoding="utf-8")
                self.assertIn('inputs["Subsurface Weight"]',
                              runnable)
                return 1, TRACEBACK
            pill_labels.append(STATUS.snapshot()["label"])
            (out / "preview.png").write_bytes(b"png")
            return 0, "Saved: preview.png"

        with mock.patch.object(A, "find_blender",
                               return_value="/fake/blender"), \
                mock.patch.object(A, "_run", fake_run):
            reply = A.blender_build_script(
                self.script, "alien female",
                brain=self._brain(prompts))
        self.assertIn("Built: alien female", reply.text)
        self.assertIn("self-heal fix attempt 1", reply.text)
        self.assertIn("Preflight patched", reply.text)
        self.assertEqual(len(runs), 2)
        # Coder got the traceback and the script.
        self.assertIn("KeyError", prompts[0])
        self.assertIn("Subsurface", prompts[0])
        # Pill named the fix attempt while rebuilding.
        self.assertTrue(any("fix attempt 1" in label
                            for label in pill_labels))
        self.assertEqual(STATUS.snapshot()["state"], "idle")

    def test_heal_exhausts_two_attempts_then_reports(self):
        prompts, runs = [], []

        def fake_run(cmd, timeout=600):
            runs.append(cmd)
            return 1, TRACEBACK

        with mock.patch.object(A, "find_blender",
                               return_value="/fake/blender"), \
                mock.patch.object(A, "_run", fake_run):
            reply = A.blender_build_script(
                self.script, "alien female",
                brain=self._brain(prompts))
        # Initial + 1 heal render; heal 2 returned the identical
        # script, so it is not re-rendered (deterministic crash).
        self.assertEqual(len(runs), 2)
        self.assertEqual(len(prompts), 2)
        self.assertIn("identical script", reply.text)
        self.assertIn("failed (after 2 self-heal attempts)",
                      reply.text)
        self.assertIn("KeyError", reply.text)

    def test_no_coder_no_retry(self):
        runs = []

        def fake_run(cmd, timeout=600):
            runs.append(cmd)
            return 1, TRACEBACK

        with mock.patch.object(A, "find_blender",
                               return_value="/fake/blender"), \
                mock.patch.object(A, "_run", fake_run):
            reply = A.blender_build_script(
                self.script, "alien female", brain=None)
        self.assertEqual(len(runs), 1)
        self.assertIn("Blender build failed.", reply.text)


# Cat's actual crash (2026-12-20, Blender 5.3, v5.3.8):
# bpy.ops.object.shade_wire does not exist; self-heal reported
# only 1 attempt because the coder produced no valid fix and
# the loop broke, dropping the reason.
SHADE_WIRE_SCRIPT = (
    "import bpy\n"
    "bpy.ops.object.select_all(action='SELECT')\n"
    "bpy.ops.object.delete()\n"
    "bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 1.7))\n"
    "bpy.ops.object.shade_wire()\n"
    "bpy.ops.object.shade_smooth()\n"
    "bpy.ops.mesh.shade_flat()\n"
    "bpy.ops.mesh.merge_by_distance()\n"
    "bpy.ops.mesh.triangulate()\n"
    "bpy.ops.material.new()\n"
    "bpy.ops.uv.unwrap()\n")

SHADE_WIRE_TRACEBACK = (
    "Blender quit\n"
    "Traceback (most recent call last):\n"
    '  File "build.py", line 131, in <module>\n'
    "    bpy.ops.object.shade_wire()\n"
    "    ~~~~~~~~~~~~~~~~~~~~~~~~~^^\n"
    'AttributeError: Calling operator '
    '"bpy.ops.object.shade_wire" error, could not be found')


class BannedOperatorTests(unittest.TestCase):
    def test_shade_wire_fixture_patched(self):
        patched, notes = A.preflight_blender_script(
            SHADE_WIRE_SCRIPT)
        self.assertNotIn("bpy.ops.object.shade_wire", patched)
        self.assertIn(
            "shade_wireframe(bpy.context.active_object)", patched)
        self.assertIn(
            "shade_object(bpy.context.active_object, True)",
            patched)
        self.assertIn(
            "shade_object(bpy.context.active_object, False)",
            patched)
        self.assertIn("bpy.ops.mesh.remove_doubles()", patched)
        self.assertIn(
            "bpy.ops.mesh.quads_convert_to_tris()", patched)
        self.assertNotIn("bpy.ops.material.", patched)
        self.assertIn(
            "safe_op(lambda: bpy.ops.uv.unwrap())", patched)
        self.assertTrue(any("shade_wire" in n for n in notes))
        compile(patched, "<blender>", "exec")
        self.assertEqual(A.validate_blender_script(patched), [])
        # Idempotent: second pass changes nothing banned.
        again, _ = A.preflight_blender_script(patched)
        self.assertEqual(again.count("def safe_op"), 1)
        self.assertNotIn("bpy.ops.object.shade_wire", again)

    def test_safe_op_and_shade_helpers(self):
        ns = {}
        exec(A.SET_INPUT_HELPER, ns)

        def boom():
            raise AttributeError("could not be found")

        self.assertIsNone(ns["safe_op"](boom))
        self.assertEqual(ns["safe_op"](lambda x: x + 1, 1), 2)

        class Poly:
            use_smooth = False

        class Mesh:
            polygons = [Poly(), Poly()]

        class Obj:
            data = Mesh()
            display_type = "TEXTURED"

        obj = Obj()
        self.assertTrue(ns["shade_object"](obj, True))
        self.assertTrue(all(p.use_smooth
                            for p in obj.data.polygons))
        self.assertTrue(ns["shade_wireframe"](obj))
        self.assertEqual(obj.display_type, "WIRE")
        self.assertFalse(ns["shade_object"](None))
        self.assertFalse(ns["shade_wireframe"](None))

    def test_prompt_bans_operators(self):
        for name in ("bpy.ops.object.shade_wire",
                     "bpy.ops.mesh.shade_smooth",
                     "bpy.ops.material.*", "shade_object(obj, True)",
                     "shade_wireframe(obj)", "safe_op("):
            self.assertIn(name, A.BLENDER_CODE_SYSTEM)

    def test_banned_symbols_from_log(self):
        self.assertEqual(
            A._banned_symbols_from_log(SHADE_WIRE_TRACEBACK),
            ["bpy.ops.object.shade_wire"])


class HealRetryTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="ziggy_heal2_"))
        os.environ["ZIGGY_PC_HOME"] = str(self.home)
        self.script = self.home / "freeform_test.py"
        self.script.write_text(SHADE_WIRE_SCRIPT,
                               encoding="utf-8")

    def test_coder_failure_uses_second_attempt(self):
        prompts, runs = [], []

        class FlakyBrain:
            def llm_code(self, prompt, system=None):
                prompts.append(prompt)
                if len(prompts) == 1:
                    raise TimeoutError("coder timed out")
                return FIXED_CODE

        def fake_run(cmd, timeout=600):
            runs.append(cmd)
            out = Path(cmd[cmd.index("--out") + 1])
            if len(runs) == 1:
                # Preflight already removed shade_wire.
                runnable = (out / "build.py").read_text(
                    encoding="utf-8")
                self.assertNotIn(
                    "bpy.ops.object.shade_wire", runnable)
                return 1, SHADE_WIRE_TRACEBACK
            (out / "preview.png").write_bytes(b"png")
            return 0, "Saved: preview.png"

        with mock.patch.object(A, "find_blender",
                               return_value="/fake/blender"), \
                mock.patch.object(A, "_run", fake_run):
            reply = A.blender_build_script(
                self.script, "alien female", brain=FlakyBrain())
        self.assertIn("Built: alien female", reply.text)
        self.assertIn("fix attempt 2 rendered clean", reply.text)
        self.assertIn("coder error: coder timed out", reply.text)
        self.assertEqual(len(prompts), 2)
        # Banned symbol + prior failure fed to attempt 2.
        self.assertIn("BANNED", prompts[1])
        self.assertIn("bpy.ops.object.shade_wire", prompts[1])
        self.assertIn("previous fix attempt failed", prompts[1])

    def test_coder_fails_twice_reasons_in_reply(self):
        class DeadBrain:
            def llm_code(self, prompt, system=None):
                return ""

        def fake_run(cmd, timeout=600):
            return 1, SHADE_WIRE_TRACEBACK

        with mock.patch.object(A, "find_blender",
                               return_value="/fake/blender"), \
                mock.patch.object(A, "_run", fake_run):
            reply = A.blender_build_script(
                self.script, "alien female", brain=DeadBrain())
        self.assertIn("failed (after 2 self-heal attempts)",
                      reply.text)
        self.assertIn("Self-heal attempt 1: coder returned "
                      "an empty reply", reply.text)
        self.assertIn("Self-heal attempt 2:", reply.text)
        self.assertIn("shade_wire", reply.text)


if __name__ == "__main__":
    unittest.main()
