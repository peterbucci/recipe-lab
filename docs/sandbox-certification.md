# Portfolio sandbox certification

**17 December 2026 · Live at 23:44 UTC.** The public site serves `cfab63c`. See [hosted checks and handoff](#hosted-checks-and-handoff) for the final state. This record covers [RCP-59C](https://github.com/peterbucci/recipe-lab/issues/279).

## Public demo before maintenance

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

## Automation preparation on 17 December 2026

The [#354 merge](https://github.com/peterbucci/recipe-lab/commit/f034cf5fd24f3dc6ba579f6d03fe104e13f34929) changes the deployment tooling. It requires a manual installation before the first automatic update. The previous December build, `05f0791`, is the fallback candidate.

| UTC | Observation |
| --- | --- |
| 21:26–21:28 | Staged the detached merge checkout and verified the reviewed source tree. The locked rehearsal interpreter loaded successfully. All 19 read-only checks passed on the existing service. The selector detected active resources and rejected the tooling change as an automatic update. |
| 21:29–21:30 | Started `05f0791` separately under systemd for 120 seconds using an isolated Docker label, runtime directory and loopback listener. When the test supervisor paused, readiness returned 503 after 26.4 seconds while process health stayed at 200. Both returned 200 after resume. The recommender page returned 200. |
| 21:31 | The supervisor recorded disposal for its scheduled deadline. The listener and temporary runtime directory were gone. No test containers, networks or volumes remained. Public readiness stayed at 200 on the existing checkout. |

This exercised the fallback in isolation. The protected rollback drill still needs to switch the selected checkout and both images together, confirm readiness through the proxy and reject sessions from the previous generation.

## Verification of the merged release on 17 December 2026

The [merge rehearsal](https://github.com/peterbucci/recipe-lab/actions/runs/50161118877) validated `f034cf5` with rollback to `05f0791`. The [archive](https://github.com/peterbucci/recipe-lab/actions/runs/50161118877/artifacts/17165938996) matched GitHub's SHA-256 checksum. All 14 checks passed. The report covers loopback TLS and leaves hosted controls unverified.

The first [main CI run](https://github.com/peterbucci/recipe-lab/actions/runs/50161119109) reported a missing document title during homepage recovery. The same revision passed on rerun, including [200 applicable baseline tests](https://github.com/peterbucci/recipe-lab/actions/runs/50161119109/job/154699328587) in the pinned browser. The underlying intermittent failure remains unresolved.

| UTC | EC2 observation |
| --- | --- |
| 21:48–21:49 | The staged checkout matched the reviewed tree. All 19 read-only checks passed on the September service. Public readiness returned 200, and the public recommender route still returned 404. |
| 21:51–21:52 | The release checker validated both December fallback image identities, pins and fresh digest scans under a 1 GiB limit. The EC2 security group allowed public HTTP and HTTPS. SSH was limited to EC2 Instance Connect. |
| 21:52–21:53 | The proxy proof matched the service and the private listener. HTTP redirected to HTTPS. Readiness returned 200 with no-store. The shared request limit was absent and the instance had no associated CloudWatch alarms. |
| 21:56 | The staged supervisor, checker and drop-ins passed systemd verification. A temporary unit resolved Trivy 0.74.0 from a read-only directory scoped to the checker. The active resource check prevented selection. The live units, checkout and route were unchanged. |
| 22:00 | The December fallback pins matched its retained evidence and detached checkout. They remain separate from the live environment. The CloudWatch alarm list was empty in the deployment region. |
| 22:02 | A disposable copy of the installed Traefik image used the documented middleware on loopback with external networking disabled. A test request passed. Of 122 requests with changing bucket headers, 93 returned 200 and 29 returned 429. A request after refill returned 200. The test container was removed. This did not exercise the production route or a reset. |
| 22:04–22:06 | The staged host checker again passed all 19 checks on the September checkout. The public readiness response was 200. The visit deadline remained 18 December at 06:23:53 UTC. |

## Publication of #354 on 17 December 2026

[Run 8](https://github.com/peterbucci/recipe-lab/actions/runs/50166732813) stalled before the first registry job ran any steps. GitHub showed no pending deployments to the reviewer. At 22:14 UTC the first attempt was cancelled and all jobs were rerun because the image bundle is specific to the attempt. Attempt 2 passed the build and scans and reached the normal environment review. After approval, [publication](https://github.com/peterbucci/recipe-lab/actions/runs/50166732813/job/154719277426) completed at 22:19 UTC.

The [release archive](https://github.com/peterbucci/recipe-lab/actions/runs/50166732813/artifacts/17171361649) matched GitHub's SHA-256 checksum. Its evidence matched commit `f034cf5fd24f3dc6ba579f6d03fe104e13f34929`, both required push runs, the registry scans and attempt 2. The copy retained on EC2 matched the extracted file byte for byte.

| Image | Registry digest and EC2 runtime ID | Platform configuration ID |
| --- | --- | --- |
| Backend | `sha256:ba47728c5ee69872feb790c4a866d64f266507fb8c4a23052726738be08be87b` | `sha256:f12345f4c06cb390890be86f9650f5b72dec044ae6b13223eb177788c23ef903` |
| Frontend | `sha256:f6e4a1435637584a41a1f8c63ce6afe1cb8bc4c59a363c4124e457c56da0b264` | `sha256:7cd9f530dd6773d7947c5c56a58be19b2ed15516bc4a547058ed0e34e0c1bec7` |

### Isolated EC2 tests of the published release

- **22:20–22:21 UTC.** The host pulled both images by digest. Docker reported the manifest digests as the runtime IDs. Both platform configuration IDs matched. The one-shot checker ran under a 1 GiB limit and passed both vulnerability and secret scans with Trivy 0.74.0. The candidate and fallback have separate, inactive checkout and image selections.
- **22:21–22:26 UTC.** All three generations of the 120-second loopback rehearsal passed. Each returned 200 for `/recommenders` with the playback controls and recipe link present. Two synthetic visitors exercised entry, storage, cookies and throttling. The database expired independently. Clean reseeding, interrupted disposal, refusal of old sessions and writes, and cleanup all passed. The public service stayed on September.
- **Capacity during rehearsal.** Across 299 approximately one-second samples the lowest available host memory was 4,755 MiB, the lowest free disk space was 6,651 MiB and the peak CPU reading was 100%. These measurements include the existing public sandbox on the shared host.
- **22:27-22:31 UTC.** A private loopback selection switched from `f034cf5` to `05f0791` and back to `f034cf5`. Each checkout ran with its verified pair of image IDs. Readiness and the recommender route returned 200 on all three starts. Both switches restored the seed and refused unexpired cookies, draft writes and publication attempts from the previous generation. No test containers, networks or volumes remained. All 19 host checks still passed on the public September service.
- **Capacity during rollback.** Across 220 samples, CPU averaged 56.4% and reached 100% at the 95th percentile. Of 28 samples at or above 95%, the longest run was four consecutive samples. All 46 probes from the host to the public Recipe Lab readiness route and MAGE homepage returned 2xx or 3xx within 271 ms. The drill did not change the shared Coolify route.

### Monitoring on 17 December 2026

- **22:33-22:35 UTC.** AWS reported a confirmed email subscription. A direct test reached the inbox. The EC2 role gained permission to send metrics only to the Recipe Lab namespace in the deployment region. Policy simulation allowed the intended write and denied both an unrelated namespace and alarm management.
- **22:37-22:40 UTC.** The host observer passed synthetic checks for multiple deadlines, late and unmatched disposal, duplicate starts, release rejection, exit 78 and a journal gap. A timestamp parsing failure in the initial test was corrected. A dynamic account could not query service state, so the observer now runs under its own locked, non-login identity without Docker access. A 20-second timer checks status and HTTPS readiness. It publishes state and the earliest unresolved deadline plus 60 seconds to CloudWatch each minute and on changes.
- **22:40-22:43 UTC.** A separate test alarm evaluated a simulated overdue deadline. CloudWatch recorded successful delivery to the notification service and the resulting alarm email arrived in the operator inbox. The test alarm was removed. Both ongoing alarms had actions enabled and reached OK. An omitted sample preserved the prior deadline in a metric query. This exercise did not stop the host or deliberately fail a public reset.
- **22:41 UTC.** All 19 host checks passed again. The public supervisor had zero restarts and retained its September checkout and original deadline. The readiness endpoint returned 200 and the public recommender route returned 404.
- **22:44 UTC.** A separate systemd unit emitted a synthetic start and matching disposal. Replaying the journal cursor did not duplicate the start. Only the matching deadline cleared. The public ledger retained its September deadline. Both ongoing alarms remained OK, the timer had recorded five consecutive healthy minute reports and the public supervisor still had zero restarts.

The September supervisor does not emit paired disposal events. Its 18 December 06:23:53 UTC deadline remains in the observer ledger until an operator verifies disposal. A new healthy generation cannot clear that entry. CloudWatch uses one-minute periods, so email delivery can follow the deadline check. The timer does not change traffic or perform resets.

### Release reader and selection checks on 17 December 2026

- **22:50-22:52 UTC.** The selector scripts matched the reviewed merge. Both staged pairs of runtime image IDs matched the retained evidence and local Docker inventory. Systemd verified the staged units. All 19 read-only checks passed on the public service.
- **22:54-22:56 UTC.** The sandbox service account used the read-only repository credential to verify the current head, the publication attempt, the release archive digest, the retained evidence and both successful push runs. The selector recognized active resources. Against temporary links it left both the current merge and the older fallback unchanged. The manual publication was correctly ineligible for automatic selection.

- **22:57 UTC.** The restricted service cloned the public repository anonymously and checked out the expected detached revision in a temporary directory. Its Git tree and selector scripts matched the reviewed merge. A private copy of Traefik with synthetic credentials and the shared request limit returned 401 before authentication and 200 after authentication. The disposable copy exited. Public readiness stayed at 200 with zero supervisor restarts.

## Protected activation on 17 December 2026

The owner approved a maintenance window, including ending temporary visits. Only the Recipe Lab route was restricted. The previously recorded September deadline was cleared after the disposal check.

| UTC | Observation |
| --- | --- |
| 23:03–23:05 | Unauthenticated HTTPS returned 401. The September service stopped. The listener closed and no generation containers, networks, volumes or fail-stop marker remained. The host passed 19 checks on `f034cf5` and both running image IDs matched its publication. |
| 23:05–23:09 | Rolled back through the protected route to `05f0791` and restored `f034cf5`. Both switches restored the reviewed seed data, rejected the previous two visitors and blocked stale writes. Both builds served readiness and the recommender page. On each side, 120 requests with changing bucket headers produced 83 authentication challenges and 37 rate-limit responses. The allowance refilled. |
| 23:08–23:09 | HTTPS checks passed for readiness, catalog, session, demo entry, sign-in and the recommender. HTTP redirected to HTTPS. Sessions used secure cookie attributes. Missing CSRF proof returned 403. The external sign-in path was unavailable. Enabled publication after the protected rollback. |
| 23:16–23:19 | Merged [#355](https://github.com/peterbucci/recipe-lab/pull/355), a documentation-only change. Pausing the supervisor withdrew readiness in 25.3 seconds. A controlled restart verified disposal and automatically ran the selector. It retained `f034cf5` while the new push checks were pending. The old sessions and retries failed against the clean replacement. |
| 23:21–23:23 | Local component checks covered keyboard recovery to an unchanged draft after four expiry paths. An isolated virtual screen reader found the expiry notice and stay action in the release component. This did not test a native assistive technology on a visitor device. |

### Failure recovery during the protected window

From 23:25 to 23:33 UTC, a separate loopback stack used the same `f034cf5` images with a dedicated label, heartbeat directory and state. The test driver initially omitted the database deadline. The ownership check refused the operation. The driver then passed the supervisor's actual start and expiry times and the full checks ran.

- A killed supervisor left the process probe at 200. Readiness returned 503 after 28.33 seconds. The next start removed only validated leftovers and invalidated the old heartbeat.
- Two 24-request bursts through the shipped readiness function made one backend request. A third burst after 1.1 seconds made one more. The check ran inside the frontend against the running backend.
- Losing the database, API or frontend made readiness unavailable within 3.48, 3.34 and 0.28 seconds respectively. Each supervisor exited with code 1 after disposal.
- An injected proof error after verified disposal produced the test fail-stop marker and exit 78. No restart occurred after the 15-second restart interval. The test listener was closed and there were no labeled containers, volumes or networks. Removed the test state after verification.

### Automatic replacement through #355

[Push CI](https://github.com/peterbucci/recipe-lab/actions/runs/50181396466) and the [release rehearsal](https://github.com/peterbucci/recipe-lab/actions/runs/50181396371) passed on `cfab63ce34fa25e37de23ed39e7a60384dbfda48`. The first completion triggered a [selection-only run](https://github.com/peterbucci/recipe-lab/actions/runs/50183027194). After the second gate, [publication](https://github.com/peterbucci/recipe-lab/actions/runs/50183500475) built and scanned both images, received the configured environment approval and published the verified pair on attempt 1.

| Image | Registry digest and EC2 runtime ID | Platform configuration ID |
| --- | --- | --- |
| Backend | `sha256:df3da808a3c9d306079b564c9f23c733175548265116852ccfedf83b2591cf8e` | `sha256:e6c85458d1c9b9172e7f34da02a40e18ef06efb15463fad5515f190a5a48ae5d` |
| Frontend | `sha256:b28a630ddab881488f99c652fd44fabf1a33a4b2d55f918f2fb7d910131d3cdf` | `sha256:404091f4acf1dfc0626945b8927ca2debef9595f036ed33e0ef4b067de914137` |

The host verified eligibility at 23:34 UTC. An early end to the protected generation left no listener or owned resources. At 23:35 UTC systemd started the release checker. It verified ancestry and the rollback pair, pulled the new digests, ran all three isolated generations and selected the reviewed tree `c35713746b3c7e577ca12df560a1fb4f7d5205bf` at 23:40 UTC.

At 23:41 UTC all 19 host checks passed on the selected release. Both image IDs matched the retained evidence. The seed data matched before and after the stale-request check. Both prior sessions, writes, entry retries and publication attempts were refused. A new visitor could enter without seeing either predecessor's data. The service then stopped, leaving no generation listener, containers, networks, volumes or fail-stop marker. Systemd started the same release again at 23:42 UTC.

## Hosted checks and handoff

**Public access restored at 23:44 UTC.** The final generation started at 23:43 UTC on 17 December and expires at 23:43 UTC on 18 December. The protected instance had the reviewed catalog, verified database settings, zero visitor entries and zero sessions before opening. Removed the temporary access challenge, retained the proxy proof and shared throttle, and cleared the maintenance credentials.

- All 19 host checks and both runtime image IDs passed again after opening. HTTPS returned 200 on all six routes. Readiness, visitor endpoints and rendered visitor pages used no-store. HTTP redirected to HTTPS. MAGE returned 200.
- A separate browser opened the catalog, followed Explore Recommenders, advanced one step and returned to the start. The public sign-in page offered temporary entry, the reset deadline and the operator link. The two-visitor write and report checks ran under protection.
- The observer recorded one current deadline and no faults. The health alarm cleared at 23:45:56 UTC. At 23:46 UTC CloudWatch reported both alarms OK with notification actions enabled. The maintenance challenge caused the earlier health alarm.
- Across 1,949 host samples, available memory stayed at or above 4,292 MiB and free disk at or above 4,046 MiB. Mean CPU was 39.4% with a peak of 100% and a longest stretch at or above 95% of seven samples. After rehearsal, free disk was 5,960 MiB. Check free space before future updates.
- Future eligible changes require both push checks and the configured GitHub environment approval. The host selects a verified publication between generations. The observed selection followed a controlled early reset. The first full-day reset is still ahead. Review host tooling separately for changes outside the automatic path.

For unexpected personal or abusive material, [withdraw traffic and verify early disposal](portfolio-sandbox-deployment.md#early-reset-and-disposal). If an external copy exists, restrict access and restore, request removal, and keep the demo offline until disposal is verified.

[RCP-21](https://github.com/peterbucci/recipe-lab/issues/21) owns release selection, registry scans and manifest digests, deployment and post-deployment checks. Repeat affected certification on any different candidate. Record only the revision, immutable image identifiers, run links, times, pass or fail and sanitized observations. Never attach visitor data, secrets or raw logs.
