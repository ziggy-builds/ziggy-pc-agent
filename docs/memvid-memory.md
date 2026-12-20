# Memvid long-term memory (v4.12.0)

Optional hybrid search index over Nova's notes and journal.
**`memory.json` stays the source of truth** — `memory.mv2` next to
it in `Documents\ZiggyPC` is a derived, rebuildable index. Delete
the `.mv2` any time; "rebuild memory index" recreates it from the
JSON + journal. Without memvid installed (or if it ever errors),
recall falls back to the previous cosine/keyword scan over the
JSON, with identical wording.

## Research summary

| Fact | Value |
|---|---|
| Package | `memvid-sdk==2.0.160` (pinned), single-file `.mv2` memory: BM25 lexical + vector ranking |
| License | Core Apache-2.0; **Python bindings ship closed** as a compiled wheel (Rust/PyO3) — stated in the install confirm |
| Windows wheel | ~7.5 MB (`cp38-abi3-win_amd64`); venv total roughly 40 MB on disk |
| Local embeddings | **Unavailable on Windows** (ONNX runtime limits); memvid's own answer is cloud embedders + API keys — we don't |
| Embeddings here | BYO: existing Ollama `nomic-embed-text` vectors (768-d, local) via `put_many(embeddings=…, embedding_identity={provider: ollama, model: nomic-embed-text, dimension: 768})`; queries via `find(…, query_embedding=…)` |
| Offline | `MEMVID_OFFLINE=1` always set, `MEMVID_API_KEY` never set/passed |
| Free cap | **50 MB per `.mv2` file** without an API key. Nova warns from 40 MB (80%); past the cap the fix is year shards (below) |
| API used | `create`/`use("basic", …, mode="auto", enable_vec=True, enable_lex=True)`, `put`/`put_many`, `find` modes `lex`/`sem`/`auto`, `timeline`, `stats`, `seal` |

Two API details found by reading the 2.0.160 wheel source (the
Linux wheel is ~100 MB; the install filled the test VM's disk, but
the Python layer was inspected before cleanup):

- `embedding_identity` is a **mapping** (`provider`/`model`/
  `dimension`/`normalized`), not a string.
- `use()` defaults `enable_vec=False` — reopening an existing index
  must pass `enable_vec=True` or vector search silently dies.
- `find(mode="auto")` with a query embedding degrades to
  **sem-only**, so true hybrid runs `sem` + `lex` and merges hits
  by max-normalized score (`MemvidIndex.find`).
- `find` returns a `FindResult` of `Hit` dataclasses, `timeline`
  returns `TimelineEntry` objects — both normalized in the wrapper
  and the worker.

## Commands

- `install memvid` — confirm first; the confirm states the closed
  bindings, ~7.5 MB wheel, own venv (Python 3.11 via uv, the voice
  pattern: `Documents\ZiggyPC\tools\memvid\venv`), offline/no API
  key, and the 50 MB cap. Installs the pinned SDK, probes it
  (create/put/find/seal a throwaway index, offline), then indexes
  existing notes + journal. Re-running repairs.
- `memory status` — engine (memvid venv worker / in-process /
  json+cosine fallback), note count, frame count (notes + journal
  lines), index size vs the 50 MB cap, cap warning when near.
- `rebuild memory index` — full re-index from `memory.json` +
  journal. Existing note embeddings are reused; missing ones are
  re-embedded via Ollama when available and written back into
  `memory.json`; anything unembeddable is still indexed lexically.
- `remember that …` / `recall …` — unchanged UX. Remember appends
  to the JSON first, then `put_many` (single doc) + `seal` into
  the index. Recall is hybrid (sem+lex merged) when memvid is
  available; any exception or empty result falls back to the JSON
  cosine scan.
- `forget everything` — clears the JSON (authoritative), then
  rebuilds the index from it so forgotten notes can't resurface.
  Journal lines remain (they're the diary), except `Remembered: …`
  lines, which duplicate notes and are never ingested.

## How it's wired

- `ziggy_pc/memvid_memory.py` — `MemvidIndex`: open/create,
  migration on first use (missing index or JSON hash mismatch →
  rebuild), note/journal indexing (journal label `journal`, one
  doc per line), incremental `add_note`/`add_journal`, hybrid
  `find`, `timeline`/`stats`, cap warning, status text, and
  `install_memvid_venv()`. Backend resolution: in-process
  `memvid_sdk` import if present (tests/manual install), else the
  venv worker. State (notes hash, counts) in
  `memory.mv2.state.json`.
- `ziggy_pc/memvid_server.py` — resident worker in the venv
  (Nova's main Python 3.15 never imports the compiled wheel),
  JSON-lines protocol like the voice servers, `MEMVID_OFFLINE=1`
  set before import, seal-on-quit, reopen-after-seal.
- `ziggy_pc/agent.py` — Brain hooks: remember/recall/forget/
  journal, the three commands, `install_memvid()` behind the
  confirm action. Journal ingestion is incremental once the index
  exists and never blocks a journal write.
- `ziggy_pc/app.py` — `install_memvid` runs in the background
  thread like voice installs; on success the Brain's cached
  "not installed" is reset.

## Limits, honestly

- **Not yet proven on Cat's PC.** Verified here with a stub
  `memvid_sdk` (15 tests: indexing/migration, hybrid merge,
  fallback on error, absent SDK, forget-rebuild, cap warning,
  worker protocol) plus source inspection of the real 2.0.160
  Python layer. The real Windows wheel, venv install, and recall
  quality need Cat's device verdict: say "install memvid", then
  "memory status", then "recall …" something only meaning finds.
- **50 MB free cap per file.** Years of short notes fit easily
  (each note is text + a 768-d vector), but journal lines add up.
  At 80% Nova warns in `memory status`/rebuild/install replies.
  Past the cap: **year shards** — `memory-2026.mv2`,
  `memory-2027.mv2`, one index per year rebuilt from that year's
  JSON notes + journal, searched newest-first. Not built yet;
  the warning is the trigger to build it. `memory.json` has no
  cap and recall's fallback scan is unaffected either way.
- Closed bindings: if memvid breaks or changes terms, the index
  is disposable — the JSON + cosine fallback is the exit ramp,
  which is why it stays the source of truth.
- Seal-after-write + reopen-on-demand trades a little latency for
  crash/lock safety; recall spawns the worker once per session.
