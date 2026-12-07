"""The PDF parser on a fixed sample of the full-text PDFs of the 2026 Agentic AI Evaluation
Review (data extraction papers and full-text screening papers). The data stays outside the
repository:

    LITREVIEW_REGRESSION_DATA="<path to '2026 - Agentic AI Evaluation Review'>" uv run pytest -s tests/test_regression_parsing_2026.py
"""
import os
from pathlib import Path

import pytest
from litkit.preparation.parsing import parse
from litkit.preparation.retrieval import register_upload

from lit_review.impl.parsing import PdfParser

DATA = os.environ.get("LITREVIEW_REGRESSION_DATA")
pytestmark = pytest.mark.skipif(not DATA, reason="set LITREVIEW_REGRESSION_DATA to the 2026 review folder")
FOLDERS = ["4. data extraction/papers", "3. full-text screening/All papers need to be screened/papers",
           "3. full-text screening/All papers need to be screened/new papers"]
SAMPLE = 25


def sample() -> list[Path]:
    """Every n-th PDF of the folders, in name order."""
    pdfs = sorted(p for f in FOLDERS for p in (Path(DATA) / f).rglob("*") if p.suffix.lower() == ".pdf")
    return pdfs[::max(len(pdfs) // SAMPLE, 1)][:SAMPLE]


def test_parse_sample():
    pdfs = sample()
    res = parse([register_upload(f"F{i:02d}", p, "reg") for i, p in enumerate(pdfs)], PdfParser(), run_id="reg")
    lengths = [len(d.text) for d in res.outputs]
    print(f"\n{len(res.outputs)}/{len(pdfs)} parsed, average {sum(lengths) / max(len(lengths), 1):,.0f} chars, "
          f"min {min(lengths, default=0):,}")
    for f in res.failures:
        print(f"  failed {pdfs[int(f.item_id[1:])].name}: {f.error_type} {f.message[:100]}")
    assert len(pdfs) == SAMPLE and not res.failures
    assert all(n > 5000 for n in lengths)  # a paper, not a cover page
