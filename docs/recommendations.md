# Recommendations and Offline Evaluation

Recipe Lab defaults to `baseline-v1`. The local member experiment can also run `content-v2`. Both scorers live in the backend. FastAPI never imports the offline package or trains a model.

## Current product status

**Featured** is the default on the member home page. An optional **For you** switch is available only in a local experiment with synthetic accounts. It is off by default and unavailable in the public sandbox and production. Public rendering, browsing, and the cookbook work independently.

| Endpoint | Audience and response |
| --- | --- |
| `GET /api/recommendations` | Research preview, disabled in the sandbox. Returns scores, components, weights, and explanation text. Only opted-in local members receive personalized rankings. All other callers use public aggregates. The frontend never calls this endpoint. |
| `GET /api/my/recommendations?limit=4` | A signed-in member choosing **For you**. The browser uses the same-origin proxy and the API derives identity from the session. The limit is 1–4, default 4. |

The member response carries `version: 1`, the actual `strategy` (`baseline-v1` or `content-v2`), `mode`, `items` and a nullable `receipt`. In `for_you` mode each item contains a `recipe` card with its exact version `id` and stable `recipe_id`, plus a `reason_code`. Both `featured` (no supported matches) and `disabled` return an empty list. The page keeps its existing Featured cards on empty results, timeout, or failure.

Both endpoints use `Cache-Control: private, no-store`. Only the active member's own history informs personal matches. The member response omits raw history and scoring inputs. Each nonempty **For you** result includes a signed receipt so the member can dismiss a recipe immediately. Neither ranking nor dismissal creates a display record.

## Try the shelf locally

