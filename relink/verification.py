"""Bounded access checks; these never verify dataset identity or preservation.

``check_current_url`` reports the original URL's HTTP status. Candidate checks
read at most a small prefix of one advertised address and classify what it
reached. Access results are kept apart from match status: a reachable file is
not evidence that its bytes are the study's dataset.
"""

from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime, timezone
import re

from relink.dataset_models import DatasetPreview
from relink.identifiers import candidate_id, capture_timestamp, url_filename
from relink.models import AccessCheck, AccessStatus, Candidate, CurrentStatus, RankedCandidate
from relink.network import PublicHTTPClient, RequestFailure


ACCESS_PREFIX_BYTES = 8192
CHECKED_TOP_RESULTS = 3
_HTML_TYPES = ('text/html', 'application/xhtml+xml')
_TEXT_FORMATS = {'text/csv': 'csv', 'text/tab-separated-values': 'tsv'}
_SIGNATURES = ((b'\x1f\x8b', 'gzip'), (b'PK\x03\x04', 'zip'), (b'%PDF-', 'pdf'), (b'PAR1', 'parquet'),
               (b'\x89HDF\r\n\x1a\n', 'hdf5'), (b'CDF\x01', 'netcdf'), (b'CDF\x02', 'netcdf'),
               (b'BZh', 'bzip2'), (b'\xfd7zXZ\x00', 'xz'), (b'7z\xbc\xaf\x27\x1c', '7z'), (b'\x93NUMPY', 'npy'),
               (b'SQLite format 3\x00', 'sqlite'), (b'ARROW1', 'arrow'), (b'Obj\x01', 'avro'),
               (b'ORC', 'orc'), (b'\x28\xb5\x2f\xfd', 'zstd'))
_DATA_EXTENSIONS = ('.csv', '.tsv', '.zip', '.gz', '.tgz', '.tar', '.bz2', '.xz', '.7z', '.parquet', '.h5',
                    '.hdf5', '.nc', '.npy', '.npz', '.json', '.xlsx', '.xls', '.txt', '.dat', '.mat',
                    '.avro', '.arrow', '.orc', '.sqlite', '.zst')
_ARCHIVE_NOTE = ' Checked the capture address reported by the Internet Archive availability API.'


def check_current_url(url: str, client: PublicHTTPClient) -> CurrentStatus:
    try:
        response = client.fetch(url)
    except RequestFailure as exc:
        return CurrentStatus(exc.status, exc.url, redirects=exc.redirects, detail=exc.detail)
    code = response.http_status
    status = {404: 'not_found', 403: 'forbidden', 429: 'rate_limited'}.get(code)
    if status is None:
        status = 'working' if 200 <= code < 300 else 'http_error'
    return CurrentStatus(
        status, response.final_url, code, response.redirects,
        response.headers.get('retry-after') if code == 429 else None,
        'HTTP access status only; response body and dataset identity were not checked.',
    )


def _target(candidate: Candidate) -> tuple[str | None, bool]:
    if candidate.source == 'internet_archive':
        # The API-reported replay address as returned. Wayback raw mode (id_) can
        # redirect to a different capture, so no address is rewritten here.
        return candidate.archived_url or candidate.url, True
    for provenance in candidate.provenance:
        if provenance.source == 'Zenodo' and isinstance(provenance.metadata, dict):
            files = provenance.metadata.get('files')
            if isinstance(files, list) and files and isinstance(files[0], list) and len(files[0]) == 2:
                return files[0][1], False
        if provenance.source.casefold() != 'datacite' or not isinstance(provenance.metadata, dict):
            continue
        content = provenance.metadata.get('contentUrl')
        options = [content] if isinstance(content, str) else content if isinstance(content, (list, tuple)) else []
        for value in options:
            # s3://, ftp:// and similar links cannot be checked; fall back to the record page.
            if isinstance(value, str) and value.strip().casefold().startswith(('https://', 'http://')):
                return value.strip(), False
    return candidate.url or candidate.archived_url, False


def _looks_html(body: bytes) -> bool:
    head = body[:1024]
    if head.startswith(b'\xef\xbb\xbf'):
        head = head[3:]
    head = head.lstrip(b' \t\r\n').lower()
    return head.startswith((b'<!doctype html', b'<html')) or (head.startswith(b'<') and b'<html' in head)


