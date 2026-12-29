# Candidate Access Verification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On every Find, check whether the top three candidates plus any Archive capture reach a file, a web page, nothing, or something unclear, and show that separately from the match status.

**Architecture:** A typed `AccessCheck` attaches to `RankedCandidate`. `relink/verification.py` classifies one bounded 8 KiB prefix fetch per checked candidate (reusing existing `PublicHTTPClient.fetch_prefix`) and selects which candidates to check. Discovery and combination orchestration call it after final ordering; the UI only renders it. History/export pick it up through existing dataclass serialization.

**Tech Stack:** Python 3.12, httpx (MockTransport in tests), Streamlit AppTest, pytest.

**Spec:** docs/superpowers/specs/2026-12-28-access-verification-design.md

## Global Constraints

- No new dependencies; requirements.txt unchanged. Run everything from the project root with `.venv/bin/python`.
- Automated tests use `httpx.MockTransport` and an injected resolver only; live DNS must fail a test.
- Read at most **8192 bytes** per check via `client.fetch_prefix(url, max_bytes=8192)` (existing 5 s inactivity / 10 s elapsed budget, every redirect revalidated, cookies cleared). No retries. Checks run sequentially.
- Check at most the **first 3** candidates in final order plus any `internet_archive` candidate (≤ 4 per batch). Everything else gets `not_checked`.
- Access never changes a candidate's `status`, `score`, `explanation`, AI fields or order.
- No Gemini calls added; model output never chooses what is checked.
- Remote/derived text renders with `st.text`/`st.caption` only — no HTML.
- Never call a reachable resource "verified" or "the original dataset".
- Small scoped commits ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A candidate marked `not_checked` in an earlier result that moves into the top 3 after PDF/paper combination must be checked, not skipped as "already checked" — Task 2 `test_not_checked_result_is_rechecked_when_promoted`.
2. History snapshots saved before this change (no `access` key) must still open, with `access` None — Task 2 `test_old_snapshots_without_access_still_restore`.
3. A 2xx response with an empty body must be `inconclusive`, not a file — Task 1 `test_empty_success_is_inconclusive`.
4. HTML behind a BOM/leading whitespace and served as `application/octet-stream` at a `.zip` URL must be a landing page — Task 1 `test_html_posing_as_file_is_landing_page`.
5. A Wayback replay URL whose embedded original has its own query string keeps it in the raw-mode address; non-Wayback URLs are never rewritten — Task 1 `test_raw_archive_url_preserves_embedded_query_and_rejects_others`.

---

### Task 1: Access result type and single-candidate check

**Files:**
- Modify: `relink/models.py` (add `AccessStatus`, `AccessCheck`; add `access` field to `RankedCandidate`)
- Modify: `relink/identifiers.py` (move `candidate_id` here)
- Modify: `relink/dataset_ai.py` (import `candidate_id` from identifiers instead of defining it)
- Modify: `relink/verification.py`
- Test: `tests/test_verification.py` (create)

**Interfaces:**
- Produces in `relink/models.py`:
  - `class AccessStatus(StrEnum)`: `ACCESSIBLE_FILE='accessible_file'`, `ACCESSIBLE_LANDING_PAGE='accessible_landing_page'`, `UNAVAILABLE='unavailable'`, `INCONCLUSIVE='inconclusive'`, `METADATA_ONLY='metadata_only'`, `NOT_CHECKED='not_checked'`.
  - `@dataclass(frozen=True) class AccessCheck`: `status: AccessStatus`, `reason: str = ''`, `url: str = ''`, `final_url: str = ''`, `http_status: int | None = None`, `content_type: str = ''`, `advertised_bytes: int | None = None`, `bytes_read: int = 0`, `detected_format: str = ''`, `looks_like_file_url: bool = False`, `derived_url: bool = False`, `source: str = 'access_check'`, `redirects: tuple[str, ...] = ()`, `retry_after: str | None = None`, `checked_at: str = ''`, `detail: str = ''`. Define it above `RankedCandidate`.
  - `RankedCandidate.access: AccessCheck | None = None` (last field).
