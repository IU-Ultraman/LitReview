"""Every implementation in impl/ is a stub until it is written: each raises NotImplementedError."""
import pytest

from lit_review.impl import classifiers, dedup, extractors, parsing, retrieval, search

CALLS = [
    lambda: search.PubMedSearcher().search("q", 1),
    lambda: search.EuropePMCSearcher().search("q", 1),
    lambda: search.ArxivSearcher().search("q", 1),
    lambda: search.RisImporter().load(None, "embase", "q", None, "r"),
    lambda: dedup.deduplicate([]),
    lambda: retrieval.EuropePMCRetriever().retrieve(None, None),
    lambda: parsing.JatsParser().parse(None),
    lambda: parsing.PdfParser().parse(None),
    lambda: classifiers.LLMClassifier(None).classify(None, None, None),
    lambda: classifiers.DualReviewerClassifier(None).classify(None, None, None),
    lambda: extractors.LLMFormDesigner(None).draft("", []),
    lambda: extractors.LLMFormExtractor(None).extract(None, None, None),
]


@pytest.mark.parametrize("call", CALLS)
def test_stub_not_implemented(call):
    with pytest.raises(NotImplementedError):
        call()
