# Offline evaluation contract

## Scope and evidence boundary

Recipe Lab uses this package to test deterministic ranking and scoring behavior
against immutable inputs. It is an offline engineering harness, not a training
or deployment system. It is not imported by FastAPI, does not run in product
requests, does not create a frontend surface, and does not persist a serving
model.

Synthetic fixtures can prove leakage isolation, formula implementation,
reporting, and reproducibility. They cannot prove real-user relevance, causal
lift, culinary value, safety, or production readiness. A `ready`, `complete`,
`engineering_validated`, or `adopt_hybrid` label has only the versioned meaning
defined here; none authorizes shipping.

Model formulas are documented in [Models and deterministic scorers](models.md).

## Evaluation surfaces

| Command | Input | Result |
| --- | --- | --- |
| `snapshot` | Isolated synthetic PostgreSQL database | Snapshot v4 with separate eligibility and feature rows |
| `replay` | Fixed fictional catalog, stress fixture or v4 snapshot | Full and bounded rankings at K=1 and K=4, plus shortlist recall |
| `compare` | Fixed fictional v4 catalog and three example cooks | [Standalone four-model comparison](../../docs/recommenders.html) with exact ranks, reasons and later saves |
| `content-study` | Three fixed fictional v4 cohorts | Validation comparisons and a later holdout with family diversity and explanation coverage |
| [`view-study`](view-study.md) | Three later cohorts of 80 fictional cooks each | View policies, paired uncertainty, empty slots by cause and a separate local latency benchmark |
| `simulate` | Event-free catalog snapshot | Deterministic synthetic preference cohort |
| `readiness` | Recommendation snapshot | Aggregate collaborative-support gate |
| `run` | Recommendation snapshot | Fixed-cutoff ranking comparison |
| `substitution-run` | Synthetic substitution benchmark | Aggregate rules-engine validation |
| `duplicate-run` | Synthetic labeled recipe-pair benchmark | Aggregate production-scorer validation |

The substitution and duplicate benchmarks are independent of the recommendation
snapshot, temporal split, relevance labels, and hybrid-adoption policy.

## Snapshot and privacy contract

The PostgreSQL exporter writes `recipe-lab-evaluation-snapshot-v4` from one
repeatable-read transaction. Each file declares a dataset ID, UTC cutoff,
limitations and `eligibility_policy_version` set to `current-at-cutoff-v1`.
The parser validates the three collections together before computing the
canonical SHA-256 digest.

| Collection | Contents | Role |
| --- | --- | --- |
| `eligibility` | One `recipe_version_id`, `recipe_id`, `lineage_id` and `recommendable` flag per stable recipe published before the cutoff | Identifies the edition current at that boundary, including editions whose content must be withheld |
| `recipes` | Readable feature rows keyed by exact version `id` | Supplies history, scoreable editions and later context for labels |
| `events` | Views, saves, ratings and forks with timestamps and opaque event, profile and exact-version IDs | Reconstructs the available interaction history and holdout labels |

### Which edition can be ranked

For each stable recipe, the exporter first selects the highest edition number
published strictly before the cutoff. **Only then does it check visibility.**
The last audit entry before the cutoff and the publication state at export
must both say published. Missing audit history or a subsequent withdrawal
can therefore reduce historical coverage. The file records this limitation.
A present-day pointer cannot reconstruct missing evidence.

Suppose edition 1 is readable, edition 2 is hidden at the cutoff, and
edition 3 appears tomorrow. The eligibility row identifies edition 2 with
`recommendable: false`. It contains no title, ingredients or reason. Edition
1 can still inform a cook's history, but the recipe has no candidate. A
readable edition 3 can supply a later label only. Even if edition 2 becomes
readable again tomorrow, it was hidden at the cutoff.

A true row requires matching pre-cutoff features. A false row forbids
features for that exact edition. Duplicate current rows, missing eligibility
for pre-cutoff features, conflicting lineages and promotion of an older
edition over a known newer one all fail validation. The parser checks known
parents without reconstructing erased content.