- Produces in `relink/identifiers.py`: `candidate_id(candidate) -> str` (unchanged body from dataset_ai; still importable as `relink.dataset_ai.candidate_id`).
- Produces in `relink/verification.py`:
  - `ACCESS_PREFIX_BYTES = 8192`
  - `raw_archive_url(url: str) -> str | None`
  - `check_candidate_access(candidate: Candidate, *, client: PublicHTTPClient) -> AccessCheck`
- `reason` vocabulary: `ok`, `gone` (404/410), `restricted` (401/403), `rate_limited`, `server_error` (5xx), `http_status` (other), `empty_response`, `no_url`, `outside_checked_set`, or the `RequestFailure.status` (`timeout`, `dns_failure`, `network_error`, `blocked`, `redirect_error`, `invalid_response`).

- [ ] **Step 1: Write the failing tests** in `tests/test_verification.py` (pytest functions; an autouse fixture patches `socket.getaddrinfo` with `side_effect=AssertionError('Live DNS in offline test')`; helper `client(handler, resolver=None)` builds `PublicHTTPClient(transport=httpx.MockTransport(handler), resolver=resolver or (lambda h, p: ['93.184.215.14']))`; helper `datacite(url, **kw)` returns `Candidate(**({'source': 'datacite', 'doi': '10.1234/x', 'url': url} | kw))` so callers may override `doi`).

