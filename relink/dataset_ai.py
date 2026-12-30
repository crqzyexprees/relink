"""Bounded samples plus AI relevance, subordinate to independent identity evidence."""
from dataclasses import replace
import re
from datetime import datetime, timezone

from relink.dataset_models import DatasetAssessment
from relink.dataset_preview import preview_candidate
from relink.gemini_config import GeminiSettings
from relink.identifiers import candidate_id
from relink.models import DiscoveryResult, MatchStatus, RankingEvidence
from relink.providers.gemini_datasets import rank_dataset_metadata
from relink.ranking import rank_candidates
from relink.verification import check_ranked_access


def _tier(item):
    if item.status == MatchStatus.VERIFIED_EXACT_MATCH: return 0
    if any(e.signal == 'hash' and e.points < 0 for e in item.explanation): return 4
    if item.status == MatchStatus.DIFFERENT_VERSION or any(e.signal == 'requested_version' for e in item.explanation): return 3
    if any(e.signal in ('doi', 'url') and e.points > 0 for e in item.explanation): return 1
    return 2


def assess_datasets(query, ranked, *, client, settings=None):
    settings = settings or GeminiSettings()
    original = tuple(ranked)
    ranked, tail = original[:30], original[30:]
    if not ranked or not settings.api_key:
        return original, DatasetAssessment('not_found' if not ranked else 'not_configured',
            'No candidate records to assess.' if not ranked else 'Gemini is not configured; existing evidence order retained.',
            settings.model, datetime.now(timezone.utc).isoformat())
    previews, sampled = [], 0
    for item in ranked:
        preview = None
        if sampled < 3:
            preview = preview_candidate(item.candidate, client=client)
            preview = replace(preview, candidate_id=candidate_id(item.candidate))
            if preview.status != 'metadata_only': sampled += 1
        previews.append(preview)
    ordered, assessment = rank_dataset_metadata(query, ranked, tuple(previews), settings=settings, client=client)
    if tail:
        assessment = replace(assessment, warnings=assessment.warnings +
            (f'AI assessment limited to 30 candidates; {len(tail)} additional candidate(s) retained with existing evidence.',))
    if assessment.status == 'ranked':
        tail_positions = {candidate_id(item.candidate): i for i, item in enumerate(tail)}
        ordered = tuple(sorted((*ordered, *tail), key=lambda item: (_tier(item),
            item.ai_rank if item.ai_rank is not None else 31 + tail_positions.get(candidate_id(item.candidate), 0))))
    else:
        ordered = original
    return ordered, assessment


def _column_evidence(preview, pages):
    if preview.status != 'sampled' or not preview.headers or not pages:
        return preview
    def words(value):
        return ' '.join(re.findall(r'[^\W_]+', value.casefold()))
    columns = {name: ' ' + words(name) + ' ' for name in preview.headers if len(words(name)) >= 3}
    matches = {}
    for page in pages:
        text = ' ' + words(page.text) + ' '
        for name, term in columns.items():
            if name not in matches and term in text:
                matches[name] = page.number
    return replace(preview, column_pages=matches)


def combine_dataset_results(query, results, *, settings, client, initial=None, prior_ranked=(), pages=(), identification=None):
    """Merge actual lookup records without repeating provider/model requests per name."""
    providers = tuple(initial.providers if initial else ()) + tuple(r for r in results if r.status != 'not_applicable')
    candidates = tuple(item.candidate for item in initial.candidates) if initial else ()
    candidates += tuple(c for result in results for c in result.candidates)
    ranked = tuple(rank_candidates(query, candidates))
    remembered = {}
    for item in (*(initial.candidates if initial else ()), *prior_ranked):
        remembered.setdefault(candidate_id(item.candidate), []).append(item)
    preserved = []
    for item in ranked:
        records = remembered.get(candidate_id(item.candidate), ())
        if not records:
            preserved.append(item)
            continue
        hash_conflicts = [r for r in records if any(e.signal == 'hash' and e.points < 0 for e in r.explanation)]
        best = min(hash_conflicts or records, key=lambda row: (_tier(row), -row.score))
        warnings = tuple(e for record in records for e in record.explanation if e.signal in ('version', 'requested_version'))
        extra = tuple(replace(e, points=0) for e in warnings if e not in best.explanation)
        status = best.status
        if hash_conflicts: status = MatchStatus.UNVERIFIED_CANDIDATE
        elif status != MatchStatus.VERIFIED_EXACT_MATCH and any(r.status == MatchStatus.DIFFERENT_VERSION for r in records):
            status = MatchStatus.DIFFERENT_VERSION
        # Keep an earlier conclusive access check even when a stronger record lacks one.
        access = next((r.access for r in records if r.access and r.access.status != 'not_checked'), best.access)
        preserved.append(replace(best, candidate=item.candidate, status=status, explanation=best.explanation + extra,
                                 access=access))
    ranked = tuple(preserved)
    if identification and identification.status in ('rate_limited', 'authentication_error'):
        assessment = DatasetAssessment(identification.status, 'Skipped a second Gemini call after identification failed.',
            identification.model, identification.retrieved_at, identification.retry_after)
    else:
        ranked, assessment = assess_datasets(query, ranked, settings=settings, client=client)
        if pages and assessment.previews:
            assessment = replace(assessment, previews=tuple(_column_evidence(p, pages) for p in assessment.previews))
    ranked = check_ranked_access(ranked, client=client, previews=assessment.previews)
    errors = any(result.status not in ('found', 'not_found') for result in providers)
    status = ('partial' if errors else 'found') if ranked else ('error' if errors else 'not_found')
    return DiscoveryResult(status, ranked, providers, 'Merged source records; samples and metadata do not verify dataset identity.', assessment)
