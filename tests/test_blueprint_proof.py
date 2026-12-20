import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ZIGGY_PC_HOME",
                      tempfile.mkdtemp(prefix="ziggy_proof_"))

from ziggy_pc import agent as A  # noqa: E402
from ziggy_pc import proof  # noqa: E402
from ziggy_pc.agent import Brain, Memory  # noqa: E402

BLUEPRINT_SEEN = (
    "A 3D CHARACTER BLUEPRINT. Project: Alien Female – High "
    "Fidelity Realistic Character. Built in Blender. Front, "
    "side and back wireframe views, cranial ridge, pointed "
    "ears, large green-gold eyes, blue-gray skin, dark "
    "metallic sci-fi armor. Texture maps and topology shown.")
SPEC_ANSWER = (
    "SUBJECT: Alien Female character\n"
    "FEATURES: cranial ridge, pointed ears, large green-gold "
    "eyes, elongated cranium\n"
    "COLORS: blue-gray skin, dark metallic armor\n"
    "MATERIALS: metallic armor, smooth skin\n"
    "POSE: standing front-facing")
GOOD_CODE = ("```python\nimport bpy\n"
             "bpy.ops.object.select_all(action='SELECT')\n"
             "bpy.ops.object.delete()\n"
             "bpy.ops.mesh.primitive_uv_sphere_add(location=(0,0,1.7))\n"
             "```")


def fresh_brain(name):
    home = Path(tempfile.mkdtemp(prefix="ziggy_proof_case_"))
    os.environ["ZIGGY_PC_HOME"] = str(home)
    brain = Brain(Memory(home / f"{name}.json"))
    return brain, home


class SpecParsingTests(unittest.TestCase):
    def test_parse_spec_subject_locked(self):
        spec = proof.parse_spec(SPEC_ANSWER, BLUEPRINT_SEEN)
        self.assertEqual(spec["subject"], "Alien Female character")
        self.assertIn("cranial ridge", spec["features"])
        self.assertIn("blue-gray", spec["colors"])

    def test_parse_spec_fallback_never_station(self):
        spec = proof.parse_spec("", BLUEPRINT_SEEN)
        self.assertIn("Alien Female", spec["subject"])
        self.assertNotIn("station", spec["subject"].lower())

    def test_intents(self):
        self.assertTrue(proof.is_blueprint_build_intent(
            "follow these blueprints exactly"))
        self.assertTrue(proof.is_progress_intent("show progress"))
        self.assertTrue(proof.is_preview_intent("pull up preview"))
        self.assertFalse(proof.is_blueprint_build_intent(
            "what is this image"))


class GuardTests(unittest.TestCase):
    def test_bracket_stage_direction_stripped(self):
        text = ("[Blender preview window opens, showing a hub.] "
                "Her eyes are glowing.")
        out = proof.strip_stage_directions(text)
        self.assertNotIn("[", out)
        self.assertIn("eyes", out)

    def test_unbacked_claim_rewritten(self):
        out = proof.guard_claims(
            "I built the alien and rendered her. Looks great.",
            recent=set())
        self.assertIn("haven't actually built", out)
        self.assertNotIn("I built the alien", out)

    def test_backed_claim_kept(self):
        out = proof.guard_claims(
            "I built the alien.", recent={"blender_freeform"})
        self.assertEqual(out, "I built the alien.")

    def test_fake_progress_rewritten(self):
        out = proof.guard_claims(
            "Blender's rendering the station hub now.",
            recent=set(), job_running=False)
        self.assertIn("nothing is rendering", out)


