"""Bounded access checks; these never verify dataset identity or preservation.

``check_current_url`` reports the original URL's HTTP status. Candidate checks
read at most a small prefix of one advertised address and classify what it
reached. Access results are kept apart from match status: a reachable file is
not evidence that its bytes are the study's dataset.
"""

from datetime import datetime, timezone
import re

from relink.identifiers import url_filename
from relink.models import AccessCheck, AccessStatus, Candidate, CurrentStatus
from relink.network import PublicHTTPClient, RequestFailure


ACCESS_PREFIX_BYTES = 8192
_WAYBACK = re.compile(r'https?://web\.archive\.org/web/([0-9]{14})(?:id_)?/(.+)')
_HTML_TYPES = ('text/html', 'application/xhtml+xml')
_TEXT_FORMATS = {'text/csv': 'csv', 'text/tab-separated-values': 'tsv'}
_SIGNATURES = ((b'\x1f\x8b', 'gzip'), (b'PK\x03\x04', 'zip'), (b'%PDF-', 'pdf'), (b'PAR1', 'parquet'),
               (b'\x89HDF\r\n\x1a\n', 'hdf5'), (b'CDF\x01', 'netcdf'), (b'CDF\x02', 'netcdf'),
               (b'BZh', 'bzip2'), (b'\xfd7zXZ\x00', 'xz'), (b'7z\xbc\xaf\x27\x1c', '7z'), (b'\x93NUMPY', 'npy'))
_DATA_EXTENSIONS = ('.csv', '.tsv', '.zip', '.gz', '.tgz', '.tar', '.bz2', '.xz', '.7z', '.parquet', '.h5',
                    '.hdf5', '.nc', '.npy', '.npz', '.json', '.xlsx', '.xls', '.txt', '.dat', '.mat')
_DERIVED_NOTE = ' Checked the Wayback raw-mode address derived from the API-reported capture.'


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


def raw_archive_url(url: str) -> str | None:
    """Wayback raw mode (``id_``) for an API-reported replay URL; never invents captures."""
    match = _WAYBACK.fullmatch(url) if isinstance(url, str) else None
    return f'https://web.archive.org/web/{match[1]}id_/{match[2]}' if match else None


def _target(candidate: Candidate) -> tuple[str | None, bool]:
    if candidate.source == 'internet_archive':
        replay = candidate.archived_url or candidate.url
        raw = raw_archive_url(replay)
        return (raw, True) if raw else (replay, False)
    for provenance in candidate.provenance:
        if provenance.source.casefold() != 'datacite' or not isinstance(provenance.metadata, dict):
            continue
        content = provenance.metadata.get('contentUrl')
        options = [content] if isinstance(content, str) else content if isinstance(content, (list, tuple)) else []
        for value in options:
            if isinstance(value, str) and value.strip():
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
    url, derived = _target(candidate)
    if not url:
        return AccessCheck(AccessStatus.METADATA_ONLY, 'no_url',
                           detail='No candidate address is available to check; metadata only.')
    checked_at = datetime.now(timezone.utc).isoformat()
    name = url_filename(url) or ''
    looks_like_file = name.casefold().endswith(_DATA_EXTENSIONS)
    note = _DERIVED_NOTE if derived else ''
    base = dict(url=url, looks_like_file_url=looks_like_file, derived_url=derived, checked_at=checked_at)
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
