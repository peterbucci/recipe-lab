# Should a recipe view count as a preference?

**Keep `baseline-v1` on Home.** In a test of 80 fictional cooks, using views
only for people who had done nothing else filled 77 of their 80 slots.
Across all cooks, that rule still found fewer later favorites than the
baseline. Loading fewer candidates brought the large catalog below 300 ms,
but changed two of the four suggestions. Neither change is enabled.

This follow-up to the [July comparison](evaluation.md#content-study) uses a
separate fixture. It leaves that evidence, the default scorer, consent,
dismissals, visibility checks and display tracking unchanged. The offline
study has no member input or enrollment path.

## Reproduce the comparison

From `ml/` with the [research environment](../README.md#set-up) installed,
run the first command to check the selection without opening the final cohort.

```powershell
python -m recipe_lab_evaluation view-study --validation-only
python -m recipe_lab_evaluation view-study --output reports/view-study.json
```

Each window has 80 distinct fictional cooks. Twenty have no history, 20
have only views, 20 have saves or positive ratings and 20 combine saves
with one- or two-star ratings. Some views are incidental. Each cook later
saves a recipe and 16 also give a five-star rating. The scripts choose those
96 outcomes independently of the scores. Dates and identities are disjoint
across windows. All reuse the same eight themes, so this tests a set of
scenarios and cannot estimate the benefit to real members.

All four policies see the same eligible pool, at most 48 unseen current
editions. A historical interaction stays on its exact edition. Eight withheld
recipes have no eligible substitute. The scorer has to supply a personal
reason. The baseline uses its existing weights. The three content variants
share the v2 settings except for how they treat views.

## Selection before the final test

Choose the highest mean validation NDCG@4 among the v2 variants. Reject
any that reduce either NDCG@4 or recall@4 for cooks with conflicting
signals versus ignoring views in either window. Break ties in table order.
The baseline is a fixed reference. A higher NDCG@4 means the model
placed later favorites closer to the top of the four suggestions.

| View rule | August 1, 2026 | October 1, 2026 | Mean NDCG@4 |
| --- | ---: | ---: | ---: |
| Ignore views (current v2) | 0.191184 | 0.189918 | 0.190551 |
| Use +1 only if the entire history consists of views | 0.247286 | 0.282020 | **0.264653** |
| Give all views +1 | 0.247286 | 0.275326 | 0.261306 |
| Baseline | 0.302971 | 0.262999 | 0.282985 |

Counting every view reduced October recall for conflicting histories from
0.525 to 0.475 and NDCG from 0.402075 to 0.363390. The **views-only
fallback** won. A single non-view event, including a cleared rating, rules
it out even if that event later drops out of the compact profile.

[The frozen comparison](https://github.com/peterbucci/recipe-lab/commit/0b7e0fc43b670a20ec12e155b693a1b80eb6220b)
pins the SHA-256 digest of the protocol and validation report, including
both snapshot hashes and the selected policy. The second command stops
before loading December if the digest changes.

## December 1, 2026 holdout

Recall is the mean share of each cook's later favorites found in the top
four. Catalog coverage counts distinct recommended editions across cooks.
Explained coverage counts filled slots out of 320. Mean families includes
empty shelves. All results require an explanation.

| Policy | NDCG@4 | Recall@4 | Catalog | Explained | Mean families | Empty slots |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline | 0.289692 | 0.418750 | 87.50% | 75.00% | 1.863 | 80 |
| Ignore views | 0.134066 | 0.175000 | 81.25% | 49.38% | 1.913 | 162 |
| Views-only fallback | 0.237021 | 0.318750 | 85.42% | 73.44% | 2.850 | 85 |
| All views +1 | 0.252470 | 0.350000 | 83.33% | 74.06% | 2.925 | 83 |

Each group has 80 slots. The last column compares the baseline and the
selected rule in that order.

| History | Baseline filled | Ignore filled | Fallback filled | All views filled | Recall@4, baseline → fallback |
| --- | ---: | ---: | ---: | ---: | ---: |
| None | 0 | 0 | 0 | 0 | 0% → 0% |
| Views only | 80 | 0 | 77 | 77 | 50% → 57.5% |
| Explicit preferences | 80 | 80 | 80 | 80 | 62.5% → 37.5% |
| Conflicting signals | 80 | 78 | 78 | 80 | 55% → 32.5% |

For the selected rule, 80 slots stayed empty because new cooks had no
positive evidence. Family limits cost three slots for browsers and two for
conflicting histories. Ignoring views caused another 80 abstentions and
lost two slots to family limits. Counting all views lost 80 to abstention
and three to family limits. The baseline abstained only for new cooks.
No policy lost slots to an exhausted pool, nonpositive scores after a
positive history, or missing reasons. These counts measure lost slots,
so a rejected candidate that another recipe replaces costs zero slots.

### How certain is the result?

Each cell below compares the same cooks against the baseline. The report
resamples paired per-cook differences with replacement 2,000 times
(seed 346) and takes the 2.5th and 97.5th percentiles. Rounding each
cook's score to six places can change the last digit of a mean difference.
The JSON includes this breakdown for every group.

| Policy | NDCG@4 difference [95% interval] | Wins / ties / losses | Recall@4 difference [95% interval] | Wins / ties / losses |
| --- | --- | ---: | --- | ---: |
| Ignore views | −0.156 [−0.249, −0.070] | 10 / 41 / 29 | −0.244 [−0.381, −0.113] | 8 / 44 / 28 |
| Views-only fallback | −0.053 [−0.151, +0.039] | 18 / 40 / 22 | −0.100 [−0.238, +0.025] | 12 / 48 / 20 |
| All views +1 | −0.037 [−0.134, +0.054] | 20 / 39 / 21 | −0.069 [−0.206, +0.056] | 19 / 48 / 13 |

**Relevance criteria failed.** Borrowing the [offline thresholds](evaluation.md#hybrid-adoption-guard),
the fallback cleared 40 cooks, tied at rank one and kept both coverage
losses within five percentage points. It missed the required +0.010 NDCG@4
gain and lost ten percentage points of recall. For conflicting feedback
it matched ignoring views, but fell from 0.415832 to 0.251296 NDCG@4
against the baseline and lost 22.5 points of recall. Both overall intervals
for the fallback include zero. Even the apparent recall gain for browsers
has an interval from −15 to +30 points. Keep the original selection and
treat the other December results as diagnostics.

## Isolated latency benchmark

From `backend/`, set `DATABASE_URL` and `TEST_DATABASE_URL` to the same
dedicated local PostgreSQL test database. Use a `postgresql+psycopg` URL
on loopback ending in `_test`, without query parameters or service or host
overrides. Use the local environment with sandbox mode off. Run the command
as a separate process. It creates, migrates, seeds and removes a temporary
schema, and changes the shortlist budget only inside the benchmark process.

```powershell
python -m tests.content_benchmark --samples 20 --warmups 3
```

This measures the existing v2 route with its usual scoring rules. Each pair
of authenticated FastAPI test requests alternates which budget goes first.
The small catalog has 36 versions, one history source and 35 eligible recipes.
The large one has 3,086 versions, 1,000 previously touched, 48 positive
history sources and 2,086 eligible recipes (seed 330267). History consumes
part of the 2,000 or 512 version budget. The comparison recomputes scores
for each pool because ingredient frequencies depend on the pool.

Local run on Windows x64, Python 3.12.14, PostgreSQL 17.11, 32 MB shared
buffers. Each cell gives median / nearest-rank p95 in milliseconds across
20 measured requests after three warmups per budget. SQL counts are cursor
executions for shortlist / feature loading / scoring / entire request.

| Catalog and candidates loaded | Shortlist | Features | Scoring | Request | SQL counts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Small, 35 (serving) | 3.1 / 4.8 | 5.8 / 7.4 | 0.7 / 0.8 | 25.2 / 32.3 | 1 / 4 / 0 / 15 |
| Small, 35 (bounded) | 3.3 / 5.2 | 6.0 / 7.6 | 0.7 / 0.9 | 25.4 / 32.6 | 1 / 4 / 0 / 15 |
| Large, 1,952 (serving) | 45.6 / 51.3 | 166.5 / 183.2 | 93.3 / 103.2 | 324.7 / 348.0 | 2 / 4 / 0 / 16 |
| Large, 464 (bounded) | 40.9 / 54.6 | 30.0 / 102.8 | 22.2 / 23.7 | 115.7 / 192.9 | 2 / 4 / 0 / 16 |

Shortlist time covers candidate ID retrieval. Feature loading includes
history, candidates and measures. The full request also includes authentication,
history selection, staple lookup, eligibility checks, card loading, signing
and serialization. It excludes setup, client JSON parsing and network travel.
Stage percentiles cannot be added. Timings depend on host load.

**The serving budget missed the 300 ms p95 target on the large catalog.**
Every measured result matched direct scoring at its own budget. Both small
runs and the large serving run matched the full pool's four editions, order
and reason codes. The smaller large-catalog budget passed the time target
but kept only two of the four cards. Loading features consumed the most
time at the serving budget. The next performance experiment should reduce
that cost while checking the same editions, order and reasons before
changing the scoring rules or reducing the candidate pool.
