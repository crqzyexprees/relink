"""Explicit live check of the six optional repositories on the 46 broken links.

Each repository receives the same search terms the app sends for a URL query.
Requests for one repository run serially with a fixed gap and no retries; the
repositories run side by side. Prints one JSON observation per case and source.
Never imported by the app or tests.

    .venv/bin/python -m scripts.benchmark_repositories > /tmp/relink-repositories.jsonl
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from time import monotonic, sleep

from relink.models import SearchQuery
from relink.network import PublicHTTPClient
from relink.providers.catalogs import CATALOGS, CatalogProvider, _terms

# Seconds between requests to one service. GitHub allows 10 unauthenticated searches a minute.
GAPS = {'GitHub': 7.0, 'Harvard Dataverse': 3.0}
MANIFEST = Path('docs/readiness/broken-links.tsv')


def cases():
    for number, line in enumerate(MANIFEST.read_text().splitlines(), 1):
        dataset, url, _ = line.split('\t')
        yield number, dataset, url


def run_source(source):
    rows = []
    with PublicHTTPClient() as client:
        provider = CatalogProvider(client, source)
        for number, dataset, url in cases():
            query = SearchQuery(original_url=url)
            start = monotonic()
            result = provider.discover(query)
            rows.append(dict(
                case=number, dataset=dataset, url=url, source=source, terms=_terms(query),
                checked_at=datetime.now(timezone.utc).isoformat(), seconds=round(monotonic() - start, 2),
                status=result.status, http_status=result.http_status, detail=result.detail,
                retry_after=result.retry_after, warnings=list(result.warnings),
                candidates=[dict(title=c.titles[0] if c.titles else '', url=c.url, doi=c.doi, version=c.version,
                                 description=(c.descriptions[0][:300] if c.descriptions else ''))
                            for c in result.candidates]))
            sleep(GAPS.get(source, 1.5))
    return rows


if __name__ == '__main__':
    with ThreadPoolExecutor(max_workers=len(CATALOGS)) as pool:
        results = [row for rows in pool.map(run_source, CATALOGS) for row in rows]
    for row in sorted(results, key=lambda r: (r['case'], list(CATALOGS).index(r['source']))):
        print(json.dumps(row, ensure_ascii=False))
