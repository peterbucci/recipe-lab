# Portfolio sandbox certification

**17 December 2026 · New release pending.** This record covers [RCP-59C](https://github.com/peterbucci/recipe-lab/issues/279). Keep the candidate behind protected access until both the release checks and the host review pass.

## Existing public demo

The [September EC2 rehearsal](https://github.com/peterbucci/recipe-lab/pull/311) verified how Docker resolves both application images on the host. On 17 December at 20:25 UTC, the service was active and its installed source matched the [September publication](https://github.com/peterbucci/recipe-lab/actions/runs/35997012592) at `d374382`. Both running image IDs matched the recorded manifest digests.

The public catalog was reachable and the sign-in page still showed the earlier account expiry message. The public `/recommenders` page was missing. [Check the running images and supervisor revision](portfolio-sandbox-deployment.md#what-a-merge-does) again before switching releases.

## Scope decision

The [owner’s 16 September decision](https://github.com/peterbucci/recipe-lab/issues/276) covers a personal portfolio aimed at prospective U.S. employers. Anyone worldwide may reach the URL. Recipe Lab does not enforce a geographic restriction.

Visitors get separate temporary accounts. Published recipes and profiles are public. Free text can still contain personal information. The [shared deadline](operations.md#sandbox-retention) is at most 24 hours from environment creation, even for visitors who arrive late. An operator can reset sooner. Signing out ends access immediately and leaves published work visible until reset.

Uploads are unavailable. Saves, ratings and follows work during the visit. Keep visitor activity out of ads, profiling, session replay, model training and evaluation, research exports and external AI services. The recommender walkthrough uses fictional activity.

The owner deferred [RCP-54](https://github.com/peterbucci/recipe-lab/issues/254) only while these limits hold. This product decision makes no claim of a legal exemption, legal review or data protection officer approval. RCP-54 stays open and is required before persistent community use with durable third-party publications or any claim of exceptional erasure. Reassess immediately if targeting, retention or data uses change, or an actual erasure need arises.

## Merged revision under review

The baseline is [`90f4ce91210a99fb49d0423a56c37c98b388fe79`](https://github.com/peterbucci/recipe-lab/commit/90f4ce91210a99fb49d0423a56c37c98b388fe79) on `main`, after [#352](https://github.com/peterbucci/recipe-lab/pull/352).

| Evidence | Scope |
| --- | --- |
| [Full CI passed](https://github.com/peterbucci/recipe-lab/actions/runs/50127711293) | 1,026 backend tests, 1,294 frontend tests, three sandbox browser journeys, contracts, architecture, accessibility and visual baselines, production images, safe source and community release checks. |
| [Release rehearsal passed](https://github.com/peterbucci/recipe-lab/actions/runs/50127711256) | Scanned images over loopback TLS, PostgreSQL on a 512 MiB memory filesystem, 120-second deadline. Two synthetic visitors, independent database expiry, clean reseeding, refusal of stale sessions and publication requests, and removal of the rehearsal resources. |

The schema 1 artifact for this run recorded these local image IDs. The [job log](https://github.com/peterbucci/recipe-lab/actions/runs/50127711256/job/154566362420) records the sandbox result separately.

- Backend `sha256:6beef52069bc8bdac09ec35ac3eaa3fa8aca4fd0e02e6677139eafaf3a8f4211`
- Frontend `sha256:f53678588a07aa1fe31c85af30ed92f3a58c6e6223395b7afc304c7a3d8e206c`

Deployment requires separate registry manifest digests.

**Finding.** A lost entry response could cause a server error on retry when the database returned the session deadline in a different time zone. The fix normalizes cookie dates to UTC without extending access.

## Follow-up after #353

On 17 December the [merged correction](https://github.com/peterbucci/recipe-lab/commit/05f079198a1f3c4d57f2ed753a574dfb0c3c5a9c) passed [full CI](https://github.com/peterbucci/recipe-lab/actions/runs/50135321698) and all 14 [release checks](https://github.com/peterbucci/recipe-lab/actions/runs/50135321516). The [schema 2 report](https://github.com/peterbucci/recipe-lab/actions/runs/50135321516/artifacts/17153818092) names that same commit. Three disposable generations ran over loopback TLS with a 120-second lifetime. The [expanded checks](testing.md#portfolio-sandbox-checks) covered repeated entry, the request limit, independent database expiry, recovery from interrupted early disposal, rejection of old sessions and writes, and cleanup.

The report identifies the following local images and marks hosted controls as unverified.

- Backend `sha256:0b9b1620ae4b62159a7ae80a4a68a030d546c154322903c9868959b4cd736c44`
- Frontend `sha256:d15aab373efb295b285e369ef6b06cd4faf0317af06918e0e70eadb8cd6d770d`

## Isolated EC2 rehearsal on 17 December 2026

The [approved publication](https://github.com/peterbucci/recipe-lab/actions/runs/50139402518) for `05f079198a1f3c4d57f2ed753a574dfb0c3c5a9c` produced [release evidence](https://github.com/peterbucci/recipe-lab/actions/runs/50139402518/artifacts/17159567742) at 20:24 UTC. The host verified both manifest digests and matching platform configuration IDs. The release checkout remained detached and separate from the public service.

| Image | Registry digest and EC2 runtime ID | Platform configuration ID |
| --- | --- | --- |
| Backend | `sha256:81e02ad289276c52c44714af87727931885dbc121ebdaf868d410972b3699d5d` | `sha256:4098a245d8b69f851a701fe76d7246d1e178cfe503b0f566f353c80a7979e740` |
| Frontend | `sha256:1b58e70192a5dd78b37f612f64aa6b10f173595dde7d5d437c4ee7592b67fc9a` | `sha256:d33481cc18c1ecfbb406f037f2af0fc2d7156744f2d4e5d6a6aa20bec065e1fc` |

- **20:25–20:30 UTC.** The host had no swap. The existing database used tmpfs. Container logging and per-router access logs, metrics and tracing were off. The frontend listener was private. Neither API nor database published a host port. The regional AWS Backup inventory showed no plans or protected resources. The only owned EBS snapshot was labeled as predating the September deployment. Provider and independent monitoring review remains open.
- **20:30–20:31 UTC.** Both candidate images passed the host scan. The September pair failed the rescan and is excluded from rollback. Select a second verified release before changing public traffic.
- **20:31–20:36 UTC.** The repository rehearsal ran with a separate Docker label and loopback port so the live supervisor could keep running. Three synthetic generations used 120-second lifetimes. Secure cookies, visitor actions, request limits, independent database expiry, clean reseeding, stale session and write rejection, interrupted reset recovery and cleanup passed. The staged `/recommenders` returned HTTP 200. The final inventory contained zero test containers, networks or volumes. The public service remained on its existing revision.

## Hosted checks and handoff

**Public rollout pending.** The isolated test used loopback TLS. It did not switch the running supervisor or route visitors through the new build. Under protected access, complete the [host checklist](portfolio-sandbox-deployment.md#8-complete-hosted-certification), including rollback, independent alerts, capacity, HTTPS, shared request throttling across replacement, failure recovery, keyboard and screen-reader recovery, the public contact and the report path. A missing result blocks rollout of the candidate.

For unexpected personal or abusive material, [withdraw traffic and verify early disposal](portfolio-sandbox-deployment.md#early-reset-and-disposal). If an external copy exists, restrict access and restore, request removal, and keep the demo offline until disposal is verified.

[RCP-21](https://github.com/peterbucci/recipe-lab/issues/21) owns release selection, registry scans and manifest digests, deployment and post-deployment checks. Repeat affected certification on any different candidate. Record only the revision, immutable image identifiers, run links, times, pass or fail and sanitized observations. Never attach visitor data, secrets or raw logs.
