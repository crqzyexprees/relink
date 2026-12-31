# ReLink project rules

Build ReLink, a paper-aware dataset recovery tool.

## Never
- Never fabricate resources, evidence, verification, or recovery success.
  A metadata match or archived page is not proof that dataset bytes survive.
- Model output must never create resource URLs, hashes, or verification claims.
  Display actual source text; do not accept model-generated quotations.
- No billing upgrades: use the configured free-tier Gemini project.
- Do not commit secrets, uploaded papers, downloaded datasets, or local
  environment files.
- Do not implement later milestones in PLAN.md without authorization.

## Stack and structure
- MVP stack: Python 3.12+, Streamlit, httpx, PyMuPDF, pytest. No React,
  separate API server, database, or paid LLM API. Keep dependency declarations
  current.
- Keep UI, extraction, provider access, ranking, and verification separate.
- Providers must return shared evidence-bearing candidates; keep provider
  orchestration independent of dataset/media-specific implementations.
- Use original code-native space styling without remote assets.

## Accounts and history
- History defaults to private OIDC accounts via Streamlit auth. Authorize every
  operation using the trusted issuer/subject and current token expiry, never
  email, form/query input or caller paths. Recheck identity after remote work.
- Never assign legacy shared history automatically. Explicit local mode is only
  for a trusted single operator. Private exports must not use public media URLs.

## Gemini and remote services
- Owner-authorized Gemini is core to paper/PDF dataset identification and runs
  only on explicit Find actions. Ground names/versions in actual page text, then
  query real repository providers. Keep independent recovery working on missing
  credentials, quota limits, or errors.
- Paper discovery (OpenAlex/arXiv): follow `docs/PAPERS.md` for batch sizes,
  Load more and batch limits. Gemini orders by abstracts only, with validated
  own-paper passage references. Load more and cached pagination make no requests;
  new batches stay separately ranked and exclude prior identities. Preserve the
  keyword fallback and source failures. Serialize arXiv API calls at least three
  seconds apart.
- Dataset AI: follow `docs/DATASET_AI.md`. It combines real metadata and bounded
  advertised CSV/TSV samples with existing evidence: at most three file attempts,
  64 KiB each, header + three complete rows; unsupported formats use metadata
  only. One model assessment per combined batch, own-candidate evidence IDs only.
  Disclose sample processing before it happens. Preserve prior URL/DOI/hash
  evidence across PDF merges and version warnings.
- Bound remote requests with timeouts and resource limits.

## Evidence
- Record candidate provenance, evidence, limitations, and verification status.
- Treat no results, service failure, and unverified results as distinct outcomes.

## Licensing
- Original ReLink code is AGPL-3.0-only. Preserve LICENSE/NOTICE and
  third-party terms.
- Public deployments must offer corresponding release source to users:
  configure RELINK_SOURCE_URL and verify it is reachable before deploying.

## Workflow
- Make small, scoped changes. Run relevant checks before marking a milestone
  complete; report checks that could not run without implying success.
- Follow PLAN.md. Update STATUS.md after every milestone with progress,
  decisions, blockers, verification evidence, and next steps.

## Commands
Run from the project root with `.venv/bin/python`.
- App: `.venv/bin/python -m streamlit run app.py`
- Tests: `.venv/bin/python -m pytest -q`. Automated tests use mocked HTTP
  responses and local fixtures only; unexpected real DNS fails a test.
- Live checks are explicit and separate, and use real service responses. Run
  them only when asked:
  - `scripts/check_readiness.py`: live review probes, never imported by the app or tests
  - `scripts/check_navigation_layout.py`: local Firefox layout check, never submits a search
  - `.venv/bin/python -m scripts.recover_url '<url>'` and
    `.venv/bin/python -m scripts.discover_datasets --title <title>`: CLI demos that make real requests
