# Broken dataset links, 30 December 2026

ReLink checked **46 distinct file URLs across 21 loader or manifest names** between
20:38 and 20:43 UTC. All 46 returned HTTP 404, including after any redirects.
The unit is a URL. Multiple splits can come from one dataset or host.

| Outcome | Cases | Share of all 46 |
| --- | ---: | ---: |
| Candidate with the requested URL and capture time | 21 | 45.7% |
| Reachable file prefix with the expected format | 13 | 28.3% |
| Full file matched an independent SHA-256 in a separate check | 2 | 4.3% |
| Web page at an expected file address | 1 | 2.2% |
| Capture check timed out | 7 | 15.2% |
| No candidate, both sources completed | 12 | 26.1% |
| No candidate, at least one source failed | 13 | 28.3% |

The 21 leads include all file, web page and replay timeout cases. Mean search time was 13.74 seconds per URL,
median 16.07 seconds. These figures cover the default DataCite and Internet
Archive paths with Gemini off, before extending the DataCite timeout from 15
seconds for keyword and URL searches. The six optional repositories were excluded.

**What can we call recovered?** Two files have positive byte-level identification,
a lower bound of 2/46. Both were MNIST label splits. Only those two had full
hash checks, so an overall identification accuracy or false-positive rate for
the other files cannot be estimated. Treating every likely match as a usable file
would give at least one false lead among 21 (4.8%). The access check correctly
flagged that case as HTML. No automatic exact matches were claimed.

## Selection and reproduction

