"""Memvid long-term memory index (v4.12.0) — optional derived layer.

`memory.json` stays the source of truth. `memory.mv2` (next to it, in
the data dir) is a rebuildable search index over the notes plus the
journal, powered by memvid-sdk 2.0.160 when Cat installs it
("install memvid"). Without the SDK — or on any error from it — recall
falls back to the old cosine/keyword scan over the JSON, unchanged.

Why BYO embeddings: memvid's local embedding models are unavailable
on Windows (ONNX runtime limits) and the cloud providers need API
keys. Nova already embeds notes locally with Ollama
`nomic-embed-text` (768-d), so those vectors are handed to memvid
via `put_many(embeddings=..., embedding_identity=...)` and queries
via `find(..., query_embedding=..., mode="auto")` (hybrid BM25 +
vector). `MEMVID_OFFLINE=1` is always set: no network, no API key.

Why a worker process: the SDK is a compiled wheel and Nova's main
Python (3.15 on Cat's PC) is not where it lives. Following the voice
pattern, it installs into its own venv (`tools/memvid/venv`, Python
3.11 via uv) and `memvid_server.py` runs there speaking JSON lines.
If the SDK happens to be importable in-process (tests, a manual
install), that path is used directly instead.

Honest limits: the memvid core is Apache-2.0 but the Python bindings
ship closed (compiled wheel, ~7.5 MB on Windows), and the free tier
caps each `.mv2` file at 50 MB without a `MEMVID_API_KEY` — we never
set one. At ~80% of the cap Nova warns; past it the fix is year
shards (`memory-2026.mv2`, `memory-2027.mv2`, …), one index per
year, rebuilt from the JSON + journal of that year. The JSON itself
has no cap either way.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

MEMVID_VERSION = "2.0.160"
MEMVID_PACKAGE = f"memvid-sdk=={MEMVID_VERSION}"
INDEX_NAME = "memory.mv2"
STATE_NAME = "memory.mv2.state.json"
# memvid-sdk 2.0.160 wants a mapping here, not a string.
EMBEDDING_IDENTITY = {"provider": "ollama",
                      "model": "nomic-embed-text",
                      "dimension": 768, "normalized": None}
EMBEDDING_LABEL = "ollama:nomic-embed-text:768"
EMBEDDING_DIM = 768
CAP_BYTES = 50 * 1024 * 1024          # free-tier cap per .mv2 file
WARN_FRACTION = 0.8                   # warn from 40 MB up


def memvid_root(base: Path) -> Path:
    return Path(base) / "tools" / "memvid"


def memvid_venv_python(base: Path) -> Path:
    return memvid_root(base) / "venv" / "Scripts" / "python.exe"


def cap_warning(size_bytes: int | None) -> str | None:
    """Plain-words warning as the index nears the 50 MB free cap."""
    if not size_bytes:
        return None
    mb = size_bytes / (1024 * 1024)
    if size_bytes >= CAP_BYTES:
        return (f"⚠ Memory index is {mb:.1f} MB — at/over memvid's "
                "50 MB free cap per file (no API key, by design). "
                "Time for year shards: memory-YYYY.mv2, one index "
                "per year, rebuilt from memory.json + that year's "
                "journal. Your notes in memory.json are safe either "
                "way; recall falls back to scanning them.")
    if size_bytes >= CAP_BYTES * WARN_FRACTION:
        return (f"⚠ Memory index is {mb:.1f} MB of memvid's 50 MB "
                "free cap per file. When it fills, the fix is year "
                "shards (memory-YYYY.mv2). memory.json stays the "
                "source of truth and has no cap.")
    return None


def notes_hash(notes: list) -> str:
    """Hash of note texts+times; detects JSON edits behind our back."""
    h = hashlib.sha256()
    for note in notes:
        h.update(str(note.get("at", "")).encode("utf-8"))
        h.update(b"\0")
        h.update(str(note.get("text", "")).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def note_doc(entry: dict) -> dict:
    text = str(entry.get("text", "")).strip()
    return {"title": text[:60] or "Note", "label": "note",
            "text": text, "tags": ["note"],
            "metadata": {"at": str(entry.get("at", "")),
                         "source": "memory.json"}}


def journal_docs(journal_dir: Path) -> list[dict]:
    """One doc per journal line, label 'journal', oldest first."""
    docs = []
    try:
        files = sorted(Path(journal_dir).glob("*.md"))
    except Exception:
        return docs
    for day_file in files:
        date = day_file.stem
        try:
            lines = day_file.read_text(encoding="utf-8",
                                       errors="ignore").splitlines()
        except Exception:
            continue
        for line in lines:
            line = line.strip()
            if not line:
                continue
            stamp, event = "", line.lstrip("- ").strip()
            if line.startswith("- ") and len(line) > 8 \
                    and line[4] == ":":
                stamp, event = line[2:7], line[8:].strip()
            # "Remembered: …" lines duplicate the note itself (already
            # indexed as a note) and would resurface it after
            # "forget everything" — never ingest them.
            if not event or event.startswith("Remembered: "):
                continue
            docs.append({"title": f"Journal {date}",
                         "label": "journal", "text": event,
                         "tags": ["journal"],
                         "metadata": {"date": date, "time": stamp,
                                      "source": "journal"}})
    return docs


def _field(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _normalize_hits(results) -> list[dict]:
    # Real SDK returns a FindResult of Hit dataclasses; the worker
    # and stubs return plain dicts. Handle both.
    raw = _field(results, "hits") or _field(results, "results")
    if raw is None and isinstance(results, (list, tuple)):
        raw = list(results)
    hits = []
    for hit in raw or []:
        if isinstance(hit, (dict,)) or hasattr(hit, "snippet") \
                or hasattr(hit, "title"):
            labels = _field(hit, "labels") or []
            text = (_field(hit, "snippet") or _field(hit, "text")
                    or _field(hit, "title") or "")
            hits.append({"text": str(text).strip(),
                         "title": str(_field(hit, "title") or ""),
                         "label": str(_field(hit, "label")
                                      or (labels[0] if labels else "")),
                         "score": _field(hit, "score")})
        elif hit:
            hits.append({"text": str(hit).strip(), "title": "",
                         "label": "", "score": None})
    return [h for h in hits if h["text"]]


def _normalize_stats(stats, path: Path) -> dict:
    size = _field(stats, "size_bytes") or _field(stats, "size")
    if not size:
        try:
            size = path.stat().st_size
        except Exception:
            size = 0
    frames = (_field(stats, "frame_count")
              or _field(stats, "documents")
              or _field(stats, "count") or 0)
    return {"frame_count": int(frames), "size_bytes": int(size),
            "cap_bytes": CAP_BYTES,
            "cap_fraction": (int(size) / CAP_BYTES) if size else 0.0,
            "warning": cap_warning(int(size))}


class _SdkBackend:
    """In-process memvid_sdk (tests / manual install in main Python)."""

    engine = f"memvid-sdk {MEMVID_VERSION} (in-process)"

    def __init__(self, sdk, path: Path):
        self.sdk = sdk
        self.path = Path(path)
        self._mv = None

    def _open(self):
        if self._mv is not None:
            return self._mv
        os.environ.setdefault("MEMVID_OFFLINE", "1")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                self._mv = self.sdk.use(
                    "basic", str(self.path), mode="auto",
                    enable_vec=True, enable_lex=True)
            except TypeError:
                self._mv = self.sdk.use(str(self.path))
        else:
            try:
                self._mv = self.sdk.create(str(self.path),
                                           enable_vec=True,
                                           enable_lex=True)
            except TypeError:
                self._mv = self.sdk.create(str(self.path))
        return self._mv

    def put_many(self, docs, embeddings=None):
        mv = self._open()
        if embeddings:
            try:
                return mv.put_many(
                    docs, embeddings=embeddings,
                    embedding_identity=EMBEDDING_IDENTITY)
            except (TypeError, AttributeError, ValueError):
                return mv.put_many(docs, embeddings=embeddings)
        return mv.put_many(docs)

    def find(self, query, k=4, mode="auto", query_embedding=None):
        mv = self._open()
        attempts = [
            {"k": k, "mode": mode, "query_embedding": query_embedding},
            {"k": k, "mode": mode},
            {"k": k},
            {},
        ]
        last = None
        for kwargs in attempts:
            kwargs = {a: b for a, b in kwargs.items() if b is not None}
            try:
                return _normalize_hits(mv.find(query, **kwargs))
            except TypeError as exc:
                last = exc
        raise last  # type: ignore[misc]

    def timeline(self, limit=20):
        mv = self._open()
        try:
            entries = mv.timeline(limit=limit)
        except TypeError:
            entries = mv.timeline()
        if isinstance(entries, dict):
            entries = entries.get("entries") or entries.get("hits") or []
        out = []
        for entry in entries or []:
            if isinstance(entry, dict):
                out.append(entry)
            else:
                out.append({
                    "frame_id": _field(entry, "frame_id"),
                    "timestamp": _field(entry, "timestamp"),
                    "preview": _field(entry, "preview")
                    or _field(entry, "title") or "",
                    "label": _field(entry, "label") or ""})
        return out

    def stats(self):
        return _normalize_stats(self._open().stats(), self.path)

    def seal(self):
        if self._mv is not None:
            try:
                self._mv.seal()
            finally:
                self._mv = None

    def close(self):
        self.seal()


class _WorkerBackend:
    """memvid_server.py in the tools/memvid venv (the Windows path)."""

    engine = f"memvid-sdk {MEMVID_VERSION} (venv worker)"

    def __init__(self, venv_python: Path, path: Path,
                 server: Path | None = None):
        self.venv_python = Path(venv_python)
        self.path = Path(path)
        self.server = server or Path(__file__).parent / "memvid_server.py"
        self._proc = None

    def _start(self):
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self.path.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, MEMVID_OFFLINE="1",
                   PYTHONUNBUFFERED="1")
        env.pop("MEMVID_API_KEY", None)  # free tier, offline, by design
        self._proc = subprocess.Popen(
            [str(self.venv_python), "-u", str(self.server),
             str(self.path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ready = self._read_reply()
        if not ready.get("ready"):
            self.close()
            raise RuntimeError(ready.get("error")
                               or "memvid worker did not start")
        return self._proc

    def _read_reply(self) -> dict:
        # Protocol lines only; library chatter is skipped, not fatal.
        while True:
            line = self._proc.stdout.readline()
            if not line:
                raise RuntimeError("memvid worker closed the pipe")
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if isinstance(obj, dict) and ("ok" in obj or "ready" in obj):
                return obj

    def _call(self, op: str, **payload):
        proc = self._start()
        try:
            proc.stdin.write(json.dumps({"op": op, **payload}) + "\n")
            proc.stdin.flush()
            reply = self._read_reply()
        except Exception:
            self.close()
            raise
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error") or f"memvid {op} failed")
        return reply.get("result")

    def put_many(self, docs, embeddings=None):
        return self._call("put_many", docs=docs,
                          embeddings=embeddings,
                          embedding_identity=EMBEDDING_IDENTITY)

    def find(self, query, k=4, mode="auto", query_embedding=None):
        return _normalize_hits(self._call(
            "find", query=query, k=k, mode=mode,
            query_embedding=query_embedding))

    def timeline(self, limit=20):
        return self._call("timeline", limit=limit) or []

    def stats(self):
        return _normalize_stats(self._call("stats"), self.path)

    def seal(self):
        if self._proc is not None and self._proc.poll() is None:
            self._call("seal")

    def close(self):
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.stdin.write('{"op": "quit"}\n')
                proc.stdin.flush()
                proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


class MemvidIndex:
    """Derived .mv2 index over memory.json notes + journal.

    Every public method may raise; callers (Brain) catch and fall
    back to the JSON scan. `available()` is the cheap probe.
    """

    def __init__(self, base_dir: Path, tools_base: Path | None = None,
                 embedder=None, sdk=None, backend=None):
        self.base = Path(base_dir)
        self.tools_base = Path(tools_base) if tools_base else self.base
        self.path = self.base / INDEX_NAME
        self.state_path = self.base / STATE_NAME
        self.embedder = embedder
        self._sdk = sdk            # injected module (tests); False=absent
        self._backend = backend    # injected backend (tests)
        self._resolved = backend is not None
        self.unavailable_reason: str | None = None

    # -- backend resolution -------------------------------------------
    def _resolve(self):
        if self._resolved:
            return self._backend
        self._resolved = True
        if self._sdk is False:
            self.unavailable_reason = "memvid disabled"
            return None
        sdk = self._sdk
        if sdk is None:
            try:
                os.environ.setdefault("MEMVID_OFFLINE", "1")
                sdk = importlib.import_module("memvid_sdk")
            except Exception:
                sdk = None
        if sdk is not None:
            self._backend = _SdkBackend(sdk, self.path)
            return self._backend
        venv_py = memvid_venv_python(self.tools_base)
        if venv_py.exists():
            self._backend = _WorkerBackend(venv_py, self.path)
            return self._backend
        self.unavailable_reason = ("memvid-sdk not installed "
                                   "(say “install memvid”)")
        return None

    def available(self) -> bool:
        try:
            return self._resolve() is not None
        except Exception as exc:
            self.unavailable_reason = str(exc)
            return False

    @property
    def engine(self) -> str:
        backend = self._resolve()
        return backend.engine if backend else "json+cosine fallback"

    def reset(self) -> None:
        """Forget a cached backend/absence (after install/forget)."""
        self.close()
        self._backend = None
        self._resolved = False
        self.unavailable_reason = None

    def close(self) -> None:
        if self._backend is not None:
            try:
                self._backend.close()
            except Exception:
                pass

    # -- state ---------------------------------------------------------
    def _read_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(
                encoding="utf-8"))
        except Exception:
            return {}

    def _write_state(self, notes: list, journal_count: int) -> None:
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps({
                "notes_hash": notes_hash(notes),
                "note_count": len(notes),
                "journal_count": journal_count,
                "embedding_identity": EMBEDDING_LABEL,
                "memvid_version": MEMVID_VERSION,
            }, indent=2), encoding="utf-8")
        except Exception:
            pass

    # -- indexing ------------------------------------------------------
    def _embed(self, text: str):
        if self.embedder is None:
            return None
        try:
            vec = self.embedder(text)
        except Exception:
            return None
        return list(vec) if vec else None

    def _put_docs(self, backend, docs: list, vectors: list) -> None:
        """put_many in two batches: BYO-embedded, then lex-only."""
        embedded = [(d, v) for d, v in zip(docs, vectors) if v]
        plain = [d for d, v in zip(docs, vectors) if not v]
        if embedded:
            backend.put_many([d for d, _ in embedded],
                             embeddings=[v for _, v in embedded])
        if plain:
            backend.put_many(plain)

    def rebuild(self, notes: list, journal_dir: Path) -> dict:
        """Full re-index from the source of truth (migration/repair).

        Existing note embeddings are reused; missing ones are
        re-embedded via Ollama when available and written back into
        the note dicts (caller saves memory.json). Notes/journal
        lines that can't be embedded are still indexed lexically.
        """
        backend = self._resolve()
        if backend is None:
            raise RuntimeError(self.unavailable_reason
                               or "memvid unavailable")
        self.close()
        for stale in (self.path, self.state_path):
            try:
                stale.unlink()
            except Exception:
                pass
        self._backend = None
        self._resolved = False
        backend = self._resolve()
        docs, vectors, reembedded = [], [], 0
        for entry in notes:
            if not str(entry.get("text", "")).strip():
                continue
            vec = entry.get("embedding") or None
            if not vec:
                vec = self._embed(str(entry["text"]))
                if vec:
                    entry["embedding"] = vec
                    reembedded += 1
            docs.append(note_doc(entry))
            vectors.append(list(vec) if vec else None)
        journal = journal_docs(journal_dir)
        for doc in journal:
            docs.append(doc)
            vectors.append(self._embed(doc["text"]))
        if docs:
            self._put_docs(backend, docs, vectors)
        backend.seal()
        self._write_state(notes, len(journal))
        stats = self.stats()
        return {"notes": len(notes), "journal": len(journal),
                "reembedded": reembedded, **stats}

    def ensure_current(self, notes: list, journal_dir: Path) -> bool:
        """Migrate/repair if the index is missing or the JSON moved.

        Returns True when a rebuild happened. Journal lines are
        ingested on rebuild and incrementally via add_journal();
        journal growth alone never triggers a rebuild.
        """
        if not self.available():
            return False
        state = self._read_state()
        if not self.path.exists() \
                or state.get("notes_hash") != notes_hash(notes):
            self.rebuild(notes, journal_dir)
            return True
        return False

    def add_note(self, entry: dict, notes: list) -> dict:
        """Incremental append for 'remember …', then seal."""
        backend = self._resolve()
        if backend is None:
            raise RuntimeError(self.unavailable_reason
                               or "memvid unavailable")
        vec = entry.get("embedding") or self._embed(
            str(entry.get("text", "")))
        if vec and not entry.get("embedding"):
            entry["embedding"] = list(vec)
        self._put_docs(backend, [note_doc(entry)],
                       [list(vec) if vec else None])
        backend.seal()
        state = self._read_state()
        self._write_state(notes, int(state.get("journal_count") or 0))
        return self.stats()

    def add_journal(self, event: str, date: str = "",
                    stamp: str = "") -> None:
        if event.startswith("Remembered: "):
            return  # duplicates the note; see journal_docs()
        backend = self._resolve()
        if backend is None:
            raise RuntimeError(self.unavailable_reason
                               or "memvid unavailable")
        doc = {"title": f"Journal {date}".strip(), "label": "journal",
               "text": event, "tags": ["journal"],
               "metadata": {"date": date, "time": stamp,
                            "source": "journal"}}
        self._put_docs(backend, [doc], [self._embed(event)])
        backend.seal()
        state = self._read_state()
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            state["journal_count"] = int(
                state.get("journal_count") or 0) + 1
            self.state_path.write_text(json.dumps(state, indent=2),
                                       encoding="utf-8")
        except Exception:
            pass

    # -- querying --------------------------------------------------------
    def find(self, query: str, query_embedding=None, k: int = 4) -> list:
        """Hybrid find: sem (BYO query vector) + lex (BM25), merged.

        The SDK's mode="auto" with a query embedding degrades to
        sem-only, so both modes run and their hits merge by
        max-normalized score. Either side failing still returns
        the other; both failing raises for the cosine fallback.
        Without a query vector it's lex only.
        """
        backend = self._resolve()
        if backend is None:
            raise RuntimeError(self.unavailable_reason
                               or "memvid unavailable")
        if not query_embedding:
            return self._clean_hits(
                backend.find(query, k=k, mode="lex"), k)
        merged: dict[str, dict] = {}
        errors = []
        for mode, qvec in (("sem", query_embedding), ("lex", None)):
            try:
                hits = backend.find(query, k=k, mode=mode,
                                    query_embedding=qvec)
            except Exception as exc:
                errors.append(exc)
                continue
            top = max((h["score"] for h in hits
                       if isinstance(h.get("score"), (int, float))),
                      default=0) or 1
            for hit in hits:
                score = hit.get("score")
                if isinstance(score, (int, float)) and score <= 0:
                    continue
                key = hit["text"].lower()
                entry = merged.setdefault(key, {**hit, "score": 0.0})
                entry["score"] += (score / top
                                   if isinstance(score, (int, float))
                                   else 0.5)
        if not merged and errors:
            raise errors[0]
        ranked = sorted(merged.values(),
                        key=lambda h: -h["score"])
        return ranked[:k]

    @staticmethod
    def _clean_hits(hits: list, k: int) -> list:
        seen, out = set(), []
        for hit in hits:
            score = hit.get("score")
            if isinstance(score, (int, float)) and score <= 0:
                continue
            key = hit["text"].lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(hit)
        return out[:k]

    def timeline(self, limit: int = 20) -> list:
        backend = self._resolve()
        if backend is None:
            raise RuntimeError(self.unavailable_reason
                               or "memvid unavailable")
        return backend.timeline(limit=limit)

    def stats(self) -> dict:
        backend = self._resolve()
        if backend is None:
            size = 0
            try:
                size = self.path.stat().st_size
            except Exception:
                pass
            return _normalize_stats({}, self.path) | {"size_bytes": size}
        return backend.stats()

    def status(self, note_count: int) -> str:
        state = self._read_state()
        lines = [f"Memory engine: {self.engine}",
                 f"Notes in memory.json (source of truth): {note_count}"]
        if not self.available():
            lines.append("Memvid index: not installed — recall uses "
                         "the JSON cosine/keyword scan. Say “install "
                         "memvid” for hybrid BM25+vector recall "
                         f"({MEMVID_PACKAGE}, ~7.5 MB Windows wheel, "
                         "own venv, offline, no API key).")
            return "\n".join(lines)
        try:
            stats = self.stats()
        except Exception as exc:
            lines.append(f"Memvid index: installed but erroring ({exc}) "
                         "— recall falls back to the JSON scan. Say "
                         "“rebuild memory index” to repair.")
            return "\n".join(lines)
        mb = stats["size_bytes"] / (1024 * 1024)
        lines.append(
            f"Memvid index: {self.path.name}, "
            f"{stats['frame_count']} frames "
            f"({state.get('note_count', '?')} notes + "
            f"{state.get('journal_count', '?')} journal lines), "
            f"{mb:.2f} MB of the 50 MB free cap "
            f"({stats['cap_fraction']:.0%})")
        lines.append(f"Embeddings: {EMBEDDING_LABEL} "
                     "(Ollama, local — memvid's own local embedder "
                     "is unavailable on Windows)")
        if stats["warning"]:
            lines.append(stats["warning"])
        return "\n".join(lines)


def install_memvid_venv(tools_base: Path, find_uv) -> Path:
    """Create tools/memvid/venv (Python 3.11) + pinned SDK.

    `find_uv(root)` is agent.py's uv locator/downloader, injected to
    avoid a circular import. Returns the venv python. Raises on
    failure; re-running repairs a half-finished install.
    """
    root = memvid_root(tools_base)
    root.mkdir(parents=True, exist_ok=True)
    py = memvid_venv_python(tools_base)
    uv = find_uv(root)
    if not py.exists():
        subprocess.run([str(uv), "venv", "--python", "3.11",
                        str(root / "venv")],
                       check=True, timeout=600)
    env = dict(os.environ, MEMVID_OFFLINE="1")
    subprocess.run([str(uv), "pip", "install", "--python", str(py),
                    MEMVID_PACKAGE],
                   check=True, timeout=900, env=env)
    # Prove it imports and can create/seal a throwaway index offline.
    probe = (
        "import os, tempfile\n"
        "os.environ['MEMVID_OFFLINE'] = '1'\n"
        "import memvid_sdk\n"
        "path = os.path.join(tempfile.mkdtemp(), 'probe.mv2')\n"
        "try:\n"
        "    mv = memvid_sdk.create(path, enable_vec=True,"
        " enable_lex=True)\n"
        "except TypeError:\n"
        "    mv = memvid_sdk.create(path)\n"
        "mv.put(title='probe', label='note', text='memvid probe')\n"
        "hits = mv.find('probe', k=1, mode='lex')\n"
        "assert hits, 'probe find returned nothing'\n"
        "mv.seal()\n"
        "print('memvid-ok')\n")
    result = subprocess.run(
        [str(py), "-c", probe], capture_output=True, text=True,
        timeout=300, env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0 or "memvid-ok" not in result.stdout:
        tail = (result.stderr or result.stdout or "").strip()[-400:]
        raise RuntimeError(f"memvid probe failed: {tail}")
    return py


# Keep sys imported for worker spawn parity on frozen builds.
_ = sys.executable