```python
def test_raw_archive_url_preserves_embedded_query_and_rejects_others():
    assert raw_archive_url('http://web.archive.org/web/20200102030405/https://example.org/data.csv?v=2') == \
        'https://web.archive.org/web/20200102030405id_/https://example.org/data.csv?v=2'
    assert raw_archive_url('https://web.archive.org/web/20200102030405id_/https://example.org/a') == \
        'https://web.archive.org/web/20200102030405id_/https://example.org/a'
    assert raw_archive_url('https://example.org/web/20200102030405/https://x.org/') is None
    assert raw_archive_url('https://web.archive.org/web/2020/https://x.org/') is None

def test_file_detected_from_leading_bytes_with_advertised_size():
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(206, content=b'\x1f\x8b' + b'\0' * 8190,
                              headers={'Content-Range': 'bytes 0-8191/9912422', 'Content-Type': 'application/x-gzip'})
    with client(handler) as c:
        result = check_candidate_access(datacite('https://files.example/train.gz'), client=c)
    assert result.status == AccessStatus.ACCESSIBLE_FILE and result.reason == 'ok'
    assert (result.detected_format, result.advertised_bytes, result.bytes_read, result.http_status) == ('gzip', 9912422, 8192, 206)
    assert requests[0].headers['Range'] == 'bytes=0-8191' and len(requests) == 1

def test_html_posing_as_file_is_landing_page():
    body = b'\xef\xbb\xbf\n  <!DOCTYPE html><html><body>Download page</body></html>'
    with client(lambda r: httpx.Response(200, content=body, headers={'Content-Type': 'application/octet-stream'})) as c:
        result = check_candidate_access(datacite('https://repo.example/data.zip'), client=c)
    assert result.status == AccessStatus.ACCESSIBLE_LANDING_PAGE
    assert result.looks_like_file_url is True and 'web page' in result.detail

def test_html_content_type_is_landing_page():
    with client(lambda r: httpx.Response(200, text='plain words', headers={'Content-Type': 'text/html; charset=utf-8'})) as c:
        result = check_candidate_access(datacite('https://repo.example/record/7'), client=c)
    assert result.status == AccessStatus.ACCESSIBLE_LANDING_PAGE and result.looks_like_file_url is False

@pytest.mark.parametrize('code,status,reason', [
    (404, 'unavailable', 'gone'), (410, 'unavailable', 'gone'), (401, 'unavailable', 'restricted'),
    (403, 'unavailable', 'restricted'), (429, 'inconclusive', 'rate_limited'),
    (503, 'inconclusive', 'server_error'), (418, 'inconclusive', 'http_status')])
def test_http_errors_map_to_distinct_outcomes(code, status, reason):
    with client(lambda r: httpx.Response(code, headers={'Retry-After': '120'})) as c:
        result = check_candidate_access(datacite('https://repo.example/data.csv'), client=c)
    assert (result.status, result.reason, result.http_status) == (status, reason, code)
    assert result.retry_after == ('120' if code == 429 else None)

def test_transport_failures_are_inconclusive():
    def slow(request): raise httpx.ReadTimeout('slow', request=request)
    with client(slow) as c:
        assert check_candidate_access(datacite('https://repo.example/a.csv'), client=c).reason == 'timeout'
    def no_dns(host, port): raise socket.gaierror(socket.EAI_NONAME, 'fixture')
    with client(lambda r: pytest.fail('HTTP after DNS failure'), resolver=no_dns) as c:
        result = check_candidate_access(datacite('https://repo.example/a.csv'), client=c)
    assert (result.status, result.reason) == ('inconclusive', 'dns_failure')

def test_redirects_are_recorded_and_private_targets_never_requested():
    hosts = []
    def handler(request):
        hosts.append(request.headers['host'])
        if request.headers['host'] == 'repo.example':
            return httpx.Response(302, headers={'Location': 'https://cdn.example/data.csv'})
        return httpx.Response(200, text='a,b\n1,2\n', headers={'Content-Type': 'text/csv'})
    with client(handler) as c:
        result = check_candidate_access(datacite('https://repo.example/data.csv'), client=c)
    assert result.final_url == 'https://cdn.example/data.csv' and result.redirects == ('https://cdn.example/data.csv',)
    assert result.status == 'accessible_file'
    with client(lambda r: httpx.Response(302, headers={'Location': 'https://10.0.0.1/x'})) as c:
        blocked = check_candidate_access(datacite('https://repo.example/data.csv'), client=c)
    assert (blocked.status, blocked.reason) == ('inconclusive', 'blocked')

def test_read_is_capped_when_server_ignores_range():
    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(30): yield b'x' * 4096
    with client(lambda r: httpx.Response(200, stream=Stream(), headers={'Content-Length': '122880'})) as c:
        result = check_candidate_access(datacite('https://repo.example/big.dat'), client=c)
    assert result.bytes_read == 8192 and result.advertised_bytes == 122880 and result.status == 'accessible_file'

def test_empty_success_is_inconclusive():
    with client(lambda r: httpx.Response(200, content=b'')) as c:
        result = check_candidate_access(datacite('https://repo.example/data.csv'), client=c)
    assert (result.status, result.reason) == ('inconclusive', 'empty_response')

def test_candidate_without_url_is_metadata_only_without_request():
    with client(lambda r: pytest.fail('No request expected')) as c:
        result = check_candidate_access(Candidate(source='datacite', doi='10.1234/x'), client=c)
    assert (result.status, result.reason) == ('metadata_only', 'no_url')

def test_advertised_content_url_is_checked_before_landing_page():
    hosts = []
    candidate = datacite('https://repo.example/record/7', provenance=(CandidateProvenance('datacite',
        'https://repo.example/record/7', metadata={'contentUrl': ['https://files.example/soil.csv']}),))
    with client(lambda r: hosts.append(r.headers['host']) or httpx.Response(200, text='a,b\n', headers={'Content-Type': 'text/csv'})) as c:
        result = check_candidate_access(candidate, client=c)
    assert result.url == 'https://files.example/soil.csv' and hosts == ['files.example']
    assert result.derived_url is False

def test_archive_candidate_checks_raw_capture():
    replay = 'http://web.archive.org/web/20200102030405/https://example.org/data.csv'
    candidate = Candidate('https://example.org/data.csv', replay, '20200102030405', 'internet_archive', url=replay,
                          verification_status='archive_metadata_only')
    seen = []
    with client(lambda r: seen.append(r.url.path) or httpx.Response(200, content=b'PK\x03\x04rest')) as c:
        result = check_candidate_access(candidate, client=c)
    assert seen == ['/web/20200102030405id_/https://example.org/data.csv']
    assert result.derived_url is True and result.detected_format == 'zip'
```

