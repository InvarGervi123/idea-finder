from collections import Counter
from collections.abc import Iterable

from idea_finder.analyzer import Analyzer
from idea_finder.models import Post, ValidatedPost
from idea_finder.scrapers import Source
from idea_finder.storage import Store
from idea_finder.tracing import span


@span("ingest.source")
def ingest(source: Source, analyzer: Analyzer, store: Store, limit: int) -> dict[str, int]:
    with span("collection.fetch"):
        posts = source.fetch(limit)
    return ingest_posts(posts, analyzer, store)


@span("ingest.posts")
def ingest_posts(
    posts: Iterable[Post | ValidatedPost], analyzer: Analyzer, store: Store
) -> dict[str, int]:
    counts: Counter[str] = Counter({"relevant": 0, "irrelevant": 0, "skipped": 0})
    for post in posts:
        counts[store.record(post, analyzer)] += 1
    return dict(counts)
