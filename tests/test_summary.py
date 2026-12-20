"""Every number quoted in work/shore-summary.md must still appear in the generated file it comes from."""
from pathlib import Path

WORK = Path(__file__).resolve().parents[1] / "work"

# (text as written in the summary, file that must contain it)
QUOTES = [
    ("30.4 %", "shore-fair-test.md"), ("9.7 %", "shore-fair-test.md"), ("+24.6 kW per °C", "shore-fair-test.md"),
    ("44.7 kW", "shore-fair-test.md"), ("50.4 %", "shore-fair-test.md"), ("47.1 kW", "shore-fair-test.md"),
    ("−2.4 %", "shore-profile.md"), ("-8.5 to +3.3 %", "shore-profile.md"), ("-1.6 %", "shore-profile.md"),
    ("-6.3 to +3.1 %", "shore-profile.md"), ("0.91", "shore-profile.md"), ("0.82", "shore-profile.md"),
    ("3.4 ± 2.1", "shore-profile.md"), ("4.0 times", "shore-profile.md"), ("0.277 to 0.196", "shore-profile.md"),
    ("491 hours", "shore-profile.md"), ("62.7", "shore-profile.md"), ("33.5", "shore-profile.md"),
    ("1902 hours", "shore-profile.md"), ("49-57 %", "shore-fair-test.md"),
]


def test_summary_numbers_match_sources():
    summary = (WORK / "shore-summary.md").read_text(encoding="utf-8")
    problems = []
    for text, src in QUOTES:
        shown = text.replace("-", "−") if text.startswith("-") else text
        if text not in summary and shown not in summary:
            problems.append(f"not in summary: {text}")
        source = (WORK / src).read_text(encoding="utf-8")
        if text.replace("−", "-") not in source and text not in source:
            problems.append(f"not in {src}: {text}")
    assert not problems, problems
