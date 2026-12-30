"""Run native PDF parsing in a disposable interpreter, without inherited secrets."""
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys

from relink.extraction import (MAX_PDF_BYTES, ExtractedLink, LinkOccurrence, PDFExtraction,
                               PDFExtractionError, TextPage, extract_pdf_links)


def read_paper(content: bytes) -> PDFExtraction:
    if len(content) > MAX_PDF_BYTES:
        raise PDFExtractionError('The PDF exceeds the 10 MB upload limit.')
    try:
        result = subprocess.run([sys.executable, '-m', 'relink.pdf_worker'], input=content,
            cwd=Path(__file__).resolve().parents[1], env={'PYTHONUTF8': '1'},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20, check=True)
        data = json.loads(result.stdout)
    except subprocess.TimeoutExpired as exc:
        raise PDFExtractionError('PDF extraction exceeded 20 seconds. Try a shorter paper.') from exc
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        raise PDFExtractionError('The PDF parser failed. Try a smaller or repaired PDF.') from exc
    if 'error' in data:
        raise PDFExtractionError(data['error'])
    links = tuple(ExtractedLink(link['url'], tuple(LinkOccurrence(**o) for o in link['occurrences']))
                  for link in data['links'])
    return PDFExtraction(data['page_count'], links, data['title'], data['has_text'],
                         tuple(data['warnings']), tuple(TextPage(**p) for p in data['pages']))


if __name__ == '__main__':
    if sys.platform.startswith('linux'):
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        payload = asdict(extract_pdf_links(sys.stdin.buffer.read(MAX_PDF_BYTES + 1)))
    except PDFExtractionError as exc:
        payload = {'error': str(exc)}
    print(json.dumps(payload))
