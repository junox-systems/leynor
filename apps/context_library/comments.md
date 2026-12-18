# Context Library — Architecture, FSM, and API Reference

Standalone Django app (`apps/context_library/`) that turns uploaded documents into searchable, org-isolated chunks for downstream apps (`creation`, `intelligence`, `distribution`).

> **ELI5:** Think of `context_library` as a smart filing cabinet for an organization. You drop books/docs into folders (`ContextLibrary`), a background worker chops them into index cards (`ContextChunk`), labels the main themes (`ContextTopic`), and hands other apps the best cards when they ask (`retrieve()`).

---

## 1. Data Model & Roles

| Model | Purpose | ELI5 |
|---|---|---|
| `ContextLibrary` | Org-scoped folder (`organization`, `role`, optional `brand`, optional `campaign`). | A labeled binder: org-wide, for one brand, or for one campaign. |
| `ContextSource` | One uploaded file or pasted text inside a library, with FSM state. | One book or PDF inside the binder, with a sticky note saying if it's waiting, being read, ready, or broken. |
| `ContextChunk` | 800-char (100-char overlap) markdown slice indexed in ParadeDB BM25 (`partition_by=["organization_id"]`). | One index card from the book, filed strictly in your company's drawer. |
| `ContextTopic` / `ChunkTopic` | Top 8 RAKE keyphrases (1–3 words) per library linked back to chunks. | Tabs on the binder showing the 8 biggest themes across all its books. |
| `RetrievalLog` | Audit log of `query`, `caller`, `returned_chunk_ids`, `scores`, `total_chars` (180-day prune). | A checkout slip recording which cards were handed out for a question. |

### Roles (`ContextRole`)
- `synthesizer` — **How** (voice, strategy, craft)
- `content` — **What** (facts, product specs, source material)
- `both` — **Both** (served to both `synthesizer` and `content` queries; never duplicated in the same `ContextPack`)

> `context_library` treats all roles identically during ingestion, chunking, and indexing. Only callers/retrieval filter by role.

---

## 2. Ingestion FSM & Background Lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending : POST /sources/upload/ or Re-index
    pending --> processing : atomic claim (attempts < 3)
    processing --> ready : xberg extract + chunks saved + last_indexed_at set
    processing --> failed : exception caught OR reap_stuck_sources (>15m)
    failed --> processing : Re-index / retry (if attempts < 3)
    failed --> failed : attempts >= 3 (claim blocked)
    ready --> processing : Re-index (resets/re-runs)
```

### Step-by-step Flow
1. **Upload (`POST /context/<pk>/sources/upload/`):**
   - Validates file presence and `size <= 100 MB` (UI batches up to 10 files via per-file XHR with 2× auto-retry on network drop).
   - Creates `ContextSource(status="pending")`, infers title from filename stem, enqueues `ingest_source_task`.
2. **Atomic Claim (`ingest_source_task`):**
   - Runs `UPDATE ... SET status='processing', processing_started_at=now, attempts=attempts+1 WHERE id=... AND status IN ('pending','failed') AND attempts < 3`.
   - If 0 rows updated (already running, ready, or exhausted 3 attempts), exits immediately.
3. **Extract & Chunk (`ingest_source`):**
   - `extract_with_xberg()` converts PDF/EPUB/DOCX/MD/TXT to markdown chunks (`max_characters=800, overlap=100`), extracts the nearest `#` heading, and computes a heuristic `signal_score` (`0.2` if `<40` chars, else `min(2.0, 0.5 + alpha_ratio)`).
   - Inside `transaction.atomic()`, replaces `source.chunks` and updates `source.chunk_count`.
4. **Finalize & Debounced Topic Rebuild:**
   - Acquires `select_for_update()` on the parent `ContextLibrary` row, saves `ready` (or `failed` + `error_message`), and checks if any sibling source in the library is still `pending` or `processing`.
   - Only when **no** sibling is `pending`/`processing` does `rebuild_library_topics()` run (computes pure-Python 1–3 word RAKE keyphrases across all library chunks, keeps top 8 `ContextTopic`s, links `ChunkTopic`).
5. **Stuck-Row Reaper (`reap_stuck_sources(minutes=15)`):**
   - Marks `processing` rows older than 15 minutes as `failed` (`error_message="timed out"`) and runs the same locked topic-rebuild check for affected libraries.

