# Recipe Lab research workspace

Recipe Lab's `ml` package is a deterministic **offline research and evaluation
workspace**. It compares transparent ranking strategies, checks whether a
snapshot can support collaborative experiments, and evaluates the substitution
and duplicate-scoring baselines.

Choose **Explore Recommenders** in the catalog (`/recommenders`) to follow
three fictional cooks through a 48-recipe catalog. For the
[offline timeline](../docs/recommenders.html) on GitHub, choose
**Download raw file** and open the HTML file locally. Press **Play** or
step through each save and rating. Select a dish to compare all four
ranks. **Results** counts saves that appeared in each list's top four
immediately before the save.

FastAPI never imports the offline package. The research preview and
[local member experiment](../docs/recommendations.md#current-product-status)
default to `baseline-v1`. The local member shelf can also run `content-v2`
when explicitly enabled. Offline comparisons call the same backend scorers
and deploy no models.

## Current evidence

| Area | Current result | What it means |
| --- | --- | --- |
| Recommendation comparison | `baseline-v1` and `content-v1` run on the committed synthetic fixture | The split, metrics, and deterministic comparison work; this is not evidence of real-user lift. |
| [Content study](docs/evaluation.md#content-study) | `content-v2` increased family variety on a 13-cook fictional holdout | Requiring a personal explanation left 23 of 52 slots empty versus 8 with the baseline. The baseline remains the default. |
| [Views and latency](docs/view-study.md) | Using views only for cooks who had just browsed filled 77 of their 80 slots | Overall recall trailed the baseline. A faster shortlist changed two of four suggestions in the large catalog. |
| Retrieval replay | Snapshot v4 records which edition was eligible at the cutoff | The same fictional profiles test full ranking and bounded retrieval. A withheld current edition rules out the entire recipe. |
| Collaborative readiness | The fixed 64-profile simulated cohort passes the structural gate | The cohort can exercise `collaborative-v1` and `hybrid-v1`; it says nothing about observed-user readiness or quality. |
| Hybrid adoption | The fixed cohort retains `content-v1` | Primary-K NDCG lift is `0.001028`, below the `0.010000` policy minimum, and synthetic evidence is independently ineligible for adoption. |
| Substitution rules | The six-case synthetic benchmark is `engineering_validated` | Direct-edge filtering, ordering, cautions, and reporting match the fixture; taste and safety are not validated. |
| Duplicate scorer | The labeled synthetic benchmark is `engineering_validated` | The production structural scorer matches its engineering fixture; duplicate suggestions remain advisory. |

The detailed contracts live in two places:

- [Models](docs/models.md) — exact formulas, support rules, fallbacks,
  explanations, and change boundaries.
- [Evaluation](docs/evaluation.md) — snapshots, temporal splitting, metrics,
  readiness, reproducibility, benchmark interpretation, and limitations.

## Set up

The evaluator uses Python 3.12+ and the standard library. Its only direct
runtime dependency is the local `recipe-lab-api` package, which supplies
the shared scorers and database support. The [workspace lock](../uv.lock)
pins its dependencies. The [development extra](pyproject.toml) adds mypy,
pytest and Ruff.

```powershell
cd ml
uv lock --check
uv sync --frozen --package recipe-lab-evaluation --extra dev
uv pip check
..\.venv\Scripts\Activate.ps1
```

See [locked dependencies](../docs/development.md#backend-dependencies) for the
dependency-update contract.

## Run an experiment

The committed fixtures are synthetic and safe to retain. Generated snapshots
and reports go under ignored `snapshots/` and `reports/` directories.

### Rebuild the four-model comparison

From `ml/`, regenerate the standalone page with the locked environment.

```powershell
python -m recipe_lab_evaluation compare --output ../docs/recommenders.html --output ../frontend/app/recommenders/walkthrough.html
python -m pytest tests/test_comparison_fixture.py tests/test_comparison.py tests/test_comparison_page.py
```

The [walkthrough](docs/evaluation.md#fictional-cook-comparison) uses the four
v1 scorers. The browser reads only the saved examples. It never fits a model,
calls the application or records visitor activity. See **How it works** in
the page for the cutoff, seed, versions, command and input digest.

### Compare the local content experiment

Run the two validation cutoffs first. The second command verifies the frozen
policy before scoring a separate later cohort. Both commands use fictional
data and work without a database. Neither changes the serving strategy.

```powershell
python -m recipe_lab_evaluation content-study --validation-only
python -m recipe_lab_evaluation content-study --output reports/content-study.json
```

The [follow-up study](docs/view-study.md) compares how to use views and
reports why slots stay empty. It has its own validation and holdout data.

```powershell
python -m recipe_lab_evaluation view-study --validation-only
python -m recipe_lab_evaluation view-study --output reports/view-study.json
```

### Compare full and bounded retrieval

Run the [v4 replay](docs/evaluation.md#bounded-retrieval-replay) from `ml/`
without a database. The first command uses a fixed catalog with corrections
and adaptations. The second adds enough candidates to exceed the serving
limit. Omit `--output` to print the report.

```powershell
python -m recipe_lab_evaluation replay --fixture catalog --output reports/catalog.json
python -m recipe_lab_evaluation replay --fixture stress --output reports/stress.json
```

Check shortlist recall first. A positive item missing from the shortlist
cannot reach the final four. At K=1 and K=4, compare the two rankings for
the exact edition and for the same recipe across revisions. The separate
eight-version experiment below keeps K=1 and K=3 because each profile has
only three unseen choices.

The two fixtures use the same four fictional cooks and the same labels.
The stress case adds 2,048 ginger rice dishes to test what happens when
many recipes tie for ingredient overlap.

| Catalog | Eligible current recipes | Exact positives shortlisted | Stable positives shortlisted | Full NDCG@4, exact | Bounded NDCG@4, exact |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fixed | 19 | 5 of 5 | 6 of 6 | 0.887663 | 0.887663 |
| Stress | 2,067 | 3 of 5 | 4 of 6 | 0.887663 | 0.657732 |

For one cook, full scoring puts **Zesty Ginger Rice** first. The bounded
search drops it before scoring because many equally overlapping dishes
have higher global scores. This deliberately difficult case shows where
retrieval can lose a relevant dish. It cannot estimate how often that
happens for real cooks.

### Run the original comparisons

```powershell
# Baseline and content comparison.
recipe-lab-eval run `
  --snapshot tests/fixtures/synthetic_snapshot_v2.json `
  --k 5 --k 10 `
  --seed 20260821 `
  --output reports/synthetic-report.json

# Generate the fixed collaborative engineering cohort and verify readiness.
recipe-lab-eval simulate `
  --catalog tests/fixtures/readiness_catalog_v2.json `
  --profiles 64 --seed 20260822 `
  --output snapshots/readiness-simulated-v1.json

recipe-lab-eval readiness `
  --snapshot snapshots/readiness-simulated-v1.json `
  --output reports/readiness-v2.json `
  --strict

# Compare all four built-in recommenders on that same ready snapshot.
recipe-lab-eval run `
  --snapshot snapshots/readiness-simulated-v1.json `
  --hybrid --k 1 --k 3 --seed 20260822 `
  --output reports/hybrid-v1.json `
  --strict

# Evaluate the two independent engineering benchmarks.
recipe-lab-eval substitution-run `
  --benchmark tests/fixtures/substitution_benchmark_v1.json `
  --output reports/substitution-rules-v1.json `
  --strict

recipe-lab-eval duplicate-run `
  --benchmark tests/fixtures/duplicate_candidates_v1.json `
  --output reports/duplicate-candidates-v1.json `
  --strict
```

Use `run --collaborative` instead of `--hybrid` for the three-model
baseline/content/collaborative suite. The two flags are mutually exclusive and
both require the complete readiness gate to pass before fitting.

## Synthetic data only

For a [PostgreSQL snapshot](docs/evaluation.md#snapshot-and-privacy-contract),
use a separate, disposable database with synthetic demo and system accounts
only. The exporter refuses sandbox data and any database containing a member
account, including a deleted one. This rules out the local member shelf
database even when its sign-ins use invented names. The built-in replay
fixtures and simulated cohort need no accounts.

Real-member research exports remain disabled pending
[RCP-57](https://github.com/peterbucci/recipe-lab/issues/258).

## Verify the workspace

```powershell
uv lock --check
uv sync --frozen --package recipe-lab-evaluation --extra dev
uv pip check
..\.venv\Scripts\Activate.ps1
python -m ruff format --check src tests
python -m ruff check src tests
python -m mypy src tests
python -m pytest
```

Passing these checks establishes deterministic engineering behavior. It does
not authorize deployment, product claims, medical or food-safety advice, or a
consumer recommendation experience.