def _format(body: bytes, content_type: str) -> str:
    for signature, name in _SIGNATURES:
        if body.startswith(signature):
            return name
    if body[257:262] == b'ustar':
        return 'tar'
    return _TEXT_FORMATS.get(content_type, '')


def _advertised(headers, code: int) -> int | None:
    if code == 206:
        match = re.search(r'/([0-9]{1,20})$', headers.get('content-range', ''))
        return int(match[1]) if match else None
    length = headers.get('content-length', '')
    return int(length) if length.isdigit() else None


def check_candidate_access(candidate: Candidate, *, client: PublicHTTPClient) -> AccessCheck:
    """Read at most 8 KiB from one candidate address and classify the response.

    No retries. Redirects are revalidated by the client. The result describes
    reachability only and never changes the candidate's match status.
    """
    url, archived = _target(candidate)
    if not url:
        return AccessCheck(AccessStatus.METADATA_ONLY, 'no_url',
                           detail='No candidate address is available to check; metadata only.')
    checked_at = datetime.now(timezone.utc).isoformat()
    name = url_filename(url) or ''
    looks_like_file = name.casefold().endswith(_DATA_EXTENSIONS)
    note = _ARCHIVE_NOTE if archived else ''
    base = dict(url=url, looks_like_file_url=looks_like_file, archived_copy=archived, checked_at=checked_at)
    try:
        result = client.fetch_prefix(url, max_bytes=ACCESS_PREFIX_BYTES)
    except RequestFailure as exc:
        return AccessCheck(AccessStatus.INCONCLUSIVE, exc.status, final_url=exc.url, http_status=exc.http_status,
                           redirects=exc.redirects, detail=exc.detail + note, **base)
    code = result.http_status
    content_type = result.headers.get('content-type', '')[:200]
    main_type = content_type.split(';', 1)[0].strip().casefold()
    facts = dict(final_url=result.final_url, http_status=code, content_type=content_type,
                 redirects=result.redirects, **base)
    reported, landed = capture_timestamp(url), capture_timestamp(result.final_url)
    if archived and reported and landed != reported:
        # Never describe another capture as if it were the one the API reported.
        return AccessCheck(AccessStatus.INCONCLUSIVE, 'different_capture',
                           detail=f'The Internet Archive redirected to a different capture ({landed or "outside the archive"}); '
                                  f'the reported capture ({reported}) was not checked.', **facts)
    if code in (404, 410):
        return AccessCheck(AccessStatus.UNAVAILABLE, 'gone', detail=f'HTTP {code}: nothing is served at this address.' + note, **facts)
    if code in (401, 403):
        return AccessCheck(AccessStatus.UNAVAILABLE, 'restricted',
                           detail=f'HTTP {code}: access is restricted; it may need sign-in or permission.' + note, **facts)
    if code == 429:
        return AccessCheck(AccessStatus.INCONCLUSIVE, 'rate_limited', retry_after=result.headers.get('retry-after'),
                           detail='HTTP 429: rate limited; no automatic retry.' + note, **facts)
    if not 200 <= code < 300:
        reason = 'server_error' if code >= 500 else 'http_status'
        return AccessCheck(AccessStatus.INCONCLUSIVE, reason, detail=f'HTTP {code}: availability is unknown.' + note, **facts)
    body = result.body
    if not body:
        return AccessCheck(AccessStatus.INCONCLUSIVE, 'empty_response', advertised_bytes=_advertised(result.headers, code),
                           detail='The server answered successfully but sent no bytes.' + note, **facts)
    sized = dict(advertised_bytes=_advertised(result.headers, code), bytes_read=len(body))
    if main_type in _HTML_TYPES or _looks_html(body):
        detail = ('The address looks like a data file but returned a web page.' if looks_like_file
                  else 'The address returned a web page, not a direct file.')
        return AccessCheck(AccessStatus.ACCESSIBLE_LANDING_PAGE, 'ok', detail=detail + note, **sized, **facts)
    return AccessCheck(AccessStatus.ACCESSIBLE_FILE, 'ok', detected_format=_format(body, main_type),
                       detail=f'A non-HTML resource answered; only the first {len(body)} bytes were read.' + note,
                       **sized, **facts)


