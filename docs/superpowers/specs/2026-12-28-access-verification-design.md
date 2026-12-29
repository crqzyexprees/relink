# Candidate access verification (PLAN.md M4)

Owner authorized milestone M4 on 2026-12-28 and chose approach A: check access
automatically on Find for the top results. Existing licensing, safety, history
and evidence rules in AGENTS.md remain binding.

## Intent

A researcher's real question is "can I still get this data, and from where?"
Today ReLink checks only the HTTP status of the *original* URL; returned
candidates (DataCite records, Archive captures) are never opened, so every card
says "metadata only". M4 answers whether a candidate link reaches a file, a web
page, nothing, or something unclear — without claiming the bytes are the study's
dataset.

## Goals

- Separate, typed access result per checked candidate with six outcomes:
  `accessible_file`, `accessible_landing_page`, `unavailable`, `inconclusive`,
  `metadata_only` (no link to check) and `not_checked` (outside the checked set).
- Identity (MatchStatus, score, explanation) stays independent: access never
  raises or lowers a match status or score, and the UI says so.
- Results appear on candidate cards and travel with existing history snapshots
  and JSON exports, with source, time and observed facts.
- Close M4's test gaps: redirects, HTML posing as a file, HTTP errors, timeouts,
  request limits, plus any ranking cases not already in tests/test_discovery.py.

## Non-goals and anti-goals

- No full downloads, hashing, archive unpacking, crawling of landing pages, or
  following links found inside HTML. No retries.
- Never label a reachable file "verified" or "the original dataset". An HTML
  response at a file-looking URL must never count as a file.
- No new dependencies, providers, services or Gemini calls. Model output never
  selects what is checked.
- Failure to check must never hide or reorder results.

## Approaches

- **A. Automatic on Find, top 3 plus any Archive capture (chosen).** One path for
  history/export; small extra latency.
- B. Per-card "Check access" button. Faster Find, but results would live only in
  session state and need extra work to reach history/export. Rejected by owner.
- C. Both. Most state complexity for a demo-stage tool; dropped.

## Design

- **What is checked:** after final ordering, the first three candidates plus any
  Internet Archive candidate (at most four per result batch). Others get
  `not_checked`. A candidate that already carries an access result (for example
  carried from an initial URL search into a combined PDF result) is not checked
  again.
- **Which address:** Archive captures use Wayback raw mode, derived
  deterministically from the API-reported replay URL (`/web/<ts>/<url>` →
  `https://web.archive.org/web/<ts>id_/<url>`), so the captured bytes are seen
  rather than the replay wrapper. The derivation is labeled in the result.
  Other candidates use an advertised direct content URL when present, otherwise
  the record URL. A candidate with no URL is `metadata_only`.
- **Reuse:** if the CSV/TSV sampler already fetched this candidate in the same
  batch, derive access from that fetch instead of requesting again.
- **Request bounds:** existing `fetch_prefix`: public-only, pinned DNS, every
  redirect revalidated, no cookies, at most 8 KiB read, 5 s inactivity, 10 s
  elapsed budget per check. Checks run sequentially.
- **Classification:**
  - 2xx + HTML content type or HTML-looking first bytes → `accessible_landing_page`;
    flagged when the URL filename looks like a data file.
  - 2xx non-HTML → `accessible_file`; report content type, detected format from
    leading bytes (gzip, zip, PDF, Parquet, HDF5 and similar) when recognized,
    advertised size from Content-Length/Content-Range, bytes read.
  - 404/410 → `unavailable` (gone); 401/403 → `unavailable` (restricted).
  - 429, 5xx, other statuses, timeouts, DNS/network failures, blocked addresses,
    malformed ranges → `inconclusive` with the specific reason.
- **Surface:** new optional field on RankedCandidate; older snapshots decode with
  no access result. Candidate cards show an "Access" line separate from the
  match label, with observed facts and the reminder that reachable bytes are not
  compared with the original study's data.
- **Placement:** classification and checks live in `relink/verification.py`,
  invoked from discovery/combination orchestration, not from UI or providers.

## Verification

Mocked HTTP tests only for the automated suite. One explicit, separate live run
(MNIST URL and Iris DOI through the discovery CLI), recorded under
docs/readiness/ with dated observed outcomes. Update README test counts,
PLAN.md M4 checkboxes, READINESS.md and STATUS.md.

## Left to the builder

Exact dataclass/field names, magic-byte table, UI wording and test file layout,
within the rules above.

## Amendment — 2026-12-28, after the first live check

The live MNIST check showed Wayback raw mode (`id_`) answering the API-reported
capture `20260225205805` with `302 found capture at 20260306100820`, a different
capture that serves a saved 404 page. The ordinary replay address serves the
reported capture itself (matching Memento-Datetime). Archive candidates are now
checked at the API-reported replay address unchanged, and a redirect to any other
capture timestamp is `inconclusive` (`different_capture`) rather than a claim about
the reported capture. The result flag is `archived_copy` (no address is derived).
Archive captures never reuse CSV/TSV samples: the sampler follows Wayback redirects
without that guard, so each capture gets its own guarded check.
