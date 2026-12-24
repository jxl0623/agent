import src.providers.news as news


READING_TOPICS = ('科普与天文', '书评与文学')
# Only read RSS/Atom excerpts; never fetch full articles.
READING_SOURCES = (
    news.Source('sciencedaily_space', 'ScienceDaily 太空与天文', 'reading',
                'https://www.sciencedaily.com/rss/space_time.xml', topics=('科普与天文',)),
    news.Source('lithub', 'LitHub', 'reading', 'https://lithub.com/feed/', topics=('书评与文学',)),
    news.Source('marginalian', 'The Marginalian', 'reading',
                'https://www.themarginalian.org/feed/', topics=('书评与文学',)),
)


def all_reading_sources():
    return tuple(news.SOURCES) + tuple(READING_SOURCES)


async def fetch_reading(now=None):
    return await news.fetch_all(now=now, sources=all_reading_sources())