The transport sees the pinned IP in the URL, so tests identify the destination by the `Host` header.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_verification.py -q`
Expected: FAIL at import (`AccessStatus`/`check_candidate_access` not defined).

- [ ] **Step 3: Implement** the model additions, the `candidate_id` move, and in `relink/verification.py`:
  - `raw_archive_url`: match `^https?://web\.archive\.org/web/([0-9]{14})(?:id_)?/(.+)$` on the whole string; return `https://web.archive.org/web/<ts>id_/<rest>`; otherwise `None`.
  - Target selection in `check_candidate_access`: `internet_archive` source → `raw_archive_url(candidate.archived_url or candidate.url)` (fall back to the replay URL with `derived_url=False` if it returns None); otherwise the first string `contentUrl` in a DataCite provenance's metadata, else `candidate.url`, else `candidate.archived_url`; none → `metadata_only`/`no_url` with no request.
  - HTML sniff: strip UTF-8 BOM and ASCII whitespace from the first 1024 bytes, lowercase; HTML if it starts with `<!doctype html` or `<html`, or starts with `<` and contains `<html`. Content types `text/html` and `application/xhtml+xml` are HTML.
  - Leading-byte formats: `\x1f\x8b` gzip, `PK\x03\x04` zip, `%PDF-` pdf, `PAR1` parquet, `\x89HDF\r\n\x1a\n` hdf5, `CDF\x01`/`CDF\x02` netcdf, `BZh` bzip2, `\xfd7zXZ\x00` xz, `7z\xbc\xaf\x27\x1c` 7z, `\x93NUMPY` npy, `ustar` at offset 257 tar. Otherwise, for `text/csv`/`text/tab-separated-values`, use `csv`/`tsv`.
  - `looks_like_file_url`: `url_filename(url)` ends with one of `.csv .tsv .zip .gz .tgz .tar .bz2 .xz .7z .parquet .h5 .hdf5 .nc .npy .npz .json .xlsx .xls .txt .dat .mat` (case-insensitive). Landing-page detail for a file-looking URL: `'The address looks like a data file but returned a web page.'`
  - `advertised_bytes`: total from `Content-Range` on 206, else integer `Content-Length` on 200.
  - `checked_at`: UTC ISO time when the request starts. Map `RequestFailure` to `inconclusive` with `reason=exc.status`, `url`/`redirects` from the exception.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_verification.py tests/test_dataset_ai.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add relink/models.py relink/identifiers.py relink/dataset_ai.py relink/verification.py tests/test_verification.py
