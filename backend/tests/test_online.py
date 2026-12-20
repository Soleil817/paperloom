from app.core.online import arxiv_doi, parse_arxiv_feed

SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2401.01234v2</id>
    <published>2024-01-02T10:00:00Z</published>
    <title>Mutation-Guided Test
      Prioritization</title>
    <summary>  We study test prioritization.  </summary>
    <author><name>Wei Zhang</name></author>
    <author><name>Lin Chen</name></author>
    <link title="pdf" href="http://arxiv.org/pdf/2401.01234v2" type="application/pdf"/>
  </entry>
</feed>
"""


def test_parse_arxiv_feed() -> None:
    items = parse_arxiv_feed(SAMPLE)
    assert len(items) == 1
    item = items[0]
    assert item.arxiv_id == "2401.01234"
    assert item.title == "Mutation-Guided Test Prioritization"
    assert item.authors == ["Wei Zhang", "Lin Chen"]
    assert item.year == 2024
    assert item.abstract == "We study test prioritization."
    assert item.pdf_url.endswith("2401.01234v2")


def test_arxiv_doi() -> None:
    assert arxiv_doi("2401.01234v2") == "10.48550/arXiv.2401.01234"
