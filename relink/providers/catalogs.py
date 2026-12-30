"""Optional public repository searches. Only provider records supply locations."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re
from urllib.parse import urlsplit

import httpx

from relink.identifiers import normalize_doi
from relink.models import Candidate, CandidateProvenance, SearchResult
from relink.network import RequestFailure, validate_url


CATALOGS = {
    'Zenodo': 'https://zenodo.org/api/records',
    'Figshare': 'https://api.figshare.com/v2/articles/search',
    'Harvard Dataverse': 'https://dataverse.harvard.edu/api/search',
    'Hugging Face': 'https://huggingface.co/api/datasets',
    'GitHub': 'https://api.github.com/search/repositories',
    'Kaggle': 'https://www.kaggle.com/api/v1/datasets/list',
}
LIMIT = 5


def search_repositories(client, query, providers, repositories):
    """Keep source order deterministic and issue at most four independent calls at once."""
    sources = list(providers)
    if not repositories:
        return tuple(provider.discover(query) for provider in sources)
    sources.extend(CatalogProvider(client, name) for name in CATALOGS if name in repositories)
    with ThreadPoolExecutor(max_workers=4) as pool:
        return tuple(pool.map(lambda provider: provider.discover(query), sources))


def _terms(query):
    # Never forward URL query strings or fragments to keyword search providers.
    path = urlsplit(query.original_url).path.rstrip('/').rsplit('/', 1)[-1]
    if query.doi:
        return normalize_doi(query.doi)[:160]
    if not query.original_url:
        path = query.title or query.description
    text = re.sub(r'(?i)(?:\.tar)?\.(?:zip|gz|csv|tsv|json|bz2|tgz|tar)$', '', path)
    return ' '.join(re.findall(r'[^\W_]+', text)[:16])[:160]


def _record(source, row, query, stamp):
    title, doi = row.get('title'), row.get('doi')
    version = description = None
    files = []
    if source == 'Zenodo':
        meta = row['metadata']
        if meta['resource_type']['type'] != 'dataset':
            raise ValueError
        url = row['links'].get('self_html') or row['links']['html']
        version, description = meta.get('version'), meta.get('description')
        for file in row.get('files', [])[:20]:
            name, link = file.get('key'), file.get('links', {}).get('self')
            if isinstance(name, str) and isinstance(link, str):
                files.append([name, str(validate_url(link))])
    elif source == 'Figshare':
        if row['defined_type'] != 3:
            raise ValueError
        url = row['url_public_html']
    elif source == 'Harvard Dataverse':
        if row['type'] != 'dataset':
            raise ValueError
        title, url = row['name'], row['url']
        doi, description = row.get('global_id'), row.get('description')
    elif source == 'Hugging Face':
        title = row['id']
        if not re.fullmatch(r'[\w-][\w.-]*(?:/[\w-][\w.-]*)?', title, re.ASCII):
            raise ValueError
        url = 'https://huggingface.co/datasets/' + title
        description = row.get('description')
    elif source == 'GitHub':
        title, url, description = row['full_name'], row['html_url'], row.get('description')
    else:
        url, version, description = row['url'], row.get('currentVersionNumber'), row.get('subtitle')
    if not isinstance(title, str) or not title.strip():
        raise ValueError
    url = str(validate_url(url))
    doi = normalize_doi(doi)
    version = str(version)[:160] if type(version) in (int, str) else None
    metadata = {'title': title[:500], 'version': version, 'files': files}
    evidence = ('GitHub repository search result. The repository may contain only code.'
                if source == 'GitHub' else f'{source} returned a dataset listing.')
    return Candidate(original_url=query.original_url, source=source, retrieved_at=stamp, url=url,
        titles=(title[:500],), doi=doi, version=version, evidence=(evidence,),
        descriptions=(description[:2000],) if isinstance(description, str) and description else (),
        filenames=tuple(name for name, _ in files),
        provenance=(CandidateProvenance(source, url, doi, str(row.get('id') or url), stamp, metadata),))


class CatalogProvider:
    def __init__(self, client, source):
        self.client, self.source = client, source

    def discover(self, query):
        source = self.source
        text = _terms(query)
        if not text:
            return SearchResult('not_applicable', source, detail='No searchable name or filename.')
        params = {
            'Zenodo': dict(q=text, type='dataset', size=LIMIT),
            'Figshare': dict(search_for=text, item_type=3, limit=LIMIT),
            'Harvard Dataverse': dict(q=text, type='dataset', per_page=LIMIT),
            'Hugging Face': dict(search=text, limit=LIMIT),
            'GitHub': dict(q=text + ' dataset', per_page=LIMIT),
            'Kaggle': dict(search=text, page=1),
        }[source]
        url = CATALOGS[source]
        try:
            if source == 'Figshare':
                response = self.client.post_json(url, params)
            else:
                url = str(httpx.URL(url, params=params))
                response = self.client.fetch(url, read_body=True)
        except RequestFailure as exc:
            return SearchResult(exc.status, source, detail=exc.detail, query_url=url)
        code = response.http_status
        if code != 200:
            limited = code == 429 or (code == 403 and response.headers.get('x-ratelimit-remaining') == '0')
            return SearchResult('rate_limited' if limited else 'error', source, http_status=code,
                detail=f'{source} returned HTTP {code}.', retry_after=response.headers.get('retry-after'), query_url=url)
        warnings, candidates = [], []
        try:
            data = json.loads(response.body)
            if source == 'Zenodo':
                data = data['hits']['hits']
            elif source == 'Harvard Dataverse':
                if data['status'] != 'OK':
                    raise ValueError
                data = data['data']['items']
            elif source == 'GitHub':
                if data.get('incomplete_results'):
                    warnings.append('GitHub reported incomplete results.')
                data = data['items']
            if not isinstance(data, list):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return SearchResult('invalid_response', source, detail='Malformed repository response.', query_url=url)
        stamp = datetime.now(timezone.utc).isoformat()
        for index, row in enumerate(data[:LIMIT], 1):
            try:
                candidates.append(_record(source, row, query, stamp))
            except (ValueError, KeyError, TypeError, AttributeError):
                warnings.append(f'Ignored invalid repository record {index}.')
        status = ('partial' if warnings else 'found') if candidates else ('invalid_response' if warnings else 'not_found')
        return SearchResult(status, source, tuple(candidates), f'Repository keyword search for “{text}”.',
                            code, query_url=url, truncated=len(data) >= LIMIT, warnings=tuple(warnings))