git commit -m "feat: classify bounded candidate access checks"
```

---

### Task 2: Choose what to check, reuse samples, wire into searches

**Files:**
- Modify: `relink/verification.py` (add `access_from_preview`, `check_ranked_access`)
- Modify: `relink/recovery.py` (`discover_datasets`)
- Modify: `relink/dataset_ai.py` (`combine_dataset_results`)
- Modify: `tests/test_verification.py`, `tests/test_discovery.py`, `tests/test_dataset_workflow.py`, `tests/test_app.py`

**Interfaces:**
- Consumes: Task 1 `AccessCheck`, `AccessStatus`, `check_candidate_access`, `identifiers.candidate_id`.
- Produces:
  - `CHECKED_TOP_RESULTS = 3`
  - `access_from_preview(preview: DatasetPreview) -> AccessCheck | None` — `source='dataset_sample'`. Mapping: `sampled` → file (format `csv`/`tsv` from URL suffix); any preview whose `response_metadata['http_status']` is 2xx with HTML `content_type` → landing page; `not_found` → unavailable/`gone`; `blocked` with http_status 401/403 → unavailable/`restricted`; `rate_limited`, `timeout`, `dns_failure`, `network_error` → inconclusive with that reason; `error` → inconclusive/`http_status`; anything else (including `metadata_only` and non-HTML `invalid_response`) → `None`.
  - `check_ranked_access(ranked: Iterable[RankedCandidate], *, client: PublicHTTPClient, previews: Iterable[DatasetPreview] = ()) -> tuple[RankedCandidate, ...]` — same order; position < 3 or `internet_archive` source → keep an existing non-`not_checked` access, else reuse a preview with matching `candidate_id`, else `check_candidate_access`; all others keep an existing non-`not_checked` access or get `AccessCheck(NOT_CHECKED, 'outside_checked_set', detail='Only the top three results and any Archive copy are checked per search.')`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_verification.py` (`six_ranked()` = `rank_candidates(SearchQuery(title='soil'), [datacite(f'https://repo.example/{i}.csv', doi=f'10.1234/{i}', titles=('Soil',)) for i in range(5)] + [archive candidate from Task 1 test])`, so the Archive candidate is last):

```python
def test_top_three_and_archive_are_checked_without_changing_identity():
    ranked, paths = six_ranked(), []
    with client(lambda r: paths.append(r.url.path) or httpx.Response(200, text='a,b\n1,2\n', headers={'Content-Type': 'text/csv'})) as c:
        checked = check_ranked_access(ranked, client=c)
    assert len(paths) == 4 and paths[-1].startswith('/web/20200102030405id_/')
    assert [r.access.status for r in checked[3:5]] == ['not_checked', 'not_checked']
    assert all(r.access.reason == 'outside_checked_set' for r in checked[3:5])
    assert [(r.candidate, r.score, r.status, r.explanation) for r in checked] == \
           [(r.candidate, r.score, r.status, r.explanation) for r in ranked]

def test_not_checked_result_is_rechecked_when_promoted():
    ranked = six_ranked()
    done = AccessCheck(AccessStatus.ACCESSIBLE_FILE, 'ok', url='https://repo.example/0.csv')
    prior = (replace(ranked[0], access=done), replace(ranked[1], access=AccessCheck(AccessStatus.NOT_CHECKED, 'outside_checked_set')), ranked[2])
    paths = []
    with client(lambda r: paths.append(r.url.path) or httpx.Response(404)) as c:
        checked = check_ranked_access(prior, client=c)
    assert checked[0].access == done and paths == ['/1.csv', '/2.csv']
    assert checked[1].access.status == 'unavailable'

def test_conclusive_samples_are_reused_and_ambiguous_ones_rechecked():
    ranked = six_ranked()[:3]
    ids = [candidate_id(r.candidate) for r in ranked]
    previews = (
        DatasetPreview('sampled', url='https://repo.example/0.csv', headers=('a', 'b'), rows=(('1', '2'),), bytes_read=8,
                       response_metadata={'http_status': 200, 'content_type': 'text/csv'}, candidate_id=ids[0]),
        DatasetPreview('invalid_response', url='https://repo.example/1.csv',
                       response_metadata={'http_status': 200, 'content_type': 'text/html; charset=utf-8'}, candidate_id=ids[1]),
        DatasetPreview('invalid_response', url='https://repo.example/2.csv',
                       response_metadata={'http_status': 200, 'content_type': 'application/octet-stream'}, candidate_id=ids[2]))
    paths = []
    with client(lambda r: paths.append(r.url.path) or httpx.Response(200, content=b'PAR1data')) as c:
        checked = check_ranked_access(ranked, client=c, previews=previews)
    assert [r.access.source for r in checked] == ['dataset_sample', 'dataset_sample', 'access_check']
    assert [r.access.status for r in checked] == ['accessible_file', 'accessible_landing_page', 'accessible_file']
    assert paths == ['/2.csv']
```

