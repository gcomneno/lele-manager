# ADR 0013: Stable editorial lesson codes

## Decision and status

Accepted design for [issue #288](https://github.com/gcomneno/lele-manager/issues/288),
without migration of existing lessons. V1 issuance is limited to direct Vault
lesson authoring. Candidate approvals, generic lesson APIs and existing
code-less sources do not allocate codes. Qualification is tracked by #288.

## Identity and presentation

- Canonical technical lesson ID, canonical path and relationship targets remain
  unchanged. They are not editorial sequence numbers.
- An optional canonical frontmatter field `editorial_code` is a backend-assigned,
  immutable, human-facing label. The paired internal `editorial_issuance` UUID
  identifies the exact issuance event, is not displayed as a user-facing code,
  and is preserved on code-bearing Markdown and export. A code without matching
  issuance identity is not proven. It is not a primary key or a didactic ordering
  attribute. `title` remains free descriptive text. The user need not prepend a code.
- The initial prefix derives deterministically from the topic slug: for example,
  `github-spec-kit` produces `GSK-001`, `GSK-002`. Normalize ASCII letters to
  uppercase; split the slug into ASCII-letter runs after Unicode NFKD
  normalization and removal of combining marks. Take up to three word initials,
  then fill any remaining positions with subsequent letters from the runs in
  order (excluding the initials already used); pad with `X` to exactly three
  letters if needed. If no letters remain, use `LEL`. Examples: `git` → `GIT`,
  `git-flow` → `GFI`, `a-b` → `ABX`, `123` → `LEL`. No digits in the prefix.
  Use a minimum of three decimal digits; expand the width rather than wrap or reuse.
  Topics with the same prefix **share** its counter within the registered Vault UUID.
- Determine the prefix only at issue time. Subsequent title, topic, date, source,
  relationship, didactic ordering and revision edits must not change the code.
- No inference or silent normalization of legacy title prefixes. Existing records,
  including externally imported and approved candidate records without a code,
  remain valid without it. Preserve all present codes on supported exact-byte paths.
  Direct authoring means the canonical Vault create endpoint, not the generic lesson
  API. Other creation paths must not pretend to allocate editorial codes.

## Why a durable ledger is necessary

The direct canonical authoring path in `api/server.py` derives an ID and path from
`topic/date.lesson`, checks current files, and appends a collision suffix. Deleting
that file permits the same ID to be used again. The create-only publication work
in #291 and relationship protection in #293 do not establish historic code
non-reuse. A deterministic projection of this ID will repeat after deletion;
short hashes also collide. Scanning current Markdown or a rebuildable projection
cannot establish the high-water mark after deletion or restore.

Use a durable, registered-Vault-UUID-scoped issuance ledger beside the existing
editorial state (`ActiveVaultContext.revision_history_path`). It owns code issuance,
not knowledge. SQLite is already available in the supported Python standard
library. A transaction with an exclusive writer and unique code constraint must
reserve monotonically before canonical create-only publication. A reservation is
never recycled, including after publication failure. Keep the immutable mapping
of every historical code to its issued canonical ID; do not make that historical
ID unique, because a deleted ID may be issued a different code on recreation.
An exact historical code/ID pair restored from backup is revival, not reassignment,
only when the issuance provenance matches (the origin Vault UUID and immutable
issuance event). Independent Vaults can issue the same code and technical ID;
matching strings alone cannot prove identity across Vaults.

Initialization must be an explicit, serialized transition, durably recorded
outside the ledger itself (in the parent managed `vaults/` directory of the
existing UUID state layout). Store the same UUID, schema and unique initialization
generation in the SQLite ledger. Missing/corrupt/wrong-UUID ledger
or an ambiguous initialization state must refuse issuance rather than recreate
an empty history. Opening a registered, initialized ledger must use read/write
existing-only mode; simply calling `connect` on a missing database is unsafe.
Nothing may reset high-water marks or delete issuance records during ordinary
operations. Failure after reservation but before canonical publication may leave
a gap: gaps are intentional and preferable to code reuse.

The guarantee applies to one registered UUID with an intact authoritative history.
If that history and its independent initialization proof are both erased, or an
uncoordinated offline clone diverges under the same UUID, history cannot be
reconstructed from live data alone. No automatic recovery or distributed global
uniqueness claim is made. Recovery requires the explicit history backup protocol.

## Restore, transfer and compatibility

ADR 0004 snapshots currently contain canonical Markdown and selected editorial
state; they are not a backup of this issuance history. A new snapshot version or
explicitly paired history backup must preserve all reservations, including those
with no current lesson. Never overwrite current issuance history with an older
snapshot; merge it monotonically. Restoring to another UUID preserves the target
identity. Preview/commit validation must bind the history and destination
identity. Conflicting code-to-ID bindings, duplicate live code bindings, missing
required history or corrupt metadata must fail before destructive operations.
A legacy snapshot may restore code-less records with an intact live ledger but
must not lower a counter. It cannot restore a lost ledger. Recovery behavior with
code-bearing older artifacts must be explicitly tested and documented.

ADR 0005 COPY/MOVE/merge operations preserve canonical bytes. A code-bearing
record may enter a destination only if its code is unissued there or matches
its exact historical binding and issuance provenance, and the destination has no
duplicate live code.
Reserve in the destination before publication, preserving its UUID. Conflicts
are explicit failures or skips under the existing contract; no renumbering and no
source deletion on a failed move. If code and source lesson identity cannot be
proven, fail closed. Cross-Vault codes are not globally unique. Candidate approval
with an existing exact-byte retry contract is out of the first allocation scope;
any future allocation there must be idempotent and preserve retry semantics.

Existing canonical writers (`core/vault.py`, `application/lesson_writing.py`),
revision rollback, snapshot/transfer, projection import and export all need
conformance checks. The code must survive representation changes, remain optional
for legacy records, and appear separately from titles in maintained API/GUI authoring
and retrieval. Do not silently add an authoritative field to a derived projection.

## Acceptance gates before activation

1. Prefix derivation, colliding initials, Unicode/fallback, growth beyond 999.
2. Parallel independent processes, restart, duplicate canonical ID following
   deletion, and reserve/publish failure. No reused code; gaps may remain.
3. Registry initialization and loss/corruption/wrong UUID, including ambiguous
   crash window: fail closed with explicit recovery instructions.
4. Exact byte preservation of existing legacy and explicitly prefixed titles;
   immutable code during supported edit, relationship update, and revision rollback.
5. Snapshot backup of all history, monotonic restore, old snapshot compatibility,
   conflicts and failure before destructive changes; no partial or silent mutation.
6. Cross-Vault COPY/MOVE/merge/import preserving code and bytes, conflicting code
   preventing overwrite or source removal.
7. Optional field preserved through projection/export and displayed separately in
   maintained direct authoring and retrieval. Existing #291/#293 regressions pass.
8. Tests exclusively with synthetic temporary Vaults. No personal Vault migration,
   release, or deployment is implied by this decision.

The bounded qualification is executable with:

```bash
python scripts/qualify-editorial-ledger.py
```

On Python 3.12.16, seven synthetic tests passed: prefix examples, historical-ID
reuse without code reuse, 40 reservations from four independent processes,
sequence growth beyond 999, missing ledger, wrong UUID and a malformed SQLite
file. This validates only the SQLite transaction mechanism in synthetic files;
it is not the final ledger implementation. The fixture initializes its own
temporary databases. It cannot prove recovery from lost or maliciously edited
history, registry initialization crashes, or canonical publication failures.
At that qualification stage, registry, canonical publication, snapshot and
transfer integration remained mandatory gates; the implementation is described
below.

## Implemented format and operational limits

The ledger is `editorial-codes.sqlite` in the registered Vault's managed state.
The independently persisted `editorial-ledger-<uuid>.init` marker resides in
its parent `vaults/` directory. The marker is created exclusively and synced
before opening the new ledger; a failed/empty marker or a missing initialized
ledger is never silently replaced. A bounded wait permits another process to
finish first initialization, not to recover a crashed history. The SQLite
reservation is committed before the create-only Markdown publication. A failed
publication consumes the number. If an internal ID has preserved revision
history, new automatic authoring advances to a free internal ID rather than
attaching obsolete revision history to a new lesson.

Snapshots without a ledger retain schema v1; snapshots with initialized issuance
history use schema v2 with a checksummed `editorial/issuances.json` payload. The
payload contains every historical issuance, including abandoned reservations.
Restore merges rather than replaces destination history, and preview digests bind
history. COPY/MOVE reserves the verified source event in the destination before
publication or source removal. Conflicting histories fail without canonical
writes. An old code-less snapshot remains restorable without resetting the ledger.
A v1 artifact containing unproven editorial codes is refused. Reconstructing a
missing ledger for the same UUID from an older v2 backup is not safe and is
not automatic; recover the intact marker and authoritative history separately.
This does not prevent reading existing canonical lesson content.

This mechanism protects maintained operations and independently running local
issuers. It is not a distributed coordination protocol for offline clones or a
proof against arbitrary manual replacement of registry, marker and ledger. POSIX
initialization additionally syncs directories; abrupt process exit is tested.
No claim of power-loss qualification on every supported filesystem is made.