def access_from_preview(preview: DatasetPreview) -> AccessCheck | None:
    """Reuse a conclusive sample fetch; None means the sample cannot answer access."""
    metadata = preview.response_metadata if isinstance(preview.response_metadata, dict) else {}
    code = metadata.get('http_status')
    code = code if type(code) is int else None
    content_type = metadata.get('content_type', '')
    content_type = content_type if isinstance(content_type, str) else ''
    main_type = content_type.split(';', 1)[0].strip().casefold()
    redirects = metadata.get('redirects', ())
    redirects = tuple(r for r in redirects if isinstance(r, str)) if isinstance(redirects, (list, tuple)) else ()
    requested = metadata.get('requested_url')
    requested = requested if isinstance(requested, str) and requested else preview.url
    sizes = {name: metadata.get(key) for name, key in (('content-range', 'content_range'), ('content-length', 'content_length'))
             if isinstance(metadata.get(key), str)}
    base = dict(url=requested, final_url=preview.url, http_status=code, content_type=content_type,
                bytes_read=preview.bytes_read, redirects=redirects, source='dataset_sample',
                checked_at=preview.retrieved_at, looks_like_file_url=True,
                advertised_bytes=_advertised(sizes, code) if code is not None else None)
    if preview.status == 'sampled':
        # The sample chose its delimiter from the requested address, which a redirect may not repeat.
        path = (url_filename(requested.removesuffix('/content')) or '').casefold()
        return AccessCheck(AccessStatus.ACCESSIBLE_FILE, 'ok', detected_format='tsv' if path.endswith('.tsv') else 'csv',
                           detail='The dataset sample read a CSV/TSV prefix from this address.', **base)
    if code is not None and 200 <= code < 300 and main_type in _HTML_TYPES:
        return AccessCheck(AccessStatus.ACCESSIBLE_LANDING_PAGE, 'ok',
                           detail='The address looks like a data file but returned a web page.', **base)
    if preview.status == 'not_found':
        return AccessCheck(AccessStatus.UNAVAILABLE, 'gone', detail=f'HTTP {code}: nothing is served at this address.', **base)
    if preview.status == 'blocked' and code in (401, 403):
        return AccessCheck(AccessStatus.UNAVAILABLE, 'restricted',
                           detail=f'HTTP {code}: access is restricted; it may need sign-in or permission.', **base)
    if preview.status in ('rate_limited', 'timeout', 'dns_failure', 'network_error'):
        retry_after = metadata.get('retry_after') if isinstance(metadata.get('retry_after'), str) else None
        return AccessCheck(AccessStatus.INCONCLUSIVE, preview.status, retry_after=retry_after,
                           detail='The dataset sample request did not complete; no automatic retry.', **base)
    if preview.status == 'error':
        reason = 'server_error' if code is not None and code >= 500 else 'http_status'
        return AccessCheck(AccessStatus.INCONCLUSIVE, reason, detail=f'HTTP {code}: availability is unknown.', **base)
    return None


def check_ranked_access(ranked: Iterable[RankedCandidate], *, client: PublicHTTPClient,
                        previews: Iterable[DatasetPreview] = ()) -> tuple[RankedCandidate, ...]:
    """Check the top results and any Archive capture once; order and identity are unchanged."""
    samples = {}
    for preview in previews:
        if preview is not None and preview.candidate_id:
            samples.setdefault(preview.candidate_id, preview)
    checked = []
    for position, item in enumerate(ranked):
        # A carried "no address" result goes stale once a merged record supplies one.
        existing = item.access if item.access and item.access.status not in (
            AccessStatus.NOT_CHECKED, AccessStatus.METADATA_ONLY) else None
        if existing is not None:
            checked.append(item)
        elif position < CHECKED_TOP_RESULTS or item.candidate.source == 'internet_archive':
            # Archive samples follow Wayback redirects without the capture guard,
            # so an Archive capture always gets its own guarded check.
            archived = item.candidate.source == 'internet_archive'
            preview = None if archived else samples.get(candidate_id(item.candidate))
            access = access_from_preview(preview) if preview is not None else None
            checked.append(replace(item, access=access or check_candidate_access(item.candidate, client=client)))
        else:
            checked.append(replace(item, access=AccessCheck(AccessStatus.NOT_CHECKED, 'outside_checked_set',
                detail='Only the top three results and any Archive copy are checked per search.')))
    return tuple(checked)