In `tests/test_discovery.py`:

```python
def test_discovery_attaches_access_checks_to_returned_candidates(self):
    def handler(request):
        host = request.headers['host']
        if host == 'archive.org':
            return httpx.Response(200, json={'archived_snapshots': {'closest': {'available': True, 'status': '200',
                'timestamp': '20200102030405', 'url': 'http://web.archive.org/web/20200102030405/https://old.example/soil.csv'}}})
        if host == 'api.datacite.org':
            return httpx.Response(200, json={'data': [record()], 'meta': {'total': 1}})
        if host == 'web.archive.org':
            return httpx.Response(200, content=b'\x1f\x8b' + b'\0' * 20)
        return httpx.Response(404)
    with PublicHTTPClient(transport=httpx.MockTransport(handler), resolver=lambda h, p: ['93.184.215.14']) as client:
        result = discover_datasets(SearchQuery(title='soil', original_url='https://old.example/soil.csv'), client=client)
    by_source = {r.candidate.source: r for r in result.candidates}
    self.assertEqual(by_source['internet_archive'].access.status, 'accessible_file')
    self.assertTrue(by_source['internet_archive'].access.derived_url)
    self.assertEqual(by_source['datacite'].access.status, 'unavailable')
    self.assertTrue(all(r.status != 'verified_exact_match' for r in result.candidates))
```

In `tests/test_dataset_workflow.py`:
- Extend `test_topic_search_has_no_fabricated_original_url_and_combines_ai`: `self.assertEqual(report.discovery.candidates[0].access.source, 'dataset_sample')` and the candidate's CSV URL was requested exactly once (`len([r for r in calls if r.method == 'GET' and r.headers['host'] == 'repository.example']) == 1`).
- Extend `test_uploaded_pdf_handoff_retains_prior_independent_hash_and_url_checks`: give `ranked[0]` an `access=AccessCheck(AccessStatus.ACCESSIBLE_FILE, 'ok', url=url)`, count GETs to `example.org` with path `/data.csv` during `lookup_uploaded_datasets`; assert 0 and `result.access == ranked[0].access`.
- Add:

```python
def test_old_snapshots_without_access_still_restore(self):
    from relink.history import HistoryStore, restore_snapshot
    report = run_recovery(SearchQuery(description='forest measurements'), client=self.client([]), settings=GeminiSettings(api_key='mock-only'))
    with tempfile.TemporaryDirectory() as folder:
        entry = HistoryStore(Path(folder) / 'h.json').add('recovery', 'forest', report)
    old = json.loads(json.dumps(entry.snapshot))
    for row in old['discovery']['candidates']: row.pop('access')
    restored = restore_snapshot(replace(entry, snapshot=old))
    self.assertIsNone(restored.discovery.candidates[0].access)
```