We screened public file URLs in [torchtext v0.10.0](https://github.com/pytorch/text/tree/v0.10.0/torchtext/datasets),
[torchvision v0.8.2](https://github.com/pytorch/vision/tree/v0.8.2/torchvision/datasets)
and [TensorFlow Datasets v3.2.1](https://github.com/tensorflow/datasets/tree/v3.2.1/tensorflow_datasets/url_checksums).
Older machine learning loaders provide concrete historical paths and expected formats.
We included additional splits from affected manifests and excluded status JSON,
timeouts, DNS errors, restrictions and working redirects from the 404 cohort.
This convenience sample overrepresents older machine learning archives.

The [input manifest](readiness/broken-links.tsv) gives each URL and its source.
The [observations](readiness/broken-links.jsonl) preserve UTC times, original HTTP
outcomes, independent provider results, candidate URLs, evidence and access checks.
Line numbers correspond across both files. Cases 1–8 ran serially, then up to three
cases ran concurrently. To repeat serially on a network-enabled host, run
`.venv/bin/python -m scripts.benchmark > /tmp/relink-benchmark.jsonl`.
The current app uses revised timeouts. Services and available captures can change.

For related research, see the [CoNLL chunking task](https://aclanthology.org/W00-0726/),
[ARC](https://arxiv.org/abs/1803.05457), [BigEarthNet](https://arxiv.org/abs/1902.06148)
and [CycleGAN](https://arxiv.org/abs/1703.10593). The manifest identifies the actual
file-link sources.

## Manual review by case number

- **1–4, 8, 14, 17, 20, 30, 31, 41** returned gzip, tar or ZIP signatures consistent
  with the intended file. The capture URLs target the right paths. Payload identity
  and completeness remain unresolved.
- **7 and 9** returned the expected MNIST label files. At 20:44:03 and 20:44:04 UTC
  the complete 28,881-byte training and 4,542-byte test files matched
  [TensorFlow's independent checksums](https://github.com/tensorflow/datasets/blob/v3.2.1/tensorflow_datasets/url_checksums/mnist.txt).
  The observed SHA-256 values were
  `3552534a0a558bbed6aed32b30c495cca23d567ec52cac8be1a0730e8010255c`
  and `f7ae60f92e00ec6debd23a6088c31dbd2371eca3ffa0defaefb259924204aec6`.
  Repeat with `.venv/bin/python -m scripts.check_mnist_labels`. This explicit check
  reads at most 64 KiB per file in memory. It does not establish study usage.
- **6** is the MNIST training images address. The replay served a web page,
  so this capture cannot be presented as a recovered image file.
- **5, 16, 18, 24, 26, 32, 43** point to the requested paths but timed out on replay.
- **10–13, 15, 19, 21–23, 25, 27–29, 33–40, 42, 44–46** have no accepted lead.
  Case 13 had an invalid Archive response. Twelve others had incomplete DataCite
  coverage. The remaining twelve were empty on both services.

DataCite timed out on 24/46 original searches. A [separate retest](readiness/datacite-recheck.jsonl)
with 25 seconds for reads got five completed empty searches on the first five timeouts.
The Iris control received HTTP 500 on list search. Its separate single DOI endpoint
returned a dataset record. Results above preserve the original run.

# Optional repositories, 31 December 2026

The six optional repositories received the same 46 broken file URLs between 20:09
and 20:15 UTC. Each repository got the search terms the app derives from a URL,
the file name without its extension, for example `train labels idx1 ubyte`. All
46 term sets were distinct. Requests to one repository ran serially, 7 seconds apart
for GitHub, 3 for Harvard Dataverse and 1.5 for the rest, with no retries. Up to
five leads per search were kept.

Each lead was judged by hand from its returned title and description only. No
files were opened, so contents and completeness are unverified.

- **Same dataset:** a dataset listing presented as the intended dataset (and the
  same release, where the link names one), in any packaging, split or subset.
- **Related:** names the intended dataset, but is a different release, derived
  annotations, captions, features or results, or code that uses it.
- **Unrelated:** everything else, including listings whose only shared feature is a
  generic name such as `gtCoarse` or `facades`.

| Repository | Searches completed | Leads | Same dataset | Related | Same-dataset precision | Same or related | Cases with a same-dataset lead |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Kaggle | 46 | 163 | 38 | 10 | 23.3% | 29.4% | 12 |
| Hugging Face | 46 | 93 | 14 | 12 | 15.1% | 28.0% | 7 |
| Zenodo | 46 | 192 | 2 | 8 | 1.0% | 5.2% | 2 |
| Figshare | 46 | 96 | 1 | 6 | 1.0% | 7.3% | 1 |
| GitHub | 46 | 108 | 1 | 23 | 0.9% | 22.2% | 1 |
| Harvard Dataverse | 0 | 0 | — | — | not measured | not measured | — |
| **All five measured** | 230 | 652 | 56 | 59 | 8.6% | 17.6% | 15 |

Harvard Dataverse returned HTTP 429 without Retry-After to all 46 searches,
starting with the first. One separate probe at 20:17:27 UTC also returned HTTP 429.
Its precision is unknown, not zero.

**What this shows.** Same-dataset leads appeared in 15 of 46 cases. Where Kaggle
or Hugging Face returned any same-dataset lead, the first lead was one. Generic
file names (`train.txt`, `images`, `benchmark`, `Annotations`) returned only
unrelated leads. Zenodo and Figshare mostly matched words such as "test", "txt" and
"benchmark" in unrelated research records. All 23 related GitHub leads are code
that trains on, loads or downloads the dataset. The DataCite and Internet
Archive baseline found no candidate for 25 cases; optional repositories supplied a
same-dataset lead for three of them (33–35, CycleGAN `cezanne2photo`,
`cityscapes` and `facades`). Higher precision means a lead is more often the right
dataset by name, not that its files match the original.

Cases with same-dataset leads: 3, 5–9, 14, 16, 18, 20, 26, 33–35 and 43. The
[observations](readiness/repository-precision.jsonl) keep each search's status,
time, terms and leads. The [judgments](readiness/repository-precision-judgments.tsv)
list every lead. To repeat, run
`.venv/bin/python -m scripts.benchmark_repositories > /tmp/relink-repositories.jsonl`.
Results can change as listings are added or removed.

# Real examples to try in ReLink

Live check started **2026-10-25 00:16:35 UTC** (October 24 in America/New_York).
Follow-up at **03:29:28 UTC** fixed the escaped-path rejection for CIFAR and the
Iris/Irish prefix-ranking error. The original observations below remain historical;
see [review-live.json](readiness/review-live.json) and [REVIEW.md](REVIEW.md) for
current evidence. CIFAR now returns its reported capture, and the unrelated marine
record remains unverified below true Iris results.
These are actual engine/service results, not mocked responses or promised future
outcomes. Evidence: [real-examples.json](readiness/real-examples.json).
The first sandbox attempt had DNS failures; the approved host execution produced
the results below. No dataset payloads were downloaded or hashes verified.

## Paste these into Recover URL

| Example and input | Observed original URL | Actual discovery | What to demonstrate |
| --- | --- | --- | --- |
| MNIST training images: `http://yann.lecun.com/exdb/mnist/train-images-idx3-ubyte.gz` | HTTP 404 | One Archive candidate, capture `20260225205805`; DataCite empty | Best broken-file-link example. The API reports a capture; replay and file bytes are unverified. |
| SQuAD: `https://stanford-qa.com` | ConnectError; no HTTP status | One Archive candidate, capture `20250407122419`; DataCite empty | Recovery lookup can return a lead despite an unreachable original. This was not an observed 404. |
| Iris DOI: `https://doi.org/10.24432/C56C76` | Redirects to UCI, HTTP 200 | One DataCite record, DOI `10.24432/c56c76`, repository `https://archive.ics.uci.edu/dataset/53`; Archive empty | Reliable repository identity search. This is a working DOI, not a broken-link recovery. |
| Wisconsin diagnostic DOI: `https://doi.org/10.24432/C5DW2B` | Redirects to UCI, HTTP 200 | One DataCite record, DOI `10.24432/c5dw2b`, repository `https://archive.ics.uci.edu/dataset/17`; Archive empty | Second independent dataset/DOI example; metadata remains unverified content. |
| Old Iris page: `https://archive.ics.uci.edu/ml/datasets/iris` | Redirects to current Iris page, HTTP 200 | One Archive candidate, capture `20230527023034`; DataCite empty | A moved URL can still work through redirects. |
| Old Wisconsin page: `https://archive.ics.uci.edu/ml/datasets/Breast+Cancer+Wisconsin+(Diagnostic)` | Redirects to current dataset page, HTTP 200 | One Archive candidate, capture `20230606194802`; DataCite empty | Redirect handling and historical page evidence. |
| CIFAR-10: `https://www.cs.toronto.edu/~kriz/cifar.html` | Redirects to `https://cave.cs.toronto.edu/kriz/cifar.html`, HTTP 200 | Archive `invalid_response`; DataCite empty; no candidate accepted | An honest integration limitation, not a successful recovery or a successful empty search. |

All six returned URL/DOI candidates were ranked `likely_match`, not verified exact
matches. Every Archive candidate remains `archive_metadata_only`. A reported
capture can itself be an error page; it proves neither replay access nor preserved
downloadable dataset bytes. Current checks inspect HTTP status, not payload identity.

## Why these inputs are real

- The historical MNIST URL is listed in the upstream
  [torchvision v0.8.2 MNIST implementation](https://github.com/pytorch/vision/blob/v0.8.2/torchvision/datasets/mnist.py).
  Its historical MD5 is not a verification performed by ReLink.
- The [SQuAD paper](https://arxiv.org/abs/1606.05250) explicitly points to
  stanford-qa.com. Its [project page](https://rajpurkar.github.io/SQuAD-explorer/)
  provides further human context; it is not an engine-discovered fallback.
- UCI provides the authoritative [Iris citation/DOI](https://archive.ics.uci.edu/dataset/53/iris)
  and [Wisconsin diagnostic citation/DOI](https://archive.ics.uci.edu/dataset/17/breast+cancer+wisconsin+diagnostic).
  The old URL routes redirected to those current pages during the live check.
- The [CIFAR project page](https://www.cs.toronto.edu/~kriz/cifar.html) redirects
  to its current host. A follow-up real Archive API response encoded `~` as `%7E`
  in the capture target. ReLink's strict identity comparison rejected it. The
  response is saved in [cifar-availability.json](readiness/cifar-availability.json).
  Safe normalization of unreserved characters is a follow-up improvement;
  do not disable target validation merely to accept this example.

## PDF demonstration

Download the actual [SQuAD paper PDF](https://arxiv.org/pdf/1606.05250), upload it
under Analyze PDF, and select `https://stanford-qa.com`. Clear optional context to
reproduce the URL-only query above. The previous live paper acceptance parsed
10 pages and three web links; see [host-live-checks.json](readiness/host-live-checks.json).
This evaluation reran URL recovery; it did not repeat the live PDF download.

## Optional metadata-only CLI search

```bash
.venv/bin/python -m scripts.discover_datasets --title Iris --author Fisher
.venv/bin/python -m scripts.discover_datasets --doi 10.24432/C56C76
.venv/bin/python -m scripts.recover_url 'http://yann.lecun.com/exdb/mnist/train-images-idx3-ubyte.gz'
```

The actual Iris/Fisher search returned five records, including the UCI Iris record,
two Figshare DOI versions, another Iris record, and an unrelated marine-monitoring
record. The latter received likely_match from lexical signals: a known relevance
limitation. Distinct DOI versions remain separate. Prefer DOI search for the main
demo; manually inspect all keyword-search candidates. No ranking score is a
calibrated probability or independent identity verification.

## Coverage and limitations

These cases were selected for recognizable provenance and distinct behaviors,
not a statistical recovery-rate estimate. One file URL actually returned 404;
another dataset host was unreachable; the others were working controls/redirects.
This does not finish the planned benchmark of five real broken dataset links.
Provider availability and captures can change. Recheck before presenting, inspect
source checks, and export the actual JSON report. These inputs and saved reports
are evaluation material only and are never loaded as live app results.
