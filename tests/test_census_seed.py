from urllib.parse import urlparse

from app.census_seed import SEEDS
from app.discover import registrable_domain


def test_the_seed_list_is_usable():
    assert 70 <= len(SEEDS) <= 100
    names = [s.name.casefold() for s in SEEDS]
    assert len(set(names)) == len(names)
    assert {"fly.io", "typesafe", "box", "pinecone", "ollama", "apify"} <= set(names)
    for s in SEEDS:
        for url in filter(None, (s.terms, s.privacy)):
            assert url.startswith("https://") and "." in (urlparse(url).hostname or "")
    sites = [registrable_domain(urlparse(s.terms).hostname) for s in SEEDS]
    assert len(set(sites)) == len(sites)  # the census keys a service by its terms page's registrable domain
