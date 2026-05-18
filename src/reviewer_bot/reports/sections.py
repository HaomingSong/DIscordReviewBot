SECTION_SUMMARIES = {
    "Priority Bugs": "Confirmed bugs affecting core functionality or real users.",
    "Low-Hanging Fruit PRs": "Small, focused, low-risk PRs ready or near-ready for review.",
    "Large-Scope Feature PRs": (
        "Large feature PRs requiring maintainer-level design or architecture review."
    ),
    "Benchmark/Eval Cluster": (
        "Benchmark and evaluation integration PRs that should be reviewed together."
    ),
    "Docs Cleanup": "Documentation, translation, and cleanup PRs suitable for batch review.",
    "Reproducibility Concerns": (
        "User-reported reproducibility issues affecting trust in checkpoints or benchmark results."
    ),
}

SELECT_OPTIONS = [
    "Summary",
    "Priority Bugs",
    "Low-Hanging Fruit PRs",
    "Large-Scope Feature PRs",
    "Benchmark/Eval Cluster",
    "Docs Cleanup",
    "Reproducibility Concerns",
    "Full Markdown Report",
]
