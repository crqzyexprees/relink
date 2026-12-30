"""Public repository fixtures and local files only. No live service calls."""
import hashlib
import json
import subprocess
from unittest.mock import patch

import httpx
import pymupdf
import pytest

from relink.dataset_ai import _column_evidence, combine_dataset_results
from relink.dataset_models import DatasetPreview
from relink.dataset_preview import preview_candidate
from relink.extraction import PDFExtractionError, TextPage
from relink.gemini import identify_and_discover
from relink.gemini_config import GeminiSettings
from relink.gemini_models import DatasetIdentification
from relink.models import Candidate, SearchQuery, SearchResult
from relink.pdf_worker import read_paper
from relink.providers.catalogs import CATALOGS, CatalogProvider
from relink.recovery import discover_datasets
from relink.providers.datacite import DataCiteProvider
from scripts.benchmark import measure
from scripts.check_mnist_labels import compare
from tests.test_app import AppTestBase, mock_report
from tests.test_datacite import record
from tests.test_dataset_preview import public_client
from tests.test_gemini import mention, response


URL = 'https://data.example/soil'
TABLE = URL + '.tsv/content'
ZENODO = {'hits': {'hits': [{'id': 1, 'title': 'Soil', 'doi': '10.1234/soil.v1',
    'metadata': {'resource_type': {'type': 'dataset'}, 'version': 'v1'},
    'links': {'self_html': URL}, 'files': [{'key': 'soil.tsv', 'links': {'self': TABLE}}]}]}}
RESPONSES = {
    'Zenodo': ZENODO,
    'Figshare': [{'title': 'Soil', 'defined_type': 3, 'url_public_html': URL}],
    'Harvard Dataverse': {'status': 'OK', 'data': {'items': [
        {'name': 'Soil', 'type': 'dataset', 'global_id': 'doi:10.1234/soil', 'url': URL}]}},
    'Hugging Face': [{'id': 'example/soil', 'sha': 'fixture'}],
    'GitHub': {'items': [{'full_name': 'example/soil', 'html_url': URL}]},
    'Kaggle': [{'title': 'Soil', 'url': URL, 'currentVersionNumber': 2}],
}


@pytest.mark.parametrize('name', CATALOGS)
def test_catalogs_only_use_returned_records_and_public_terms(name):
    def handler(request):
        assert request.headers['host'] == httpx.URL(CATALOGS[name]).host
        assert request.method == ('POST' if name == 'Figshare' else 'GET')
        assert 'private' not in str(request.url) and b'private' not in request.content
        return httpx.Response(200, json=RESPONSES[name])
    with public_client(handler) as client:
        result = CatalogProvider(client, name).discover(SearchQuery(original_url=URL + '.csv?private=123'))
    assert result.status == 'found'
    candidate, = result.candidates
    assert candidate.provenance[0].source == name
    assert candidate.url == ('https://huggingface.co/datasets/example/soil' if name == 'Hugging Face' else URL)
    assert candidate.verification_status == 'metadata_only'


def test_concurrent_sources_retain_errors_deduplicate_and_use_zenodo_file():
    def handler(request):
        host = request.headers['host']
        if host == 'api.datacite.org':
            assert request.extensions['timeout']['read'] == 25
            return httpx.Response(200, json={'data': [record(url=URL)]})
        if host == 'zenodo.org':
            return httpx.Response(200, json=ZENODO)
        if host == 'api.github.com':
            return httpx.Response(429, headers={'Retry-After': '60'})
        assert request.url.path == '/soil.tsv/content'
        return httpx.Response(200, text='soil_type\tdepth\nsand\t2\n')
    with public_client(handler) as client:
        result = discover_datasets(SearchQuery(title='soil', repositories=('Zenodo', 'GitHub')), client=client)
        assert result.status == 'partial'
        assert [p.status for p in result.providers] == ['found', 'found', 'rate_limited']
        assert result.providers[-1].retry_after == '60'
        item, = result.candidates
        assert len(item.candidate.provenance) == 2
        assert item.access.url == TABLE
        assert preview_candidate(item.candidate, client=client).headers == ('soil_type', 'depth')


@pytest.mark.parametrize(('data','status'), [
    ([], 'not_found'), ({}, 'invalid_response'), ([{'id': '../bad'}], 'invalid_response'),
    ([{'id': 'valid'}, None], 'partial')])
def test_catalog_response_validation(data, status):
    with public_client(lambda _: httpx.Response(200, json=data)) as client:
        assert CatalogProvider(client, 'Hugging Face').discover(SearchQuery(title='soil')).status == status