Feature rows preserve v3's title, timestamps, version and edition numbers,
stable recipe, direct base, relation, optional declared change reason,
structural fingerprint versions and digests, and ordered ingredient
occurrences with typed measures, decimal bounds, unit and package IDs.
V4 adds family identity (`lineage_id`) and sets of governed recipe category
and cooking action type IDs (`category_ids` and `action_type_ids`). An optional
positive decimal `servings` value supports per-serving comparisons. Unknown
yields are omitted. A v4 rating with a null value clears that edition's
rating while keeping the interaction in the history exclusions. Existing
v1 rankers keep their original features. The exporter omits instruction
prose, action graphs, ingredient display text and fingerprint payloads.

### Permitted data

Use a disposable database populated solely with synthetic demo and system
accounts. The exporter rejects a sandbox generation or any member account,
including a deletion tombstone, before reading recipe content. A contribution
setting cannot override this restriction. Real-member exports remain disabled
pending [RCP-57](https://github.com/peterbucci/recipe-lab/issues/258), which
must bind retained artifacts to [account deletion](../../docs/security.md#account-deletion-and-retained-history)
and bounded expiry.

Only active demo accounts with shared-model contribution enabled can supply
training or holdout events. Events must fall within the current continuous
opt-in period. A fork requires an exportable adaptation of the exact source.
Revisions never count as forks. No display receipts, estimated exposures,
dismissals, contact details, request metadata or free-form event context
enter the file. Keep generated snapshots and reports out of Git and remove
them after use.

### Legacy inputs

The reader preserves v1 ingredient IDs, v2 structured measures and v3
publication and topology metadata under their original contracts. Legacy
snapshots lack authoritative cutoff eligibility. Their original comparisons
remain reproducible, but `replay` requires v4. Recapture the source to obtain
missing fields. The evaluator never invents measures or infers a current
edition from the last readable row.

Snapshot JSON is limited to 512 MiB, 32 nesting levels, and 16 million nodes.
Substitution and duplicate benchmarks are each limited to 32 MiB, 32 levels,
and one million nodes. The shared codec rejects duplicate keys before domain
validation.

## Leakage-safe temporal split

The `run` command uses `fixed-cutoff-full-catalog-v1`.

1. A recipe must have `created_at < cutoff`. Snapshots carrying publication
   time also require `published_at < cutoff`.
2. Events with `occurred_at < cutoff` are training data.
3. Events with `occurred_at >= cutoff` are holdout labels or context.
4. Models receive only the available catalog and training events.
5. In v4, candidates start with the recommendable current editions. Legacy
   snapshots start with all available versions. Remove every exact version
   the profile touched before the cutoff, including both sides of a fork.
6. There is no negative sampling.

The inequalities are strict. A recipe or event exactly at the cutoff stays out
of training. Timestamp and event UUID define deterministic event order and the
latest save/rating state when timestamps tie.

### Relevance

The original comparison uses binary exact-version relevance. A held-out version is relevant
when its final held-out save state is true, its final held-out rating is at
least four, or a fork names it as the source. A view alone, a removed save
or a rating below four cannot create a positive label.

Repeated signals collapse to one profile/version label. Labels unavailable at
the cutoff or already used in training are filtered and counted instead of
silently becoming misses. Unobserved versions are not asserted to be negative.

## Fictional cook comparison

The [timeline](../../docs/recommenders.html) uses a separate
[48-recipe catalog](../src/recipe_lab_evaluation/comparison_fixture.py).
The eight-version regression fixture stays intact. Seed 331 generates 96
background cooks. Each of three fictional cooks has an independent story
with seven saves, one five-star rating and a final save after the cutoff
of September 1, 2026 at 00:00 UTC. The full snapshot must pass all 11
collaborative readiness checks.

Each replay starts with the same background activity. Only the selected
cook's actions through the displayed step enter training. The other two
stories never influence the ranking. At each step, all four v1 models
rank the same unseen dishes. The pool shrinks from 48 to 40 as the cook
saves or rates recipes. The example uses the offline baseline before the
member shelf's personal explanation filter. The separate `content-v2`
experiment plays no part in these results.

Arrows compare a recipe's full rank with its rank at the preceding step
in the same model, including moves from outside the top four. Selecting a
card compares ranks across models. Collaborative follows Content until
step five, when each cook has sufficient overlap with other profiles.
Hybrid can use different evidence for each dish.

**Results** keeps the last lists in place and reveals the final save.
A list gets one point for each of the eight saves in its top four just
before the save. The rating informs later rankings and earns no points.

| Fictional cook | Baseline | Content | Collaborative | Hybrid |
| --- | ---: | ---: | ---: | ---: |
| Mira | 6 | 6 | 3 | 5 |
| Theo | 4 | 2 | 2 | 4 |
| June | 1 | 3 | 1 | 2 |

These scripted outcomes illustrate ranking behavior and cannot establish
which model works best for real cooks. The [generation command and tests](../README.md#rebuild-the-four-model-comparison)
reproduce the page and check the ranks against the scorers. The output
includes the visible lists, rank changes, explanations, scripted actions,
and reproduction details. The background histories and fitted models
stay out of the browser.

## Content study

From `ml/`, run `python -m recipe_lab_evaluation content-study --validation-only`
to reproduce selection without reading the final cohort. Omit the flag to
verify the frozen [content policy](models.md#content-v2) and evaluate the
holdout. Each report records the protocol, snapshot hashes, parameters and
aggregate results. The regular `run` comparison and `content-v1` stay frozen.

Each fictional v4 cohort has 13 different cooks and 15 held-out positives.
The cohorts reuse a small catalog. Current eligibility and exclusions precede
ranking. All candidates fit within the retrieval budget. Frequencies come
only from eligible candidates available to that cook before the cutoff.
There are no real-member exports or observations in this study.

### Validation

The first control removes edition-number proximity and weights ingredients
and title 2 to 1. It uses the new scorer's signed profile and deterministic
tie breaks, so its difference from v1 includes more than a weight change.
Each following control changes one setting from that starting point.
Higher NDCG@4 rewards placing held-out positives earlier among four slots.

| Comparison | March 1, 2026 | May 1, 2026 |
| --- | ---: | ---: |
| Baseline | 0.568252 | 0.384648 |
| Frozen content v1 | 0.589832 | 0.489017 |
| Ingredients and title | 0.428341 | 0.432623 |
| Inverse frequency | 0.466972 | 0.394093 |
| Categories | 0.428341 | 0.432623 |
| Cooking actions | 0.389879 | 0.432623 |
| Per-serving quantities | 0.379808 | 0.432623 |
| Relationships | 0.505264 | 0.432623 |
| Neutral unsaves | 0.505264 | 0.465752 |
| Omitted views | 0.418269 | 0.433148 |
| Family limit | 0.428341 | 0.328005 |
| Selected structured combination | 0.524209 | 0.471610 |

All eight structured variants use categories, actions, quantities, relationships
and the family limit. Select by equally weighted mean validation NDCG@4.
Break ties in enumeration order with ordinary before inverse frequency,
neutral before −3 for unsaves and omitted before +1 for views. Inverse
frequency, neutral unsaves and omitted views won among those variants at
0.497910. Frozen v1 beat that combination on both cutoffs. Lock these
settings before reading the July cohort. A mismatch stops the command.

### July 1, 2026 holdout

The first four rows measure ranking without requiring explanations. The last
two are diagnostics using each serving scorer's personal explanation rule.
No settings were selected using these results.

| Ranking | NDCG@4 | Recall@4 | Mean families | Empty slots out of 52 |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 0.489860 | 0.576923 | 3.307692 | 0 |
| Frozen content v1 | 0.444164 | 0.615385 | 2.846154 | 0 |
| Content v2 without family limit | 0.577766 | 0.653846 | 2.384615 | 0 |
| Content v2 | 0.543896 | 0.615385 | 3.615385 | 2 |
| Baseline with explanations | 0.533654 | 0.576923 | 2.538462 | 8 |
| Content v2 with explanations | 0.423077 | 0.461538 | 2.153846 | 23 |

The family limit traded relevance and two positions for variety. Across
cooks, v2 beat v1 on NDCG@4 four times, tied four times and lost five times.
History counts distinct editions at either end of an interaction. Family
and revision slices restrict the positive labels while preserving all
competing candidates. They can overlap the history groups.

| Slice | Cooks | Baseline NDCG@4 | Content v1 | Content v2 |
| --- | ---: | ---: | ---: | ---: |
| Cold, no history | 2 | 0.000000 | 0.000000 | 0.500000 |
| Sparse, 1–2 editions | 5 | 0.664871 | 0.726186 | 0.500000 |
| Established, 3+ editions | 6 | 0.507304 | 0.357201 | 0.595107 |
| Novel family | 10 | 0.367475 | 0.377413 | 0.507064 |
| Related family | 3 | 0.897809 | 0.666667 | 0.666667 |
| Revision | 1 | 1.000000 | 1.000000 | 1.000000 |

Cold v2 scores depend on title tie breaks. Neither scorer can explain a
personal match for those cooks. The fictional catalog has no staple dictionary.
The sparse-history loss, limited explanation coverage and very small
scripted groups rule out a claim of member benefit. Keep the baseline as
the default. Activation requires a separate review.

## Bounded retrieval replay

From the [configured research workspace](../README.md#set-up), choose one
input per command. The first two commands require no database. The third uses
an existing synthetic v4 snapshot.

```powershell
python -m recipe_lab_evaluation replay --fixture catalog
python -m recipe_lab_evaluation replay --fixture stress
python -m recipe_lab_evaluation replay --snapshot snapshots/demo-v4.json --output reports/demo-v4.json
```

The fixed catalog includes corrections, adaptations, several families,
unpopular dishes, sparse and conflicting histories, and missing visibility
evidence. Each profile has more than four eligible unseen choices. The
stress fixture adds enough candidates to exceed the default retrieval
budget. Both use the same cutoff and deterministic profile definitions.

For each profile, full scoring and bounded retrieval start from the same
eligible unseen IDs. Both use the same bounded history, the
[production baseline scorer](models.md#baseline-v1) and normalization over
that complete pool. The replay freezes
`baseline-v1-shortlist-v1` at the default serving bounds.

1. Reserve 50 of the 2,000 version slots for candidates. The smaller of the
   profile record limit (5,000) and remaining slots (1,950) sets the effective
   history cap. Prefer active saves, high ratings, distinct adaptations and
   then distinct views. Both ends of an adaptation can supply a source.
   Deduplicate source IDs and keep at most 1,950.
2. Subtract those source IDs from 2,000. If the eligible pool fits, keep
   every candidate. Otherwise reserve up to half the candidate slots for
   versions with the most distinct ingredients shared with the sources.
   Break overlap ties by global score. Fill remaining slots in global score
   order, skipping duplicates.
3. Break retrieval ties by trimmed lowercase title, trimmed original title,
   version number and UUID. The synthetic comparison uses deterministic text
   ordering. A database with a different collation can break ties differently.
   Apply the same final baseline tie rules to both rankings.

**Shortlist recall** divides the total eligible positive labels retrieved
across profiles by all eligible positive labels. It is independent of K.
At K=1 and K=4, compare precision, recall, NDCG and coverage against the
full unseen population, so a relevant item lost in retrieval remains a
miss. Each relevance target reports its own eligible profile count.

| Target | Which candidate earns credit for a positive holdout event? |
| --- | --- |
| Exact edition | Only that exact version, if eligible and unseen at cutoff |
| Stable recipe | The eligible unseen edition of the same `recipe_id` at cutoff, even when the event concerns a later correction |

A shared lineage alone never earns credit. At most one edition of a stable
recipe can compete. The baseline applies no quota across distinct adaptations
in one family. This replay measures retrieval before the member shelf's
explanation and staple filters. It excludes private dismissal history and
cannot reproduce a particular member's Home page.

The `recipe-lab-retrieval-replay-report-v1` run ID hashes the canonical
provenance document. It includes the snapshot schema and digest, UTC cutoff,
eligibility policy, `current-edition-retrieval-replay-v1` protocol, model
version, weights, caps, K values and tie rules. The aggregate report
omits recipe titles, raw IDs and input limitation prose. An empty target
has null metrics. With no eligible positives for either target the report
status is `insufficient_data`.

## Recommendation metrics

For profile `u`, let `C_u` be the complete candidate set, `R_u` its eligible
relevant set, `k_u = min(K, |C_u|)`, `L_u` the first `k_u` ranked items, and
`H_u = |L_u intersection R_u|`.

```text
Precision@K_u = H_u / k_u
Recall@K_u    = H_u / |R_u|
DCG@K_u       = sum(rel_j / log2(j + 1)) for j = 1..k_u
NDCG@K_u      = DCG@K_u / ideal_DCG@K_u
```

Precision, recall, and binary NDCG are macro-averaged over profiles having at
least one candidate and one eligible relevant item. Coverage is the union of
recommended exact-version IDs divided by the union of candidate IDs.

Training popularity for an item is its number of distinct interacting
profiles, divided by the maximum such count in the training prefix. The report
publishes mean recommended popularity, mean candidate-pool popularity, and:

```text
popularity_bias = recommended_popularity - candidate_popularity
```

A positive value means the recommendation list is more popular than the pool
available to those profiles. Reports include signed deltas from `baseline-v1`
and improvement in absolute popularity bias; neither direction is universally
better without product context. Published metric values use six decimal places
and `ROUND_HALF_UP`.

No eligible profile produces an `insufficient_data` report with null metrics,
not invented zero scores.

## Recommendation suites

The CLI and Python API deliberately differ:

- `recipe-lab-eval run` compares `baseline-v1` with `content-v1`.
- `run --collaborative` evaluates `baseline-v1`, `collaborative-v1`, and
  `content-v1` after the complete readiness gate.
- `run --hybrid` evaluates `baseline-v1`, `collaborative-v1`, `content-v1`, and
  `hybrid-v1` after the same gate. It is mutually exclusive with
  `--collaborative`.
- The Python `evaluate()` function adds only `baseline-v1`; callers explicitly
  provide other adapters. A hybrid call must also include content and
  collaborative comparators.

Every model in one report uses the same snapshot, split, cases, K values, and
metric implementation. Models appear in stable model-ID order. A failed
collaborative gate exits 3 before fitting and does not create or replace an
evaluation report, regardless of `run --strict`.

## Collaborative-data readiness

Readiness protocol `fixed-cutoff-collaborative-readiness-v2` asks whether a
snapshot has enough effective structure to run a collaborative-dependent
experiment. It does not fit or score a model and does not measure quality.

| Check | Minimum | Definition |
| --- | ---: | --- |
| Training profiles | 50 | Profiles with a pre-cutoff event |
| Available items | 8 | Exact versions available before the cutoff |
| Training events | 500 | Typed pre-cutoff event rows |
| Supported profiles | 40 | Profiles with at least 5 distinct training items |
| Supported items | 8 | Items observed from at least 3 training profiles |
| Observed training pairs | 200 | Distinct training profile/source-version cells |
| Nonzero signal pairs | 200 | Cells remaining after signed aggregation |
| Signal-supported profiles | 40 | Profiles with at least 5 nonzero signal items |
| Signal-supported items | 8 | Items with nonzero signals from at least 3 profiles |
| Temporal evaluation profiles | 20 | Profiles with usable collaborative candidate evidence |
| Temporal relevant items | 20 | Eligible unseen positives for those profiles |

Usable candidate evidence also applies the model's local minimums: five target
signal items, three supporting profiles per item, and two shared items per
neighbor. This prevents raw event volume, duplicated rows, cancelled signals,
or a dense but non-overlapping matrix from passing while every prediction falls
back to content.

Every check records actual value, minimum, pass state, and a stable failure
reason. The overall status is `ready` only when all checks pass. The aggregate
report contains snapshot schema, digest, cutoff, thresholds, counts, density,
sparsity, and fixed limitations; it excludes caller-controlled dataset labels,
snapshot limitation prose, titles, and raw IDs.

By default an insufficient readiness report is written and exits zero. With
`--strict`, the same report is written and exits 3.

### Synthetic readiness cohort

The committed `readiness_catalog_v2.json` fixture has eight invented recipe
versions and no events. The simulator refuses catalogs that already contain
events. Its defaults create 64 opaque profiles, five distinct training items
and two unseen holdout items per profile, a view plus save or rating for every
selected item, a 28-day training window, and a seven-day holdout window.

Five training items leave three unseen choices, so the original hybrid
benchmark keeps K=1 and K=3. With a v4 catalog, simulation preserves
eligibility and generates events only for recommendable current editions.

The result contains 640 training events, 256 holdout events, 320 distinct
training pairs, and 128 eligible relevant holdout items. Exposure is balanced
and holdout actions are deliberately positive. The seed, canonical catalog
fingerprint, and configuration determine all generated IDs, timestamps,
ordering, and dataset identity. This cohort verifies engineering paths; it does
not imitate people.

## Hybrid adoption guard

Report v3 adds `hybrid_adoption` for the complete hybrid suite. The primary K
is the largest requested cutoff. At each K, the reference is the simpler model
with the highest NDCG; exact ties prefer baseline, then content, then
collaborative.

`hybrid-v1` can receive `adopt_hybrid` only when:

- the report is complete and the primary K evaluates at least 40 profiles;
- primary-K NDCG lift is at least `0.010000`;
- NDCG and recall do not regress at any K; and
- coverage is no worse than `-0.050000` at any K.

Missing metrics, incomplete model sets, or mismatched support retain the simpler
model. A snapshot containing the complete simulator-assumption set is also
forced to `retain_simpler`, independent of its scores.

On the fixed cohort, hybrid NDCG is `0.718750` at K=1 and `0.887435` at K=3.
The primary-K gain over `content-v1` is `0.001028`, below the minimum, so the
policy retains content; synthetic provenance independently bars adoption. This
result must not be tuned into an artificial win. Adoption status neither
changes the CLI exit code nor deploys anything.

## Substitution benchmark

`substitution-run` uses schema `recipe-lab-substitution-benchmark-v1` and
protocol `curated-direct-rules-benchmark-v1`. It has no temporal split, profile
events, impression data, or model-adoption decision.

The aggregate report publishes exact-ranking and top-one accuracy,
expected-candidate recall, empty-result accuracy, direct-edge precision,
declared-constraint compliance, and coverage for ratio-or-guidance,
provenance-or-confidence, explanations, and exact caution text.

`engineering_validated` requires meaningful nonempty cases, exact expected
ordering, complete retrieval, direct outputs only, no declared-tag violations,
complete required fields and explanations, exact caution text, and correct
empty results. Other valid outcomes are `invalid` or `insufficient_data` with
stable reason codes. The report declares `learned_ranking_attempted: false` and
omits ingredient, relationship, recipe-context, and case IDs/names.

The committed six-case fixture validates deterministic rule execution and
reporting only. It does not measure taste, texture, conversion correctness,
cooking success, nutrition, cross-contact, or medical suitability.

## Duplicate-candidate benchmark

`duplicate-run` uses protocol `labeled-structural-pair-evaluation-v1` and
imports the production structural fingerprint builder and scorer. Cases have
expected `exact_duplicate`, `probable_duplicate`, or `distinct` labels plus
component relations and ordered reason codes. Category validation verifies the
claimed unit, reorder, quantity-scale, action, duration, temperature, or
adversarial perturbation rather than trusting a label.

The report publishes three-class confusion counts and accuracy, positive-class
precision and recall (exact and probable are positive), evaluated/category/
component/explanation coverage, scorer and fingerprint versions, parameter
hash, threshold, weights, work limits, and aggregate error categories. It
declares `advisory_only: true` and `learned_classifier_attempted: false`; raw
recipe IDs, profile IDs, prose, and caller-supplied labels are absent.

`engineering_validated` requires every classification, component relation,
ordered explanation, and required category to match. The benchmark is small,
synthetic, and lacks independent human adjudication or confidence intervals.
Perfect metrics cannot justify blocking publication, merging recipes,
plagiarism claims, or claims of culinary identity.

## Reproducibility and artifacts

The default recommendation run seed is `20260821`; the simulator default is
`20260822`. For root seed `s` and model ID `m`, the runner derives an isolated
unsigned 64-bit seed from the first eight bytes of:

```text
SHA-256(str(s) + NUL + m)
```

Adding or reordering one model therefore cannot change another model's random
stream. The current built-ins are closed form: content and collaborative record
or accept their seed without sampling, and hybrid derives isolated component
seeds. Exact rational arithmetic, deterministic decimal quantization, canonical
event state, sorted set-like inputs, and stable tie-breaks prevent input-order
and Python-hash drift.

Recommendation reports use schema
`recipe-lab-offline-evaluation-report-v3`. They include protocol/schema
versions, deterministic run ID, snapshot digest and cutoff, seed and K values,
split/filter counts, model versions and parameter hashes, metrics, baseline
deltas, warnings, limitations, aggregate collaborative artifact metadata, and
the optional hybrid decision.

Readiness, recommendation, replay, substitution, and duplicate reports use the same
sorted, newline-terminated canonical JSON envelope. Wall-clock generation time,
durations, host paths, and raw event/profile identifiers are excluded. With
equivalent normalized inputs, configuration, and code versions, report bytes
are identical.

## Status and exit behavior

| Situation | Default | `--strict` |
| --- | --- | --- |
| Recommendation split has no evaluable profiles | Write `insufficient_data`, exit 0 | Write the same report, exit 3 |
| Readiness gate is insufficient | Write `insufficient_data`, exit 0 | Write the same report, exit 3 |
| `run --collaborative` or `run --hybrid` gate fails | Exit 3 before fitting; no report written | Same |
| Substitution or duplicate benchmark is valid but not `engineering_validated` | Write report, exit 0 | Write the same report, exit 3 |
| Invalid input/configuration | Exit 2 | Exit 2 |
| Read/write or snapshot-export failure | Exit 1 | Exit 1 |

Retaining a simpler hybrid model is a successful completed evaluation and does
not fail strict mode.

## Limitations that travel with interpretation

- The bundled product seed has no preference events and cannot establish
  recommendation quality.
- Shared Demo Cook history may combine unrelated visitors and is not a coherent
  account-level profile.
- Persistent local browser/developer activity can contaminate a database; use
  an intentionally selected source and immutable snapshot.
- The snapshots exclude the local pilot's estimated displays. There is no
  randomized exposure evidence, so missing interactions cannot establish
  dislikes or causal effects.
- Mutable current save/rating tables cannot reconstruct historical state;
  append-only events begin only after their feature introduction.
- Exact-version relevance does not measure lineage quality, substitution
  usefulness, nutrition, safety, or cooking outcomes.
- The catalog, fixtures, and observed cohort are too small for significance,
  generalization, or deployment claims.
- The simulated cohort is intentionally balanced with positive holdout actions;
  readiness and scores on it are engineering evidence only.
- Substitution metadata is incomplete positive declaration, not proof of
  suitability or cross-contact safety; its benchmark has only synthetic cases
  and the live demo catalog has one outgoing candidate per source.
- The duplicate fixture is hand-authored and advisory, with no prevalence
  estimate, human adjudication, user outcome, or learned-classifier evidence.

Every result must be read beside its snapshot or fixed evaluator limitations.
Observed-data reproducibility and an online experiment would still precede any
serving decision; privacy review, artifact lifecycle, monitoring, API design,
and frontend presentation remain separate product work.
