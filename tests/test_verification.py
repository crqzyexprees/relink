"""Bounded candidate access checks: what a link reaches, never dataset identity."""
from dataclasses import replace
import socket
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
import pytest

from relink.dataset_models import DatasetPreview
from relink.identifiers import candidate_id
from relink.models import AccessCheck, AccessStatus, Candidate, CandidateProvenance, SearchQuery
from relink.network import PublicHTTPClient
from relink.ranking import rank_candidates
from relink.dataset_preview import preview_candidate
from relink.verification import access_from_preview, capture_timestamp, check_candidate_access, check_ranked_access


PUBLIC_IP = '93.184.215.14'
REPLAY = 'http://web.archive.org/web/20200102030405/https://example.org/data.csv'


@pytest.fixture(autouse=True)
def no_live_dns():
    with patch('socket.getaddrinfo', side_effect=AssertionError('Live DNS in offline test')):
        yield


def client(handler, resolver=None):
    return PublicHTTPClient(transport=httpx.MockTransport(handler),
                            resolver=resolver or (lambda host, port: [PUBLIC_IP]))


def datacite(url, **kwargs):
    return Candidate(**({'source': 'datacite', 'doi': '10.1234/x', 'url': url} | kwargs))


def archive_candidate():
    return Candidate('https://example.org/data.csv', REPLAY, '20200102030405', 'internet_archive', url=REPLAY,
                     verification_status='archive_metadata_only')


def test_capture_timestamp_reads_only_wayback_replay_addresses():
    assert capture_timestamp('http://web.archive.org/web/20200102030405/https://example.org/data.csv?v=2') == '20200102030405'
    assert capture_timestamp('https://web.archive.org/web/20200102030405id_/https://example.org/a') == '20200102030405'
    assert capture_timestamp('https://example.org/web/20200102030405/https://x.org/') is None
    assert capture_timestamp('https://web.archive.org/web/2020/https://x.org/') is None


def test_file_detected_from_leading_bytes_with_advertised_size():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(206, content=b'\x1f\x8b' + b'\0' * 8190,
                              headers={'Content-Range': 'bytes 0-8191/9912422', 'Content-Type': 'application/x-gzip'})

    with client(handler) as c:
        result = check_candidate_access(datacite('https://files.example/train.gz'), client=c)
    assert result.status == AccessStatus.ACCESSIBLE_FILE and result.reason == 'ok'
    assert (result.detected_format, result.advertised_bytes, result.bytes_read, result.http_status) == \
        ('gzip', 9912422, 8192, 206)
    assert requests[0].headers['Range'] == 'bytes=0-8191' and len(requests) == 1
    assert result.checked_at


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
    def slow(request):
        raise httpx.ReadTimeout('slow', request=request)

    with client(slow) as c:
        result = check_candidate_access(datacite('https://repo.example/a.csv'), client=c)
    assert (result.status, result.reason) == ('inconclusive', 'timeout')

    def no_dns(host, port):
        raise socket.gaierror(socket.EAI_NONAME, 'fixture')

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
    assert result.final_url == 'https://cdn.example/data.csv'
    assert result.redirects == ('https://cdn.example/data.csv',)
    assert result.status == 'accessible_file' and result.detected_format == 'csv'
    assert hosts == ['repo.example', 'cdn.example']

    with client(lambda r: httpx.Response(302, headers={'Location': 'https://10.0.0.1/x'})) as c:
        blocked = check_candidate_access(datacite('https://repo.example/data.csv'), client=c)
    assert (blocked.status, blocked.reason) == ('inconclusive', 'blocked')


def test_read_is_capped_when_server_ignores_range():
    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(30):
                yield b'x' * 4096

    with client(lambda r: httpx.Response(200, stream=Stream(), headers={'Content-Length': '122880'})) as c:
        result = check_candidate_access(datacite('https://repo.example/big.dat'), client=c)
    assert result.bytes_read == 8192 and result.advertised_bytes == 122880
    assert result.status == 'accessible_file'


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
    with client(lambda r: hosts.append(r.headers['host']) or httpx.Response(
            200, text='a,b\n', headers={'Content-Type': 'text/csv'})) as c:
        result = check_candidate_access(candidate, client=c)
    assert result.url == 'https://files.example/soil.csv' and hosts == ['files.example']
    assert result.archived_copy is False