Use [direct local services](development.md#running-services-directly) with an isolated, disposable PostgreSQL database and synthetic identities. Leave `SANDBOX_ENABLED=false`. Set `APP_ENVIRONMENT=local` and `MEMBER_RECOMMENDATIONS_ENABLED=1` in **both** the API and Next.js environments before starting them.

1. In `backend/`, run the normal migrations and `python -m app.seeds load`. Then add the optional pair in the same environment with PowerShell.

   ```powershell
   @'
   from app.db.session import SessionLocal
   from app.testing.recommendation_fixtures import seed_recommendation_examples
   with SessionLocal.begin() as session:
       print(seed_recommendation_examples(session))
   '@ | python -
   ```

2. Give both the API and local OIDC provider `OIDC_ISSUER=http://127.0.0.1:8200`, `OIDC_CLIENT_ID=recipe-lab-rcp32` and `OIDC_REDIRECT_URI=http://127.0.0.1:3000/api/auth/callback`. Leave the client secret empty. In a separate `backend/` shell with `RCP32_ACCEPTANCE=1` and `ACCEPTANCE_DATABASE_ISOLATED=1`, run `python -m app.testing.local_oidc_provider`.
3. Start the API on `127.0.0.1:8000` and Next.js on `127.0.0.1:3000` with `RECIPE_API_URL` and `NEXT_PUBLIC_API_URL` set to `http://127.0.0.1:8000`. Open [Recipe Lab](http://127.0.0.1:3000/), sign in as Alice and complete account setup.
4. Save **Garlic Chicken**, return home and open **For you settings**. Check only **Personalize recipe suggestions** and save. Leave the API collection flag at its default of `0`. Choose **For you**. The loading indicator should appear inside the button without moving the cards.
5. On **Garlic Chicken Pasta**, hover over, focus or tap the info icon in the upper right. Check that **Why this recipe?** credits the save. Select the crossed-eye **Not interested** button in the upper left. The card should offer **Undo** immediately. Open **For you settings** and choose **Download my data**. On a fresh test account, verify that the file contains the dismissal, `track_displays` is false and the `exposures` list is empty.
6. Close settings and select **Undo**. Check that the card returns and the dismissal disappears from **Hidden recipes** and the next download. Follow the title to the exact version. A subsequent revision must never silently replace that target, and a withdrawn version must stay unavailable.
7. Delay a response, then sign out or switch to a new Bob account. Alice's results must never appear for Bob. Verify that expiry, missing evidence and a failed request leave normal discovery usable. Check keyboard focus and status announcements as well as the phone layout.

### Comparing the local rankers

Run the walkthrough once with the default baseline. For a reviewed local experiment, set `MEMBER_RECOMMENDATION_STRATEGY=content-v2` on the API, restart it and reload Home. Verify the strategy on the member response. The research preview stays on the baseline. No member choice changes when switching strategies.

The new ranker uses categories, cooking methods, compatible amounts per serving and actual recipe relationships alongside ingredients and title. It keeps low ratings in the profile and uses only net positive evidence to find candidates. It takes one suggestion per family first, then a second only if space remains. A third never fills a gap. A rating of an earlier edition stays attached to that edition.

Every suggestion needs a positive score and a personal explanation. In addition to supported ingredient matches, the card can explain a shared method (`similar_method`), category (`similar_category`) or recipe family (`related_recipe`). A title match alone cannot justify a suggestion. If scoring encounters invalid input or arithmetic errors, the API tries the baseline and identifies it in the response. An empty or short valid list stays that way. Home retains Featured when there are no matches.

The [fictional holdout](../ml/docs/evaluation.md#content-study) exposed a tradeoff. The family limit improved variety, but after requiring explanations the new ranker left 23 of 52 slots empty compared with 8 for the baseline. Keep the baseline as the default pending separate review.

In the [80-cook follow-up](../ml/docs/view-study.md), counting views only for cooks who had done nothing else filled 77 of their 80 slots. The baseline still found more later favorites overall. The large-catalog test took 348 ms at p95 against a 300 ms target. A shorter candidate list changed two of the four suggestions. Both experiments remain offline.

### Choices and enrollment

All three choices default to off. Existing members keep their previous personalization and contribution choices. The migration leaves display tracking off for everyone. Changing choices leaves saves, ratings, views and adaptations intact.

| Choice | Effect |
| --- | --- |
| **Personalize recipe suggestions** | Uses the member's own history on Home and the research preview. Allows immediate dismissal of a **For you** card. Turning this off clears tracking consent and stops new personal suggestions and dismissals. |
| **Track recipe displays** | Allows estimated displays on both shelves while personalization and operator collection are enabled. Turning this off stops new records. Dismissals, Undo and restoration still work. |
| **Help improve suggestions for everyone** | Allows eligible activity from the current contribution period to count toward the local aggregate comparison. Rejoining starts a fresh period. The choice starts no training and cannot enable research exports from a member database. |

To test display collection, set `RECOMMENDATION_COLLECTION_ENABLED=1` on the local API, restart it and reload Home. First verify that the personal shelf still works without recording displays. In **For you settings**, enable **Track recipe displays** and save. Visit each shelf, wait for a card to qualify and check the download. Turn tracking off, then confirm that no new displays appear and **Not interested** still works.

For a reproducible comparison, start with fresh synthetic accounts in a disposable database. Enable all three choices for accounts in the report. Visit Featured and For you once each, run the aggregate report, then stop collection. Include a second account with contribution off as an exclusion check. Report both shelves even if either has zero qualifying displays. Stop immediately on a privacy failure, a mismatch between displayed and recorded editions or a failed deletion, expiry or recovery check. Never enroll real members under this procedure.

### What counts as a display

Home applies the same rule to both shelves. A card qualifies after at least half its area is visible continuously for one second in a visible, focused tab. Keyboard focus on an on-screen card control also qualifies for the same duration. The settings dialog pauses observation. The browser retries a transient failure once after another qualifying interval. These are **estimated exposures**. A returned list, a short scroll past a card and a background tab supply no evidence of attention.

The API signs an ordered set of exact versions for 15 minutes. Its signature binds the member, receipt ID, policy `local-v1`, strategy, artifact version, issue time and display permission. Each strategy uses its version name (`featured-v1`, `baseline-v1` or `content-v2`) as its artifact ID. The API issues Featured receipts only when tracking is active. Home checks the actual Featured order against the signed list before sending any acknowledgements.

The browser keeps receipts in memory. Changing any member choice invalidates earlier receipts. A **For you** receipt issued while collection is off can authorize a dismissal but cannot authorize a display when collection resumes.

All paths below are relative to `/api/my/recommendations`. Writes require a session and CSRF protection.

| Request | Behavior |
| --- | --- |
| `GET /settings`, `PUT /settings` | Read or replace `personalized`, `track_displays` and `contribute`. The response includes operator availability (`collection_enabled`), hidden recipes and, when eligible, the Featured receipt and exact list. PUT, DELETE and every export page require the quoted settings `revision` in `If-Match`. A different session or changed choices cause HTTP 412. Reload before retrying. |
| `POST /displays` | Requires active collection and tracking consent. Send the receipt, zero-based position and exact version. Only the matching member and a still-public current version qualify. Retrying a position creates no duplicate. |
| `POST /dismissals` | **Not interested** requires a valid **For you** receipt for this member, card position and exact public current version. It works even if display acknowledgement fails or never runs. The button sends no reason. The API accepts an optional `taste`, `seen` or `diet` code and stores no prose. |
| `DELETE /dismissals/{recipe_id}` | **Undo** or **Restore** in **Hidden recipes** restores the stable recipe even after opting out. A delayed dismissal using a receipt issued before restoration cannot hide it again. Other cards remain actionable. |
| `GET /export?page=1` | **Download my data** exports this account's choices, timestamps, unexpired estimated displays and active dismissals. Each page holds up to 100 of each record type. The browser stops with an error above 100 pages. Downloads exclude account IDs, signing keys and receipts. |

Dismissing a recipe excludes future editions of that recipe from personal results. Public Featured, ordinary discovery and other cooks' adaptations remain available. Dismissals last until restored or the account is deleted. Account deletion erases all pilot rows. [Isolated recovery](reference/recovery.md) clears the entire pilot so an old backup cannot reinstate revoked choices or reversed dismissals.

### Retention and comparison

Run these commands in `backend/` against the isolated database.

- `python -m app.recommendation_experiment report` compares aggregate counts with collection enabled. It includes only active members with all three choices on, using contributing displays from the current settings period within the last 30 days. For each existing preference event, credit the latest matching display for that member and exact version at or before the event and less than 15 minutes earlier. Count each displayed position at most once per outcome (view, save, rating of four or five, or adaptation of the source). The report writes no new preference events. It cannot establish causal lift, dislike from a missing click, or a cooking outcome from a save.
- `python -m app.recommendation_experiment purge` removes displays aged 30 days or more and dismissals restored at least 15 minutes ago, in batches of up to 1,000 per table. Run it daily and after a test run, even with both operator flags off. Check for skipped locked rows on the next run. Destroy the disposable database when finished.

Export and reporting exclude expired displays immediately. Restoring a recipe clears the reason and removes the dismissal from personal filtering, the hidden list and downloads immediately. The row retains the member, recipe and edition IDs and the dismissal and restoration times so the API can reject delayed retries until earlier receipts expire. Physical removal requires the purge command.

### Decision and rollback

To revert just the ranker, restart the API with `MEMBER_RECOMMENDATION_STRATEGY=baseline-v1`. This stops acceptance of content receipts and preserves existing choices and display attribution. Migration `20261214_0039` allows content display records. Downgrading to `0038` is blocked while any remain. Allow normal retention and purge to remove those records before a schema downgrade.

Success here means reproducing the match, exact link, account isolation and fallback above. Measure p95 API latency, SQL queries, rows and history size on seeded profiles including a large history. The starting p95 budget is **300 ms** and the client timeout is **1,500 ms**. Confirm both before a pilot.

Stop on any account leak, unsupported reason, stale or hidden card, browsing regression or sustained budget overrun. Set `RECOMMENDATION_COLLECTION_ENABLED=0` on the API and restart to reject new display acknowledgements while preserving personal suggestions, dismissals and saved choices. Members can still revoke tracking consent. Set `MEMBER_RECOMMENDATIONS_ENABLED=0` and restart the API to return `disabled` on the next member request. Clear the flag on Next.js and restart it to hide the switch on page load. Neither switch requires a schema change.

Synthetic checks cannot establish real-world usefulness. Public release requires [#21](https://github.com/peterbucci/recipe-lab/issues/21) and an explicit postlaunch decision. Before any real-member enrollment, review the 15-minute receipt and 30-day retention windows, verify cleanup, export, deletion and recovery on the target infrastructure, and approve a separate enrollment and stopping plan. [#268](https://github.com/peterbucci/recipe-lab/issues/268) covers the synthetic pilot only.

## Why the data model is useful for recommendations

Recipe Lab stores more structure than a typical recipe document.

Published versions have stable identifiers, ingredients use curated canonical identities, and saves, ratings, views, and adaptations are recorded against exact recipe versions. That creates cleaner signals for recommendation experiments than trying to infer everything from free-form recipe text.

The current experiments can work with signals such as:

- canonical ingredient overlap;
- recipe titles;
- exact published-version identity;
- saves;
- ratings;
- views;
- adaptations/forks; and
- the history available before a fixed evaluation cutoff.

Snapshot v4 supplies category and cooking action type IDs and optional serving counts to `content-v2`. The ranker makes no inferences from instruction prose, dietary suitability or substitution relationships.

## Online baseline: `baseline-v1`

`baseline-v1` is designed to be simple, explainable, deterministic, and cheap enough to run directly against the serving database.

It combines a global recipe score with an optional ingredient-similarity boost for signed-in members.

### Global score

The global score uses:

- Bayesian-smoothed rating quality;
- active saves;
- distinct users who adapted the recipe; and
- distinct users who viewed the recipe.

Rating quality receives the largest weight:

```text
global_score =
    0.55 * rating_quality
  + 0.20 * normalized_saves
  + 0.15 * normalized_adaptations
  + 0.10 * normalized_views
```

The rating component uses a neutral prior so a recipe with one high rating does not immediately outrank recipes with stronger evidence.

Support signals count distinct users rather than repeated actions from the same account.

### Member history

For an opted-in local member, the baseline can use positive history from the following signals.

| Signal                     | Strength |
| -------------------------- | -------: |
| Active save                |   `1.00` |
| Rating 4                   |   `0.50` |
| Rating 5                   |   `1.00` |
| Adaptation source or child |   `1.00` |
| View                       |   `0.25` |

Ratings below four and inactive saves do not create positive similarity anchors.

Recipes are compared using the Jaccard similarity of their canonical ingredient sets:

```text
similarity(A, B) =
    shared_ingredients
    / ingredients_in_either_recipe
```

For each candidate, the personal component is its strongest strength-adjusted match to the member's positive history.

When positive history exists:

```text
score = 0.60 * global_score + 0.40 * personal_similarity
```

Without usable positive history:

```text
score = global_score
```

The member query excludes exact versions touched anywhere in the recorded history, even outside the scoring budget. An explicit dismissal excludes the whole stable recipe. A save or rating stays on its original version. A readable older version can inform similarity, while its revision must qualify on its own merits.

### Bounded retrieval

The [configured bounds](reference/configuration.md#recommendation-bounds) cap the shortlist and profile history separately. Signed-in retrieval combines:

- globally strong public candidates; and
- candidates that overlap with bounded positive-history anchors.

Historical ingredient sets are separate from candidates. Only the publicly readable current version of each stable recipe can be returned. A hidden current version rules out the entire recipe. After ranking, the service rechecks selected IDs in bulk. The member endpoint repeats this check after loading card details and drops any stale results, even if fewer than four remain.

### Explanations

The scorer derives `similar_saved`, `similar_rated`, `similar_adapted` or `similar_viewed` from the interaction behind the winning match. Global support alone or overlap confined to common staples such as salt, water or olive oil earns no personal code. The member shelf filters those results before applying its limit. This leaves numerical scores and research-preview explanations unchanged.

## Offline recommendation research

Choose **Explore Recommenders** in the catalog or footer, or visit
`/recommenders` directly. Choose a fictional cook and press **Play** to see
how four v1 algorithms respond to each save and rating. Select any dish to
compare its ranks. **How it works** explains each approach and its fallback.

The page embeds precomputed results for three fictional cooks and 48 recipes.
It runs without sign-in, API calls or recording visitor activity, including
in the public sandbox. It does not enable personalized recommendations.
For the [offline timeline](recommenders.html), choose **Download raw file**
on GitHub and open the file in a browser.

The offline package lives under:

```text
ml/src/recipe_lab_evaluation/
```

It compares recommendation strategies using one evaluation protocol rather than giving each model its own custom metric or split.

Built-in models include:

| Model              | Purpose                                                                    |
| ------------------ | -------------------------------------------------------------------------- |
| `baseline-v1`      | Reference implementation shared with both online endpoints                |
| `content-v1`       | Content-based ranking from recipe structure and signed member history      |
| `content-v2`       | [Local content scorer](../ml/docs/models.md#content-v2) evaluated separately with `content-study` |
| `collaborative-v1` | User-neighborhood ranking from interaction patterns                        |
| `hybrid-v1`        | Deterministic rank fusion of baseline, content, and collaborative rankings |

The offline package does not run inside FastAPI and does not deploy a model.

## `content-v1`

`content-v1` represents each recipe using three feature groups:

- canonical ingredient IDs;
- normalized title tokens; and
- version number.

Its pairwise recipe similarity is:

```text
similarity =
    0.60 * ingredient_similarity
  + 0.30 * title_similarity
  + 0.10 * version_proximity
```

Ingredient and title similarity use Jaccard overlap. Version proximity is a small deterministic metadata term.

The model builds a **signed** profile from training interactions rather than treating every interaction as positive:

| Training signal   |              Weight |
| ----------------- | ------------------: |
| Active save       |                `+3` |
| Removed save      |                `-3` |
| Rating 1–5        | `-4, -2, 0, +2, +4` |
| Distinct view     |                `+1` |
| Adaptation source |                `+4` |
| Adapted child     |                `+4` |

Repeated events do not accumulate indefinitely. Current save/rating state is reconstructed from the event history available before the evaluation cutoff.

The candidate's affinity is the weighted similarity to the recipes in the member's training history.

`content-v1` is closed-form and deterministic. It does not train learned embeddings or use an LLM.

## `collaborative-v1`

`collaborative-v1` asks whether interaction patterns across profiles add useful information beyond structured recipe similarity.

It builds a signed profile-by-recipe interaction matrix from the same training signals used by `content-v1`.

Profiles become neighbors only when they share enough nonzero interaction history. Candidate scores are based on the signed preferences of qualifying neighbors.

The model is deliberately conservative with sparse data:

- profiles with too little history fall back to `content-v1`;
- items with too little support receive no invented collaborative evidence;
- profile pairs with insufficient overlap are not treated as neighbors; and
- zero-evidence candidates retain deterministic content ordering.

Collaborative evaluation is gated by a data-readiness check. A snapshot that does not contain enough support for a meaningful collaborative experiment is rejected before the model is fit.

Passing the readiness check means only that the offline experiment is technically supported. It is not a deployment or product-quality decision.

## `hybrid-v1`

`hybrid-v1` combines the rankings from:

- `baseline-v1`;
- `content-v1`; and
- `collaborative-v1`.

It uses deterministic rank fusion rather than assuming the raw model scores are directly comparable.

The route used for a candidate depends on the evidence available:

- **fallback** — baseline ranking when the profile has no usable signed preference signal;
- **content fallback** — content plus baseline when collaborative evidence is unavailable; or
- **hybrid** — content, collaborative, and baseline when collaborative evidence is supported.

The full hybrid route gives the most weight to content and collaborative evidence and a smaller weight to the baseline.

`hybrid-v1` also has a conservative offline adoption scorecard. A result must have enough evaluated profiles, improve the primary NDCG target, avoid regressions in NDCG and recall at the requested cutoffs, and stay within the coverage guardrail before the report can prefer the hybrid over a simpler model.

That scorecard still does **not** deploy anything. It only records what the offline evidence supports.

## Evaluation snapshots

The [v4 snapshot](../ml/docs/evaluation.md#snapshot-and-privacy-contract) separates **which edition could be recommended** from **which editions can supply features**. At one UTC cutoff it records the current edition, stable recipe and family IDs plus an eligibility flag. The exporter selects the latest edition published before that boundary and then checks visibility. A hidden or withdrawn current edition rules out the entire recipe, even if earlier editions are readable.

Readable feature rows carry the title, publication history, structured ingredients, and category and action type IDs. An ineligible current edition contributes only opaque IDs and a false flag. Missing visibility evidence or content removed since the cutoff can reduce coverage. Earlier snapshot formats retain their original limitations.

## Leakage-safe evaluation

Models receive only features and events from strictly before the cutoff. The evaluator reconstructs saves and ratings from ordered events. A positive interaction with a later edition can inform evaluation but cannot change earlier candidate features.

For v4, each profile starts with the eligible current editions. The evaluator removes every exact version touched before the cutoff, including both ends of an adaptation. The remaining list is shared across rankers. The evaluator uses no negative sampling.

## Relevance

A held-out recipe version is treated as relevant when the held-out behavior includes one of these positive outcomes:

- final save state is active;
- final rating is at least four; or
- the member adapts that version.

Views provide context only. Unobserved recipes are not known dislikes.

The [retrieval replay](../ml/docs/evaluation.md#bounded-retrieval-replay) measures exact editions and stable recipes separately. A cook who saves tomorrow's correction can give today's eligible edition credit in the stable-recipe comparison only. An adaptation with a different recipe ID earns no credit just for belonging to the same family.

## Metrics

All models are evaluated with the same candidate sets and metric implementation.

Reports include:

- Precision@K;
- Recall@K;
- NDCG@K;
- catalog coverage; and
- popularity bias.

Non-baseline models also report their deltas from `baseline-v1`.

Popularity bias compares the popularity of recommended recipes with the popularity of the candidate pool available to the same profiles. The signed direction is reported rather than automatically labeling more or less popularity as better.

Metrics are deterministic and serialized to six decimal places.

## Reproducibility

Reproducibility is part of the evaluation contract.

Evaluation runs use:

- one immutable snapshot;
- one cutoff;
- stable event ordering;
- stable candidate ordering;
- deterministic model IDs and parameters;
- fixed tie-break rules; and
- model-specific seeds derived from the run seed.

Closed-form models record the seed for provenance even when they do not consume randomness.

Equivalent snapshots, parameters, seeds, and K values are expected to produce the same report.

The repository's ML tests verify these properties.

## Running the evaluator

The normal evaluator automatically includes `baseline-v1` and `content-v1`.

A typical run looks like:

```powershell
recipe-lab-eval run `
  --snapshot snapshots/example.json `
  --k 5 --k 10 `
  --seed 20260821 `
  --output reports/recommendations.json `
  --strict
```

Add collaborative evaluation with:

```text
--collaborative
```

or run the complete hybrid comparison with:

```text
--hybrid
```

Collaborative and hybrid runs first apply the collaborative-readiness gate.

To compare full-catalog ranking with bounded retrieval on fictional cooks, run these commands from `ml/` after [setup](../ml/README.md#set-up).

```powershell
python -m recipe_lab_evaluation replay --fixture catalog
python -m recipe_lab_evaluation replay --fixture stress
```

Check shortlist recall separately from final ranking at K=1 and K=4. Both rankings use the same history budget. The stress fixture exceeds the serving limit, so it can reveal relevant items lost before ranking. The replay excludes private dismissals and the Home explanation filter.

The evaluator also exposes a lower-level Python API for focused model tests, but qualifying comparisons should use the shared split and metric implementation rather than custom one-off evaluations.

See [Testing](testing.md) for how the ML suite is verified in the repository.

## Privacy and data lifecycle

The online and offline paths have different privacy boundaries.

### Online

A signed-out request uses only aggregate activity for public recipes.

A signed-in request may read:

- the current member's active saves;
- the current member's ratings; and
- that member's view, save, rating, and adaptation events.

The online scorer does not persist its ranking, scores, explanation output, derived profile, or fitted model state.

Account deletion removes the member's source interaction data under the account-lifecycle rules documented in [Security](security.md).

### Offline

Use only synthetic research fixtures. The PostgreSQL exporter rejects sandbox data and databases with any member accounts, including deletion tombstones and the local shelf's test members. For a disposable demo database, it includes only active demo profiles' events within their current shared-model contribution window. It excludes display receipts, estimated exposures and dismissals.

Real-member research exports remain disabled until [RCP-57](https://github.com/peterbucci/recipe-lab/issues/258) can enforce deletion and expiry for derived files. The account's own **Download my data** action and the local aggregate comparison are separate operations.

## What the results do and do not mean

The offline system is built to answer engineering questions such as:

- Does a model obey the fixed-cutoff boundary?
- Does it rank the complete candidate set deterministically?
- Does collaborative evidence add anything beyond structured content on a supported dataset?
- Does a hybrid improve the agreed metrics without violating coverage guardrails?
- Can the experiment be reproduced from the same inputs?

It does **not** establish, by itself:

- real-user lift;
- statistical significance;
- causal improvement;
- culinary correctness;
- dietary or allergy safety;
- calibration;
- long-term satisfaction; or
- that a model should be deployed.

Synthetic fixtures prove implementation and reproducibility. They are not evidence that one model is better for real Recipe Lab members.

Moving any offline model into the product would require a separate product, privacy, serving, monitoring, and artifact-lifecycle decision.

## Current limitations

The recommendation work intentionally remains limited.

Among the current limitations:

- the catalog and observed interaction history are small;
- the offline snapshot excludes estimated displays, and there is no randomized real-member comparison.
- views are weak behavioral evidence;
- removing a save does not necessarily mean dislike;
- exact ingredient overlap does not capture full culinary similarity;
- current content features do not model quantities, preparation, dietary suitability, or cooking outcomes;
- collaborative methods depend heavily on having enough overlapping interaction history;
- the baseline has no recency or popularity-dampening model; and
- none of the current offline comparisons establish online usefulness.

The local shelf tests the interaction design and serving behavior. These limitations still apply to any decision about a broader rollout.
