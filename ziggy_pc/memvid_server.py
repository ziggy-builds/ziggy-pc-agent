"""Memvid worker: runs in tools/memvid/venv (Python 3.11), not the
main app Python. JSON-lines protocol on stdin/stdout, mirroring the
voice servers: one {"ready": ...} line, then one reply per request
({"ok": true, "result": ...} / {"ok": false, "error": ...}).
Library chatter must never corrupt the protocol, so stdout is
reserved for protocol lines and everything else goes to stderr.

Usage: python -u memvid_server.py <path-to-memory.mv2>

Offline by construction: MEMVID_OFFLINE=1 is set before the SDK is
imported and no API key is ever passed. Embeddings are BYO (Ollama
nomic-embed-text from the main process) because memvid's local
embedding models are unavailable on Windows.
"""
import json
import os
import sys

os.environ["MEMVID_OFFLINE"] = "1"
os.environ.pop("MEMVID_API_KEY", None)

EMBEDDING_IDENTITY = {"provider": "ollama",
                      "model": "nomic-embed-text",
                      "dimension": 768, "normalized": None}


def _open(sdk, path):
    if os.path.exists(path):
        try:
            return sdk.use("basic", path, mode="auto",
                           enable_vec=True, enable_lex=True)
        except TypeError:
            return sdk.use(path)
    try:
        return sdk.create(path, enable_vec=True, enable_lex=True)
    except TypeError:
        return sdk.create(path)


def _put_many(mv, docs, embeddings, identity):
    if embeddings:
        try:
            return mv.put_many(docs, embeddings=embeddings,
                               embedding_identity=identity)
        except (TypeError, AttributeError, ValueError):
            return mv.put_many(docs, embeddings=embeddings)
    return mv.put_many(docs)


def _find(mv, query, k, mode, query_embedding):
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
            return mv.find(query, **kwargs)
        except TypeError as exc:
            last = exc
    raise last


def _jsonable(value):
    # Real SDK returns dataclasses (FindResult/Hit/TimelineEntry).
    import dataclasses
    if dataclasses.is_dataclass(value) \
            and not isinstance(value, type):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    try:
        json.dumps(value)
        return value
    except Exception:
        return str(value)


def main() -> int:
    path = sys.argv[1]
    try:
        import memvid_sdk as sdk
        mv = _open(sdk, path)
    except Exception as exc:
        print(json.dumps({"ready": False,
                          "error": f"{type(exc).__name__}: {exc}"}),
              flush=True)
        return 1
    print(json.dumps({"ready": True, "path": path}), flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        op = req.get("op")
        if op == "quit":
            try:
                if mv is not None:
                    mv.seal()
            except Exception:
                pass
            return 0
        try:
            if mv is None:  # sealed earlier; reopen on demand
                mv = _open(sdk, path)
            if op == "put_many":
                result = _put_many(
                    mv, req.get("docs") or [],
                    req.get("embeddings"),
                    req.get("embedding_identity")
                    or EMBEDDING_IDENTITY)
            elif op == "find":
                result = _find(mv, req.get("query", ""),
                               int(req.get("k") or 4),
                               req.get("mode") or "auto",
                               req.get("query_embedding"))
            elif op == "timeline":
                try:
                    result = mv.timeline(
                        limit=int(req.get("limit") or 20))
                except TypeError:
                    result = mv.timeline()
            elif op == "stats":
                result = mv.stats()
            elif op == "seal":
                mv.seal()
                mv = None
                result = {"sealed": True}
            else:
                raise ValueError(f"unknown op {op!r}")
            print(json.dumps({"ok": True,
                              "result": _jsonable(result)}),
                  flush=True)
        except Exception as exc:
            print(json.dumps({"ok": False,
                              "error": f"{type(exc).__name__}: {exc}"}),
                  flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
