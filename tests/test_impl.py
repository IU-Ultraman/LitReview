"""Every implementation in impl/ (this pipeline's own; the shared ones are tested in LitKit)
is a stub until it is written: each raises NotImplementedError."""
import pytest

from lit_review.impl import classifiers, extractors

CALLS = [
    lambda: classifiers.LLMClassifier(None).classify(None, None, None),
    lambda: classifiers.DualReviewerClassifier(None).classify(None, None, None),
    lambda: extractors.LLMFormDesigner(None).draft("", []),
    lambda: extractors.LLMFormExtractor(None).extract(None, None, None),
]


@pytest.mark.parametrize("call", CALLS)
def test_stub_not_implemented(call):
    with pytest.raises(NotImplementedError):
        call()