class BlueprintRoutingTests(unittest.TestCase):
    def test_attach_blueprint_short_reply_then_build(self):
        brain, home = fresh_brain("bp")
        img = home / "blueprint.png"
        img.write_bytes(b"\x89PNG fake")
        prompts = []

        def fake_vision(path, question, model, endpoint):
            prompts.append(question)
            if "Extract a build spec" in question:
                return SPEC_ANSWER
            return BLUEPRINT_SEEN

        coder_prompts = []

        def fake_coder(prompt, system=None):
            coder_prompts.append(prompt)
            return GOOD_CODE

        brain.llm_code = fake_coder
        with mock.patch.object(A, "vision_ask", fake_vision):
            reply = brain.attach(str(img))
            self.assertIn("Blueprint received", reply.text)
            self.assertIn("Nothing is building yet", reply.text)
            self.assertLess(len(reply.text), 900)
            reply = brain.handle("follow these blueprints exactly")
        self.assertTrue(reply.confirm)
        self.assertEqual(reply.action["kind"], "blender_freeform")
        self.assertEqual(reply.action["subject"],
                         "Alien Female character")
        self.assertIn("Spec locked", reply.text)
        self.assertIn("Blender hasn't run yet", reply.text)
        # Subject lock reached the coder; no station drift.
        self.assertIn("SUBJECT LOCK", coder_prompts[0])
        self.assertIn("do NOT build a station", coder_prompts[0])
        self.assertIn("cranial ridge", coder_prompts[0])
        script = Path(reply.action["target"])
        self.assertTrue(script.exists())
        # Progress reports the real job state.
        progress = brain.handle("show progress")
        self.assertIn("script_written", progress.text)
        self.assertIn("Blender has NOT run yet", progress.text)
        # Activity log has the file write with artifact.
        activity = brain.handle("what did you actually do")
        self.assertIn("file_write", activity.text)
        self.assertIn(str(script), activity.text)

    def test_build_without_image_is_honest(self):
        brain, _home = fresh_brain("noimg")
        brain.llm_code = lambda prompt, system=None: GOOD_CODE
        reply = brain.handle("follow these blueprints exactly")
        self.assertIn("don't have a blueprint image", reply.text)
        self.assertIn("nothing has started", reply.text)
        self.assertIsNone(reply.action)

    def test_preview_honesty_and_real_file(self):
        brain, home = fresh_brain("prev")
        reply = brain.handle("pull up preview")
        self.assertIn("No render exists yet", reply.text)
        self.assertIsNone(reply.preview)
        builds = home / "blender_builds" / "freeform_x"
        builds.mkdir(parents=True)
        (builds / "preview.png").write_bytes(b"png-bytes")
        reply = brain.handle("pull up preview")
        self.assertEqual(reply.preview,
                         str(builds / "preview.png"))
        self.assertIn("Newest real render", reply.text)

    def test_progress_no_job_honest(self):
        brain, _home = fresh_brain("prog")
        reply = brain.handle("show progress")
        self.assertIn("No build job exists", reply.text)
        self.assertIn("nothing is building", reply.text)

    def test_free_chat_hallucination_guarded(self):
        brain, _home = fresh_brain("hallu")
        brain.llm = lambda prompt, **kw: (
            "Blender's spinning up the station blueprint. "
            "[Blender preview window opens, showing the hub.] "
            "I rendered her already.")
        reply = brain.handle("follow these blueprints exactly")
        # No image attached: routed honestly, never free chat.
        self.assertIn("nothing has started", reply.text)
        reply = brain.handle("how is she looking")
        self.assertNotIn("[Blender", reply.text)
        self.assertNotIn("station blueprint", reply.text)
        self.assertIn("nothing is rendering", reply.text)


class ProveItTests(unittest.TestCase):
    def test_prove_it_artifacts(self):
        brain, home = fresh_brain("prove")
        with mock.patch.object(A, "find_blender",
                               return_value=None):
            reply = brain.handle("prove it")
        self.assertIn("✅ file write/read", reply.text)
        self.assertIn("⏭ Blender render", reply.text)
        self.assertIn("memory recall round-trip", reply.text)
        proof_dirs = list((home / "proof").glob("*"))
        self.assertEqual(len(proof_dirs), 1)
        self.assertTrue((proof_dirs[0] / "proof.txt").exists())
        self.assertEqual(reply.action["target"],
                         str(proof_dirs[0]))
        activity = brain.handle("activity")
        self.assertIn("proof_file", activity.text)
        self.assertIn("proof_memory", activity.text)
        # Memory note was removed after the round-trip.
        self.assertFalse(any("proof token" in n["text"]
                             for n in brain.memory.notes))

    def test_execute_action_logs_activity(self):
        brain, home = fresh_brain("exec")
        result = A.execute_action(
            {"kind": "git_clone", "target": "owner/repo",
             "label": "clone owner/repo"},
            brain.memory, brain=brain)
        # git may or may not exist on the test box; either way
        # the attempt is logged with its kind.
        self.assertIsNotNone(result)
        entries = brain.activity.entries(5)
        self.assertTrue(any(e["action"] == "git_clone"
                            for e in entries))


if __name__ == "__main__":
    unittest.main()