In `tests/test_app.py` `EngineUIIntegrationTests`: change each `assertEqual(len(self.requests), 3)` in `test_url_widgets_run_existing_engine_and_export_without_repeating_requests`, `test_native_pdf_upload_select_recover_and_remove_clears_report` and `test_changing_selected_pdf_link_clears_previous_results` to `5` with the comment `# current URL, DataCite, Archive API, plus one access check per candidate`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_verification.py tests/test_discovery.py tests/test_dataset_workflow.py tests/test_app.py -q`
Expected: FAIL — `check_ranked_access` missing; `access` is None; app request counts are 3.

- [ ] **Step 3: Implement** `access_from_preview` and `check_ranked_access`; in `discover_datasets` call `check_ranked_access(ranked, client=client, previews=assessment.previews)` after `assess_datasets`; in `combine_dataset_results` set each preserved item's `access` to the first non-`not_checked` access among its remembered records (else the best record's), then call `check_ranked_access` after `assess_datasets` the same way.

- [ ] **Step 4: Run the full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass. If any other existing test fails, stop and report it; do not loosen assertions other than the three request counts above.

- [ ] **Step 5: Commit**

```bash
git add relink/verification.py relink/recovery.py relink/dataset_ai.py tests/test_verification.py tests/test_discovery.py tests/test_dataset_workflow.py tests/test_app.py
git commit -m "feat: check top candidates' access on every dataset search"
```

---

### Task 3: Ranking gap tests

**Files:**
- Test: `tests/test_ranking.py` (create; pins existing behavior, no product change)

**Interfaces:**
- Consumes: `rank_candidates`, `SearchQuery`, `Candidate`, `MatchStatus` (existing).

- [ ] **Step 1: Write the tests**

```python
def test_missing_candidate_metadata_is_neutral():
    query = SearchQuery(title='forest soil', author='Ada Lovelace', institution='Penn State', year=2020)
    [result] = rank_candidates(query, [Candidate(source='datacite', doi='10.1234/a', titles=('Forest soil',))])
    points = {e.signal: e.points for e in result.explanation}
    assert points['author'] == 0 and points['institution'] == 0 and points['year'] == 0
    assert points['title'] == 30

def test_doi_agreement_with_conflicting_year_is_not_a_likely_match():
    query = SearchQuery(doi='10.1234/a', year=2020)
    [result] = rank_candidates(query, [Candidate(source='datacite', doi='10.1234/A', year=2015)])
    assert result.status == MatchStatus.UNVERIFIED_CANDIDATE
    assert {e.signal: e.points for e in result.explanation}['year'] == -5

def test_equal_scores_order_by_doi_then_url_then_source():
    query = SearchQuery(title='soil')
    rows = [Candidate(source='internet_archive', url='https://b.example/x', titles=('Soil',)),
            Candidate(source='datacite', url='https://a.example/x', titles=('Soil',)),
            Candidate(source='datacite', doi='10.1234/z', titles=('Soil',))]
    ordered = rank_candidates(query, rows)
    assert [r.candidate.url or r.candidate.doi for r in ordered] == ['https://a.example/x', 'https://b.example/x', '10.1234/z']
```

- [ ] **Step 2: Run**

Run: `.venv/bin/python -m pytest tests/test_ranking.py -q`
Expected: PASS (characterization). If one fails, the failure is a real ranking discrepancy with README's documented rules: stop and report it instead of changing ranking.

- [ ] **Step 3: Commit**

```bash
git add tests/test_ranking.py
git commit -m "test: pin neutral missing metadata, conflict and tie ordering"
```

---

### Task 4: Show access on candidate cards

**Files:**
- Modify: `relink/ui.py` (`_render_candidate`)
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: `RankedCandidate.access`, `AccessStatus`.
- Copy (exact): caption `Access check · separate from the match status`; labels — file `Downloadable file reachable` (+ ` (archived copy)` when `derived_url`), landing `Web page reachable · not a direct file`, unavailable/gone `Unavailable`, unavailable/restricted `Access restricted · may need sign-in or permission`, inconclusive `Inconclusive · <reason with underscores as spaces>`, metadata only `No link to check · metadata only`, not checked `Not checked · only the top three results and any Archive copy are checked per search`; facts line joins available `HTTP <code>`, content type, detected format, `<n> bytes advertised`, `first <n> bytes read`, `checked <checked_at>` with ` · `; then `detail`; for file/landing add `Reachable bytes are not compared with the original study's data.` Render all with `st.caption`/`st.text`, placed right after the match-status label. Render nothing when `access` is None.

- [ ] **Step 1: Write the failing test** (in `AppUITests`-style class using `mock_report`):