def test_archive_candidate_checks_the_reported_capture():
    seen = []
    with client(lambda r: seen.append(r.url.path) or httpx.Response(200, content=b'PK\x03\x04rest')) as c:
        result = check_candidate_access(archive_candidate(), client=c)
    assert seen == ['/web/20200102030405/https://example.org/data.csv']
    assert result.archived_copy is True and result.detected_format == 'zip' and result.url == REPLAY


def test_redirect_to_a_different_capture_is_inconclusive():
    def handler(request):
        if request.url.path.startswith('/web/20200102030405/'):
            return httpx.Response(302, headers={'Location': 'https://web.archive.org/web/20200306100820/https://example.org/data.csv'})
        return httpx.Response(404, text='<html>Not Found</html>', headers={'Content-Type': 'text/html'})
    with client(handler) as c:
        result = check_candidate_access(archive_candidate(), client=c)
    assert (result.status, result.reason, result.http_status) == ('inconclusive', 'different_capture', 404)
    assert '20200306100820' in result.detail and '20200102030405' in result.detail


def test_same_capture_scheme_upgrade_is_followed_normally():
    def handler(request):
        if request.url.scheme == 'http':
            return httpx.Response(302, headers={'Location': REPLAY.replace('http://', 'https://', 1)})
        return httpx.Response(200, text='<!doctype html><p>Moved</p>', headers={'Content-Type': 'text/html'})
    with client(handler) as c:
        result = check_candidate_access(archive_candidate(), client=c)
    assert result.status == 'accessible_landing_page' and result.looks_like_file_url is True


def six_ranked():
    rows = [datacite(f'https://repo.example/{i}.csv', doi=f'10.1234/{i}', titles=('Soil',)) for i in range(5)]
    return tuple(rank_candidates(SearchQuery(title='soil'), rows + [archive_candidate()]))


def csv_response(request):
    return httpx.Response(200, text='a,b\n1,2\n', headers={'Content-Type': 'text/csv'})


def test_top_three_and_archive_are_checked_without_changing_identity():
    ranked, paths = six_ranked(), []
    assert ranked[-1].candidate.source == 'internet_archive'
    with client(lambda r: paths.append(r.url.path) or csv_response(r)) as c:
        checked = check_ranked_access(ranked, client=c)
    assert len(paths) == 4 and paths[-1].startswith('/web/20200102030405/')
    assert [r.access.status for r in checked[3:5]] == ['not_checked', 'not_checked']
    assert all(r.access.reason == 'outside_checked_set' for r in checked[3:5])
    assert [r.access.status for r in checked[:3]] == ['accessible_file'] * 3
    assert [(r.candidate, r.score, r.status, r.explanation) for r in checked] == \
           [(r.candidate, r.score, r.status, r.explanation) for r in ranked]


def test_not_checked_result_is_rechecked_when_promoted():
    ranked = six_ranked()
    done = AccessCheck(AccessStatus.ACCESSIBLE_FILE, 'ok', url='https://repo.example/0.csv')
    prior = (replace(ranked[0], access=done),
             replace(ranked[1], access=AccessCheck(AccessStatus.NOT_CHECKED, 'outside_checked_set')), ranked[2])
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
    assert checked[0].access.detected_format == 'csv'
    assert paths == ['/2.csv']


