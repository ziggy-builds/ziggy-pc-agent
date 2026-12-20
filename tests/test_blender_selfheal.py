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
        self.assertEqual(len(runs), 3)  # initial + 2 heals
        self.assertEqual(len(prompts), 2)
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


if __name__ == "__main__":
    unittest.main()
