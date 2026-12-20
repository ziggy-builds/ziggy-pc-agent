"""Memvid long-term memory (v4.12.0): stub memvid_sdk, no network.

Covers indexing/migration (existing embeddings reused, missing
re-embedded, journal label), hybrid recall, cosine fallback on
error/absent SDK, forget-rebuild, 50 MB cap warning, install
confirm honesty, and the venv worker protocol.
"""
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ZIGGY_PC_HOME",
                      tempfile.mkdtemp(prefix="ziggy_memvid_test_"))

from ziggy_pc import agent as A  # noqa: E402
from ziggy_pc.agent import Brain, Memory, data_dir  # noqa: E402
from ziggy_pc.memvid_memory import (  # noqa: E402
    CAP_BYTES, EMBEDDING_IDENTITY, MemvidIndex, cap_warning,
    journal_docs)

STUB_SDK = '''
import json, math, os

SIZE_OVERRIDE = [0]
CALLS = []

def _store(path):
    return path + ".stub.json"

class _MV:
    def __init__(self, path, create=False):
        self.path = path
        if create or not os.path.exists(_store(path)):
            self.frames = []
            self._save()
        else:
            self.frames = json.loads(open(_store(path)).read())
    def _save(self):
        with open(_store(self.path), "w") as fh:
            json.dump(self.frames, fh)
        with open(self.path, "wb") as fh:
            fh.write(b"stub-mv2")
    def put(self, title="", label="", text="", metadata=None,
            tags=None, **kw):
        return self.put_many([{"title": title, "label": label,
                               "text": text, "metadata": metadata,
                               "tags": tags}])[0]
    def put_many(self, docs, embeddings=None,
                 embedding_identity=None):
        CALLS.append({"docs": docs, "embeddings": embeddings,
                      "embedding_identity": embedding_identity})
        ids = []
        for i, doc in enumerate(docs):
            frame = dict(doc)
            frame["embedding"] = (embeddings[i]
                                  if embeddings else None)
            self.frames.append(frame)
            ids.append(len(self.frames) - 1)
        self._save()
        return ids
    def find(self, query, k=5, mode="lex", query_embedding=None):
        CALLS.append({"find": query, "mode": mode,
                      "query_embedding": query_embedding})
        words = set(query.lower().split())
        hits = []
        for frame in self.frames:
            lex = len(words & set(frame["text"].lower().split()))
            sem = 0.0
            if query_embedding and frame.get("embedding"):
                a, b = query_embedding, frame["embedding"]
                dot = sum(x * y for x, y in zip(a, b))
                norm = (math.sqrt(sum(x * x for x in a))
                        * math.sqrt(sum(y * y for y in b)))
                sem = dot / norm if norm else 0.0
            score = lex + (2 * sem if mode in ("sem", "auto") else 0)
            if score > 0:
                hits.append({"title": frame["title"],
                             "label": frame["label"],
                             "snippet": frame["text"],
                             "score": score})
        hits.sort(key=lambda h: -h["score"])
        return {"hits": hits[:k]}
    def timeline(self, limit=20):
        return [{"title": f["title"], "label": f["label"]}
                for f in self.frames[-limit:]]
    def stats(self):
        size = SIZE_OVERRIDE[0] or os.path.getsize(self.path)
        return {"frame_count": len(self.frames),
                "size_bytes": size}
    def seal(self):
        self._save()

def create(path, enable_vec=False, enable_lex=False):
    return _MV(path, create=True)

def use(kind, path, mode="auto", read_only=False, **kw):
    return _MV(path, create=not os.path.exists(_store(path)))
'''


def make_stub_sdk():
    namespace = {}
    exec(STUB_SDK, namespace)
    return SimpleNamespace(**namespace)


def embedder_for(mapping, calls=None):
    def embed(text):
        if calls is not None:
            calls.append(text)
        for key, vec in mapping.items():
            if key in text.lower():
                return list(vec)
        return [0.0, 0.0, 1.0]
    return embed


class MemvidIndexTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="memvid_idx_"))
        self.journal = self.base / "journal"
        self.journal.mkdir()
        self.sdk = make_stub_sdk()

    def test_migration_reuses_embeddings_reembeds_missing_journal(self):
        (self.journal / "2026-12-19.md").write_text(
            "- 09:15 Built the raptor nest\n- 10:00 Shipped v4.11\n")
        calls = []
        embed = embedder_for({"ocean": [1.0, 0.0, 0.0]}, calls)
        notes = [
            {"text": "the raptor game ships Friday",
             "at": "2026-12-18T09:00:00", "embedding": [0.0, 1.0, 0.0]},
            {"text": "ocean biome is next", "at": "2026-12-18T10:00:00"},
        ]
        index = MemvidIndex(self.base, embedder=embed, sdk=self.sdk)
        result = index.rebuild(notes, self.journal)
        self.assertEqual(result["notes"], 2)
        self.assertEqual(result["journal"], 2)
        self.assertEqual(result["reembedded"], 1)
        # Written back into the note (caller persists memory.json).
        self.assertEqual(notes[1]["embedding"], [1.0, 0.0, 0.0])
        # Existing embedding was NOT re-embedded.
        self.assertNotIn("the raptor game ships Friday", calls)
        puts = [c for c in self.sdk.CALLS if "docs" in c]
        embedded = [c for c in puts if c["embeddings"]]
        self.assertTrue(embedded)
        for call in embedded:
            self.assertEqual(call["embedding_identity"],
                             EMBEDDING_IDENTITY)
            self.assertEqual(
                EMBEDDING_IDENTITY["model"], "nomic-embed-text")
        labels = [d["label"] for c in puts for d in c["docs"]]
        self.assertEqual(labels.count("note"), 2)
        self.assertEqual(labels.count("journal"), 2)
        self.assertTrue((self.base / "memory.mv2").exists())
        self.assertTrue((self.base / "memory.mv2.state.json").exists())

    def test_hybrid_find_merges_sem_and_lex(self):
        notes = [{"text": "the raptor game ships Friday",
                  "at": "2026-12-18T09:00:00",
                  "embedding": [0.0, 1.0, 0.0]}]
        index = MemvidIndex(self.base, sdk=self.sdk)
        index.rebuild(notes, self.journal)
        hits = index.find("dinosaur launch", query_embedding=[0, 1, 0])
        self.assertEqual(hits[0]["text"],
                         "the raptor game ships Friday")
        finds = [c for c in self.sdk.CALLS if "find" in c]
        # SDK auto+vector is sem-only, so hybrid = sem + lex merged.
        self.assertEqual([f["mode"] for f in finds[-2:]],
                         ["sem", "lex"])
        self.assertEqual(finds[-2]["query_embedding"], [0, 1, 0])
        index.find("raptor")  # no vector -> lexical
        finds = [c for c in self.sdk.CALLS if "find" in c]
        self.assertEqual(finds[-1]["mode"], "lex")

    def test_timeline_and_stats(self):
        notes = [{"text": "note one", "at": "2026-12-18T09:00:00"}]
        index = MemvidIndex(self.base, sdk=self.sdk)
        index.rebuild(notes, self.journal)
        self.assertEqual(index.timeline(limit=5)[0]["label"], "note")
        stats = index.stats()
        self.assertEqual(stats["frame_count"], 1)
        self.assertEqual(stats["cap_bytes"], CAP_BYTES)
        self.assertIsNone(stats["warning"])

    def test_cap_warning_thresholds(self):
        self.assertIsNone(cap_warning(1024))
        self.assertIn("50 MB", cap_warning(int(CAP_BYTES * 0.85)))
        over = cap_warning(CAP_BYTES + 1)
        self.assertIn("year shards", over)
        self.assertIn("memory.json", over)

    def test_status_warns_near_cap(self):
        notes = [{"text": "note one", "at": "2026-12-18T09:00:00"}]
        index = MemvidIndex(self.base, sdk=self.sdk)
        index.rebuild(notes, self.journal)
        self.sdk.SIZE_OVERRIDE[0] = int(CAP_BYTES * 0.9)
        status = index.status(1)
        self.assertIn("memvid-sdk 2.0.160", status)
        self.assertIn("45.00 MB of the 50 MB free cap", status)
        self.assertIn("⚠", status)

    def test_absent_sdk(self):
        index = MemvidIndex(self.base, sdk=False)
        self.assertFalse(index.available())
        self.assertEqual(index.engine, "json+cosine fallback")
        self.assertIn("not installed", index.status(3))
        with self.assertRaises(RuntimeError):
            index.rebuild([], self.journal)
        with self.assertRaises(RuntimeError):
            index.find("anything")

    def test_journal_docs_parsing(self):
        (self.journal / "2026-12-20.md").write_text(
            "- 08:30 Coffee\n\nplain line\n")
        docs = journal_docs(self.journal)
        self.assertEqual([d["text"] for d in docs],
                         ["Coffee", "plain line"])
        self.assertTrue(all(d["label"] == "journal" for d in docs))
        self.assertEqual(docs[0]["metadata"]["time"], "08:30")


class BrainMemvidTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="memvid_brain_"))
        self.sdk = make_stub_sdk()
        self.embed = embedder_for({"raptor": [0.0, 1.0, 0.0],
                                   "dinosaur": [0.0, 1.0, 0.0]})
        self.index = MemvidIndex(self.base, tools_base=self.base,
                                  sdk=self.sdk)
        self.brain = Brain(Memory(self.base / "memory.json"),
                           embedder=self.embed, memvid=self.index)

    def test_remember_indexes_and_recall_hybrid(self):
        reply = self.brain.handle(
            "remember that the raptor game ships Friday")
        self.assertIn("Saved to my memory", reply.text)
        self.assertTrue((self.base / "memory.mv2").exists())
        # Semantic query: no shared words, vector carries it.
        reply = self.brain.handle("recall dinosaur launch")
        self.assertIn("raptor game ships Friday", reply.text)
        # memory.json still holds the note (source of truth).
        saved = json.loads((self.base / "memory.json").read_text())
        self.assertEqual(saved["notes"][0]["text"],
                         "the raptor game ships Friday")

    def test_recall_falls_back_when_memvid_errors(self):
        self.brain.handle("remember that the raptor game ships Friday")

        def boom(*a, **kw):
            raise RuntimeError("mv2 exploded")
        self.index.find = boom
        reply = self.brain.handle("recall raptor")
        self.assertIn("raptor game ships Friday", reply.text)

    def test_forget_rebuilds_index(self):
        self.brain.handle("remember that secret raptor plans")
        self.assertIn("secret raptor",
                      self.brain.handle("recall raptor").text)
        self.assertEqual(
            self.brain.handle("forget everything").text,
            "Memory cleared — notes and session log purged.")
        reply = self.brain.handle("recall raptor plans")
        self.assertNotIn("secret raptor plans", reply.text)
        frames = json.loads(
            (self.base / "memory.mv2.stub.json").read_text())
        self.assertFalse(any("secret" in f["text"] for f in frames))

    def test_commands_status_rebuild_install_confirm(self):
        self.brain.handle("remember that the raptor game ships Friday")
        status = self.brain.handle("memory status").text
        self.assertIn("Memory engine: memvid-sdk 2.0.160", status)
        self.assertIn("source of truth", status)
        rebuilt = self.brain.handle("rebuild memory index").text
        self.assertIn("Memory index rebuilt: 1 notes", rebuilt)
        confirm = self.brain.handle("install memvid")
        self.assertTrue(confirm.confirm)
        self.assertEqual(confirm.action["kind"], "install_memvid")
        for honest in ("closed", "7.5 MB", "50 MB", "offline",
                       "no API key", "source of truth"):
            self.assertIn(honest, confirm.text)

    def test_absent_sdk_brain_still_recalls(self):
        brain = Brain(Memory(self.base / "m2.json"),
                      embedder=self.embed,
                      memvid=MemvidIndex(self.base, sdk=False))
        brain.handle("remember that the raptor game ships Friday")
        self.assertIn("raptor game",
                      brain.handle("recall raptor").text)
        self.assertIn("not installed",
                      brain.handle("memory status").text)
        self.assertIn("isn't installed yet",
                      brain.handle("rebuild memory index").text)

    def test_install_action_indexes_existing_notes(self):
        memory = Memory(self.base / "memory.json")
        memory.notes = [{"text": "raptor note",
                         "at": "2026-12-18T09:00:00",
                         "embedding": [0.0, 1.0, 0.0]}]
        memory.save()
        orig_venv, orig_index = A.install_memvid_venv, A.MemvidIndex
        A.install_memvid_venv = lambda base, find_uv: Path("py")
        sdk = self.sdk
        A.MemvidIndex = lambda base, tools_base=None, embedder=None: \
            MemvidIndex(base, tools_base=tools_base,
                        embedder=embedder, sdk=sdk)
        try:
            reply = A.execute_action(
                {"kind": "install_memvid"}, memory,
                embedder=self.embed)
        finally:
            A.install_memvid_venv, A.MemvidIndex = orig_venv, orig_index
        self.assertEqual(reply.mood, "happy")
        self.assertIn("Long-term memory ready: indexed 1 notes",
                      reply.text)
        self.assertIn("50 MB free cap", reply.text)

    def test_version(self):
        self.assertEqual(A.VERSION, "5.1.0")


class WorkerProtocolTests(unittest.TestCase):
    def test_server_roundtrip_with_stub_sdk(self):
        root = Path(tempfile.mkdtemp(prefix="memvid_worker_"))
        (root / "memvid_sdk.py").write_text(STUB_SDK)
        server = (Path(__file__).resolve().parent.parent
                  / "ziggy_pc" / "memvid_server.py")
        env = dict(os.environ, PYTHONPATH=str(root))
        proc = subprocess.Popen(
            [sys.executable, "-u", str(server), str(root / "m.mv2")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=env)
        try:
            ready = json.loads(proc.stdout.readline())
            self.assertTrue(ready["ready"], ready)

            def call(payload):
                proc.stdin.write(json.dumps(payload) + "\n")
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())

            reply = call({"op": "put_many",
                          "docs": [{"title": "Raptor", "label": "note",
                                    "text": "raptor ships Friday"}],
                          "embeddings": [[0.0, 1.0, 0.0]],
                          "embedding_identity": EMBEDDING_IDENTITY})
            self.assertTrue(reply["ok"], reply)
            reply = call({"op": "find", "query": "dinosaur",
                          "k": 4, "mode": "sem",
                          "query_embedding": [0.0, 1.0, 0.0]})
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(reply["result"]["hits"][0]["snippet"],
                             "raptor ships Friday")
            reply = call({"op": "stats"})
            self.assertEqual(reply["result"]["frame_count"], 1)
            reply = call({"op": "seal"})
            self.assertTrue(reply["ok"], reply)
            # Reopens after seal.
            reply = call({"op": "timeline", "limit": 5})
            self.assertTrue(reply["ok"], reply)
            proc.stdin.write('{"op": "quit"}\n')
            proc.stdin.flush()
            self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            if proc.poll() is None:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