def test_late_page_and_repeated_names_keep_version_warnings_and_source_text():
    pages = [TextPage(i, 'introduction ' * 900) for i in range(1, 10)]
    pages.append(TextPage(10, 'We use SQuAD 1.1 and SQuAD 2.0 datasets.'))
    calls = []
    def handler(request):
        calls.append(request)
        if request.method == 'POST':
            assert 'SQuAD' in json.loads(request.content)['contents'][0]['parts'][0]['text']
            return httpx.Response(200, json=response([mention(page=10, version=v, quote=pages[-1].text.upper())
                                                      for v in ('1.1', '2.0')]))
        return httpx.Response(200, json={'data': [record(version='1.1')]})
    with public_client(handler) as client:
        found, groups = identify_and_discover(pages, client=client, settings=GeminiSettings('fixture'))
    assert found.mentions[0].quote == pages[-1].text
    assert len(groups) == 2 and len(calls) == 2
    assert groups[1].ranked[0].explanation[-1].signal == 'requested_version'


def test_rate_limit_skips_second_model_request_but_keeps_access():
    def handler(request):
        assert request.method == 'GET'
        return httpx.Response(200, content=b'ARROW1')
    with public_client(handler) as client:
        result = combine_dataset_results(SearchQuery(title='soil'), [SearchResult('found', 'fixture',
            (Candidate(url=URL),))], client=client, settings=GeminiSettings('fixture'),
            identification=DatasetIdentification('rate_limited', retry_after='60'))
    assert result.assessment.retry_after == '60'
    assert result.candidates[0].access.detected_format == 'arrow'


def test_column_evidence_has_page_numbers_and_rejects_substrings():
    sample = DatasetPreview('sampled', headers=('soil_type', 'rain', 'age'))
    pages = [TextPage(2, 'Soil type and rainfall'), TextPage(5, 'Age (years)')]
    assert _column_evidence(sample, pages).column_pages == {'soil_type': 2, 'age': 5}


def test_large_paper_and_parser_timeout():
    with pymupdf.open() as doc:
        for _ in range(120):
            page = doc.new_page()
        page.insert_text((50, 50), 'Dataset https://data.example/soil')
        content = doc.tobytes()
    assert read_paper(content).links[0].occurrences[0].page == 120
    with patch('relink.pdf_worker.subprocess.run', side_effect=subprocess.TimeoutExpired('worker', 20)):
        with pytest.raises(PDFExtractionError, match='20 seconds'):
            read_paper(content)


def test_benchmark_preserves_observed_outcomes():
    with patch('scripts.benchmark.run_recovery', return_value=mock_report()):
        case = measure('soil\t' + URL + '\tfixture')
    assert case['current']['http_status'] == 404
    assert case['candidates'][0]['access']['status'] == 'unavailable'


def test_followup_hash_requires_complete_payload():
    digest = hashlib.sha256(b'abc').hexdigest()
    with public_client(lambda _: httpx.Response(200, content=b'abc')) as client:
        assert compare(client, URL, 3, digest)['match']
        assert not compare(client, URL, 3, '0' * 64)['match']
    with public_client(lambda _: httpx.Response(206, content=b'abc', headers={'Content-Range':'bytes 0-2/8'})) as client:
        with pytest.raises(ValueError):
            compare(client, URL, 3, digest)


@pytest.mark.parametrize('status,doi,expected', [
    (500, '10.1234/soil.v1', 'partial'), (503, '10.1234/wrong', 'error'),
    (429, '10.1234/soil.v1', 'rate_limited')])
def test_exact_doi_fallback_keeps_search_failure_and_checks_identity(status, doi, expected):
    calls = []
    def handler(request):
        calls.append(request.url.path)
        if request.url.path == '/dois':
            return httpx.Response(status)
        assert request.url.path == '/dois/10.1234/soil.v1'
        return httpx.Response(200, json={'data': record(doi=doi)})
    with public_client(handler) as client:
        result = DataCiteProvider(client).discover(SearchQuery(doi='10.1234/soil.v1'))
    assert result.status == expected
    assert bool(result.candidates) == (expected == 'partial')
    assert len(calls) == (1 if status == 429 else 2)


def test_benchmark_artifacts_have_one_outcome_per_selected_input():
    from pathlib import Path
    folder = Path('docs/readiness')
    rows = [line.split('\t') for line in (folder / 'broken-links.tsv').read_text().splitlines()]
    observations = [json.loads(line) for line in (folder / 'broken-links.jsonl').read_text().splitlines()]
    assert len({row[1] for row in rows}) == len(rows) == 46
    assert rows == [[case['dataset'], case['url'], case['citation']] for case in observations]
    assert all(case['current']['http_status'] == 404 for case in observations)
    statuses = [item['access']['status'] for case in observations for item in case['candidates']]
    assert len(statuses) == 21 and statuses.count('accessible_file') == 13


class StandaloneAppTests(AppTestBase):
    def test_source_selection_waits_for_find_and_clears_stale_results(self):
        with patch('relink.ui.run_recovery', return_value=mock_report()) as run:
            self.app.run()
            self.app.text_input(key='original_url').set_value(URL).run()
            self.app.multiselect(key='dataset_repositories').select('Kaggle').run()
            run.assert_not_called()
            self.recover_button().click().run()
            assert not self.app.exception and 'report' in self.app.session_state
            assert run.call_args.args[0].repositories == ('Kaggle',)
            self.app.multiselect(key='dataset_repositories').select('Zenodo').run()
            assert 'report' not in self.app.session_state
            run.assert_called_once()
