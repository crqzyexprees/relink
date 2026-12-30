"""Core identification → real repository search. Model output is not a candidate."""
from dataclasses import replace
from relink.gemini_config import GeminiSettings
from relink.gemini_models import NamedDatasetSearch
from relink.models import SearchQuery, SearchResult, RankingEvidence
from relink.network import PublicHTTPClient
from relink.providers.catalogs import search_repositories
from relink.providers.datacite import DataCiteProvider
from relink.providers.gemini import GeminiProvider
from relink.ranking import rank_candidates


def identify_and_discover(pages, *, settings: GeminiSettings, client=None, repositories=()):
    if client is None:
        with PublicHTTPClient() as owned:
            return identify_and_discover(pages, settings=settings, client=owned, repositories=repositories)
    identification = GeminiProvider(client, api_key=settings.api_key, model=settings.model).identify(pages)
    searches = []
    providers = [DataCiteProvider(client, limit=5, page_size=5, max_pages=1)]
    results = {}
    for mention in identification.mentions[:3]:
        query = SearchQuery(title=mention.name, version=mention.version)
        key = mention.name.casefold()
        if key not in results:
            try:
                results[key] = search_repositories(client, query, providers, repositories)
            except ValueError:
                results[key] = (SearchResult('invalid_query', 'datacite',
                    detail='The name could not form a supported repository query.'),)
        for result in results[key]:
            ranked = tuple(rank_candidates(query, result.candidates))
            if mention.version:
                ranked = tuple(replace(item, explanation=item.explanation + (RankingEvidence('requested_version', 0,
                    'Reported version differs from the paper mention; shared dataset identity is not established by the name alone.',
                    (mention.name, mention.version), (item.candidate.version,)),))
                    if item.candidate.version and item.candidate.version.casefold() != mention.version.casefold()
                    else item for item in ranked)
            searches.append(NamedDatasetSearch(mention, result, ranked))
    return identification, tuple(searches)
