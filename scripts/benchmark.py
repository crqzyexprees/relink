"""Explicit live URL benchmark. Print one public metadata observation per line."""
from dataclasses import asdict
import json
from pathlib import Path
from time import monotonic

from relink.models import SearchQuery
from relink.workflow import run_recovery


def measure(line):
    dataset, url, source = line.split('\t')
    start = monotonic()
    report = run_recovery(SearchQuery(original_url=url))
    return dict(dataset=dataset, url=url, citation=source, checked=report.generated_at,
                seconds=round(monotonic() - start, 2), current=asdict(report.current),
                providers=[dict(source=p.source, status=p.status, detail=p.detail,
                                http_status=p.http_status) for p in report.discovery.providers],
                candidates=[dict(url=r.candidate.url, doi=r.candidate.doi, titles=r.candidate.titles,
                                 status=r.status, evidence=r.candidate.evidence, access=asdict(r.access))
                            for r in report.discovery.candidates])


if __name__ == '__main__':
    for line in Path('docs/readiness/broken-links.tsv').read_text().splitlines():
        print(json.dumps(measure(line), ensure_ascii=False), flush=True)
