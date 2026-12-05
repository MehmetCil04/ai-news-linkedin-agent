from agent.sources.arxiv import Arxiv
from agent.sources.hackernews import HackerNews
from agent.sources.hf_papers import HFPapers
from agent.sources.rss import RSS

ALL = {s.name: s for s in (HFPapers(), HackerNews(), Arxiv(), RSS())}
