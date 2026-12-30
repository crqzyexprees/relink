"""Explicit follow-up for the two small MNIST label files. No payload is saved."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from relink.network import PublicHTTPClient

# tensorflow/datasets v3.2.1, tensorflow_datasets/url_checksums/mnist.txt
REFERENCES = {
    'train-labels-idx1-ubyte.gz': (28881, '3552534a0a558bbed6aed32b30c495cca23d567ec52cac8be1a0730e8010255c'),
    't10k-labels-idx1-ubyte.gz': (4542, 'f7ae60f92e00ec6debd23a6088c31dbd2371eca3ffa0defaefb259924204aec6'),
}


def compare(client, url, size, expected):
    result = client.fetch_prefix(url)
    if (result.http_status not in (200, 206) or result.truncated or result.final_url != url
            or len(result.body) != size or result.headers.get('content-encoding', 'identity') != 'identity'):
        raise ValueError('Could not confirm complete, unchanged capture and expected length.')
    digest = hashlib.sha256(result.body).hexdigest()
    return dict(checked=datetime.now(timezone.utc).isoformat(), url=url, size=size,
                reference=expected, observed=digest, match=digest == expected)


if __name__ == '__main__':
    with PublicHTTPClient() as client:
        for line in Path('docs/readiness/broken-links.jsonl').read_text().splitlines():
            case = json.loads(line)
            name = case['url'].rsplit('/', 1)[-1]
            if case['dataset'] == 'mnist' and name in REFERENCES:
                print(json.dumps(compare(client, case['candidates'][0]['url'], *REFERENCES[name])))