> **ELI5:** When you drop 4 books in at once, workers grab one book each (at most 3 tries per book so a poison PDF can't loop forever). Each worker chops its book into cards, and only the *last* worker to finish updates the binder's theme tabs.

---

## 3. Retrieval Pipeline (`retrieve`)

```mermaid
flowchart LR
    Q[Query] --> S[Scope: org + role/both + brand/campaign or org-wide]
    S --> MA[ParadeDB MatchAll + Heading Boost 2.0 + Phrase Boost 1.5]
    MA -->|hits > 0| TB[Topic Boost + 3-gram Jaccard MMR]
    MA -->|0 hits| MY[ParadeDB MatchAny]
    MY -->|top bm25 > 0| RM3[RM3 PRF: top-4 corpus terms at 0.4 boost]
    MY -->|bm25 <= 0| TB
    RM3 --> TB
    TB --> NB[+-1 Neighbor Expansion within char budget]
    NB --> LOG[RetrievalLog + ContextPack]
```

### How It Works
1. **Tenancy & Scope (`_scope_queryset`):** Always filters `organization_id=organization.pk`. Matches `role__in=[role, ContextRole.BOTH]`. Includes org-wide (`brand_id IS NULL`) + matching `brand_id`, and `campaign_id IS NULL` + matching `campaign_id`.
2. **ParadeDB BM25 (`_paradedb_candidates`):**
   - Uses English stemmer + stopwords on `content` and `heading`.
   - Pass 1: `MatchAll(terms)` OR `heading` `Boost(MatchAny(terms), 2.0)` OR `content` `Boost(Phrase(terms[:4]), 1.5)`.
   - Pass 2 (only if Pass 1 returns 0 hits): `MatchAny(terms)`. If `initial[0].bm25 > 0.0`, runs zero-LLM RM3 pseudo-relevance feedback (`_rm3_expand_terms`: top 4 BM25-weighted terms from top-5 hits) and re-queries with original terms boosted `1.0` and expansion terms boosted `0.4`.
3. **Topic Boost (`_topic_boost_ids`):** Matches query terms against scoped library `ContextTopic.keywords` (exact or 4-char prefix match for inflections) and adds `+1.0` to matching chunks' raw score.
4. **MMR Packing (`select_for_pack`):** Normalizes `(topic_boost + bm25 + 0.1 * signal_score)`, then greedily picks up to `limit // 2` per role using 3-gram Jaccard MMR (`mmr_lambda=0.7`) while enforcing `max_per_source` and `per_role_chars`.
5. **Dedupe & Neighbor Expansion (`_expand_neighbors`):** Chunks picked for `synthesizer` are excluded from `content` (prevents `both` chunks from appearing twice). Optionally attaches `±1` adjacent `chunk_index` siblings from the same source if `char_count` fits inside `max_chars`.
6. **Audit:** Records `RetrievalLog` (swallows & logs warnings on DB failure).

> **ELI5:** First we lock the search to your company's cabinet. We look for cards matching all your words (giving extra points if the words are in the title or in exact phrase order). If nothing matches all words, we look for partial matches and borrow a few clue words from the best cards to try once more. Then we pick a diverse set (skipping near-duplicates), grab the card right before and after each pick so sentences aren't cut off, and log what we handed out.

---

## 4. Public API for Other Apps

Import from `apps.context_library.services` and `apps.context_library.models`:

```python
from apps.context_library.services import ContextPack, retrieve

pack: ContextPack = retrieve(
    query,                      # str: brief / topic / prompt text
    *,
    organization,               # Organization (required; None returns empty ContextPack)
    brand=None,                 # Brand | None (includes brand-scoped + org-wide)
    campaign=None,              # Campaign | None (includes campaign-scoped + brand/org-wide)
    exclude_ids=(),             # Iterable[UUID] of chunk PKs to skip
    max_per_source=3,           # Max chunks from any single ContextSource per role
    limit=18,                   # Total target chunks (split 50/50 synthesizer / content)
    max_chars=16000,            # Total character budget (split 50/50 per role)
    expand_neighbors=True,      # Attach +-1 adjacent chunks when budget permits
    caller="",                  # Short tag stored in RetrievalLog (e.g. "creation.carousel")
)
```

### Return Value (`ContextPack`)
- `pack.synthesizer`: `list[ContextChunk]` — **How** chunks.
- `pack.content`: `list[ContextChunk]` — **What** chunks.
- `pack.total_chars`: `int` — total characters across both lists.
- `pack.as_prompt_blocks() -> str`: formatted `HOW (Synthesizer ...)` and `WHAT (Content ...)` sections ready for LLM prompt injection (empty string if no chunks matched).

> **ELI5:** Other apps just call `retrieve("what I am writing about", organization=org, brand=brand)` and get back a `ContextPack` with `.as_prompt_blocks()` — one ready-to-paste text block split into **HOW** (style) and **WHAT** (facts), capped so it never blows up the prompt.

### Background Maintenance Tasks (`apps.context_library.tasks`)
- `ingest_source_task(source_id: str) -> int` — worker task queued on upload/retry.
- `reap_stuck_sources(minutes: int = 15) -> int` — sweeps timed-out `processing` sources to `failed`.
- `prune_retrieval_logs(days: int = 180) -> int` — deletes old `RetrievalLog` rows.