```python
def test_candidate_card_shows_access_separately_from_match_status(self):
    report = mock_report()
    row = report.discovery.candidates[0]
    access = AccessCheck(AccessStatus.ACCESSIBLE_FILE, 'ok', url='https://web.archive.org/web/1id_/x', http_status=200,
                         content_type='application/x-gzip', detected_format='gzip', bytes_read=8192, derived_url=True)
    report = replace(report, discovery=replace(report.discovery, candidates=(replace(row, access=access),)))
    with patch('relink.ui.run_recovery', return_value=report):
        self.app.run()
        self.app.text_input(key='original_url').set_value('https://example.org/data.csv').run()
        self.recover_button().click().run()
    texts = [t.value for t in self.app.text]
    self.assertIn('Downloadable file reachable (archived copy)', texts)
    self.assertIn("Reachable bytes are not compared with the original study's data.", texts)
    self.assertTrue(any('first 8192 bytes read' in t for t in texts))
    self.assertTrue(any(i.value == 'Unverified candidate' for i in self.app.info))
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_app.py -q -k access`
Expected: FAIL (label text absent).

- [ ] **Step 3: Implement** the access block in `_render_candidate` with the copy above (a small `_render_access_check(access)` helper in `relink/ui.py`).

- [ ] **Step 4: Run UI suites**

Run: `.venv/bin/python -m pytest tests/test_app.py tests/test_dataset_app.py tests/test_paper_app.py tests/test_gemini_app.py tests/test_navigation.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add relink/ui.py tests/test_app.py
git commit -m "feat: show candidate access checks on result cards"
```

---

### Task 5: Live check, docs and milestone record

**Files:**
- Create: `docs/readiness/access-live-mnist.json`, `docs/readiness/access-live-iris.json`, `docs/readiness/access-pytest.log`
- Modify: `README.md`, `PLAN.md`, `docs/READINESS.md`, `STATUS.md`

- [ ] **Step 1: Full verification**

Run: `.venv/bin/python -m pytest -q 2>&1 | tee docs/readiness/access-pytest.log && .venv/bin/python -m compileall -q app.py relink scripts tests && git diff --check`
Expected: all tests pass (record the exact counts), no compile errors, no whitespace errors.

- [ ] **Step 2: Explicit live check** (network outside the sandbox, public read-only requests, no Gemini — the CLI loads no key):

Run: `.venv/bin/python -m scripts.discover_datasets --url 'http://yann.lecun.com/exdb/mnist/train-images-idx3-ubyte.gz' > docs/readiness/access-live-mnist.json; echo exit=$?` and `.venv/bin/python -m scripts.discover_datasets --doi 10.24432/c56c76 > docs/readiness/access-live-iris.json; echo exit=$?`
Expected: JSON files containing each candidate's `access` block. Record whatever was observed (including failures); never substitute results.

- [ ] **Step 3: Update docs**
  - README: new "Access checks" section after "Ranking and match status" (statuses table, top-3 + Archive rule, 8 KiB/10 s bounds, raw-mode derivation, "reachable ≠ original data"); update the test counts to the Step 1 numbers.
  - PLAN.md: tick M4's two items, noting `tests/test_ranking.py` holds the gap cases and earlier ranking cases live in `tests/test_discovery.py`; add a one-line owner-authorized M4 note at the top with the spec path.
  - docs/READINESS.md: dated "Access verification — 2026-12-28" section with automated counts and the live outcomes, linking the two JSON files.
  - STATUS.md: new top section with progress, decisions (approach A, raw-mode, sample reuse), verification evidence, blockers (browser visual check of the new line still unverified), next steps.

- [ ] **Step 4: Commit**

```bash
git add README.md PLAN.md STATUS.md docs/READINESS.md docs/readiness/access-live-mnist.json docs/readiness/access-live-iris.json docs/readiness/access-pytest.log
git commit -m "docs: record access verification milestone and live checks"
```