def test_archive_candidates_never_reuse_samples():
    archive = archive_candidate()
    ranked = tuple(rank_candidates(SearchQuery(original_url='https://example.org/data.csv'), [archive]))
    preview = DatasetPreview('sampled', url='https://web.archive.org/web/20200306100820/https://example.org/data.csv',
                             headers=('a', 'b'), rows=(('1', '2'),), bytes_read=8, candidate_id=candidate_id(archive),
                             response_metadata={'http_status': 200, 'content_type': 'text/csv'})
    for redirected, expected in ((True, ('inconclusive', 'different_capture')), (False, ('accessible_file', 'ok'))):
        def handler(request):
            if redirected and request.url.path.startswith('/web/20200102030405/'):
                return httpx.Response(302, headers={
                    'Location': 'https://web.archive.org/web/20200306100820/https://example.org/data.csv'})
            return httpx.Response(200, text='a,b\n1,2\n', headers={'Content-Type': 'text/csv'})
        with client(handler) as c:
            [checked] = check_ranked_access(ranked, client=c, previews=(preview,))
        assert (checked.access.status, checked.access.reason) == expected
        assert checked.access.source == 'access_check' and checked.access.archived_copy is True


def test_reported_capture_with_explicit_default_port_is_still_guarded():
    reported = 'http://web.archive.org:80/web/20200102030405/https://example.org/data.csv'
    candidate = replace(archive_candidate(), archived_url=reported, url=reported)

    def handler(request):
        if request.url.path.startswith('/web/20200102030405/'):
            return httpx.Response(302, headers={'Location': 'https://web.archive.org/web/20200306100820/https://example.org/data.csv'})
        return httpx.Response(200, content=b'PK\x03\x04rest')
    with client(handler) as c:
        result = check_candidate_access(candidate, client=c)
    assert (result.status, result.reason) == ('inconclusive', 'different_capture')


@pytest.mark.parametrize('content,checked_host', [
    (['s3://bucket/soil.csv', 'ftp://files.example/soil.csv'], 'repo.example'),
    (['s3://bucket/soil.csv', 'https://files.example/soil.csv'], 'files.example'),
])
def test_only_web_content_urls_are_checked(content, checked_host):
    hosts = []
    candidate = datacite('https://repo.example/record/7', provenance=(CandidateProvenance('datacite',
        'https://repo.example/record/7', metadata={'contentUrl': content}),))
    with client(lambda r: hosts.append(r.headers['host']) or httpx.Response(
            200, text='a,b\n', headers={'Content-Type': 'text/csv'})) as c:
        result = check_candidate_access(candidate, client=c)
    assert hosts == [checked_host] and result.status == 'accessible_file'


def test_metadata_only_result_is_rechecked_once_an_address_exists():
    ranked = six_ranked()
    stale = (replace(ranked[0], access=AccessCheck(AccessStatus.METADATA_ONLY, 'no_url')),)
    paths = []
    with client(lambda r: paths.append(r.url.path) or csv_response(r)) as c:
        [checked] = check_ranked_access(stale, client=c)
    assert paths == [urlsplit(ranked[0].candidate.url).path]
    assert checked.access.status == 'accessible_file'


def test_reused_sample_keeps_requested_address_tsv_format_and_size():
    def handler(request):
        if request.headers['host'] == 'repo.example':
            return httpx.Response(302, headers={'Location': 'https://cdn.example/blob/8f3a'})
        return httpx.Response(200, content=b'a\tb\n1\t2\n',
                              headers={'Content-Type': 'application/octet-stream', 'Content-Length': '8'})
    with client(handler) as c:
        sample = preview_candidate(datacite('https://repo.example/soil.tsv'), client=c)
    assert sample.status == 'sampled'
    access = access_from_preview(sample)
    assert (access.url, access.final_url) == ('https://repo.example/soil.tsv', 'https://cdn.example/blob/8f3a')
    assert (access.detected_format, access.advertised_bytes) == ('tsv', 8)


@pytest.mark.parametrize('code,reason', [(503, 'server_error'), (418, 'http_status')])
def test_reused_sample_http_errors_keep_their_reason(code, reason):
    with client(lambda r: httpx.Response(code)) as c:
        sample = preview_candidate(datacite('https://repo.example/soil.csv'), client=c)
    access = access_from_preview(sample)
    assert (access.status, access.reason, access.http_status) == ('inconclusive', reason, code)
