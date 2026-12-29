"""Ranking cases not covered in test_discovery: neutral gaps, conflicts and ties."""
from relink.models import Candidate, MatchStatus, SearchQuery
from relink.ranking import rank_candidates


def test_missing_candidate_metadata_is_neutral():
    query = SearchQuery(title='forest soil', author='Ada Lovelace', institution='Penn State', year=2020)
    [result] = rank_candidates(query, [Candidate(source='datacite', doi='10.1234/a', titles=('Forest soil',))])
    points = {e.signal: e.points for e in result.explanation}
    assert points['author'] == 0 and points['institution'] == 0 and points['year'] == 0
    assert points['title'] == 30


def test_doi_agreement_with_conflicting_year_is_not_a_likely_match():
    query = SearchQuery(doi='10.1234/a', year=2020)
    [result] = rank_candidates(query, [Candidate(source='datacite', doi='10.1234/A', year=2015)])
    assert result.status == MatchStatus.UNVERIFIED_CANDIDATE
    assert {e.signal: e.points for e in result.explanation}['year'] == -5


def test_equal_scores_order_by_doi_then_url_then_source():
    query = SearchQuery(title='soil')
    rows = [Candidate(source='internet_archive', url='https://b.example/x', titles=('Soil',)),
            Candidate(source='datacite', url='https://a.example/x', titles=('Soil',)),
            Candidate(source='datacite', doi='10.1234/z', titles=('Soil',))]
    ordered = rank_candidates(query, rows)
    assert len({r.score for r in ordered}) == 1
    assert [r.candidate.url or r.candidate.doi for r in ordered] == ['https://a.example/x', 'https://b.example/x', '10.1234/z']
