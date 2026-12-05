# Audit remediation tracker (GL-01 – GL-20)

Independent audit of `main` at `dec0a91`, December 3–4, 2026. Remediation was four stacked pull requests: [#51](https://github.com/roobm22/gentlemens-lunch/pull/51), [#52](https://github.com/roobm22/gentlemens-lunch/pull/52), [#53](https://github.com/roobm22/gentlemens-lunch/pull/53) and [#54](https://github.com/roobm22/gentlemens-lunch/pull/54). Only #51 reached `main` directly. #52–#54 were merged into stacked base branches, and [#56](https://github.com/roobm22/gentlemens-lunch/pull/56) landed that work on `main` on 2026-12-04 (`d09857a`). Lesson: retarget or merge stacked PRs from the bottom up, and confirm the commits are reachable from `main` before treating them as merged.

“Done” means the engineering work is implemented and tested and is now in `main`. **Pages** deployed from `d09857a` (build and deploy jobs succeeded). The **Worker is not yet released** and migration `0006` is not applied, so Worker-side findings (GL-08 pause, GL-12 reissue, GL-15 email safeguards, GL-16 HTTPS guard) are not live. A finding is **not** fully resolved while a listed production step or approval is outstanding. Live state is also recorded in the [operations log](operations-log.md).

| ID | PR | Correction | Engineering | Production step or decision still needed |
| --- | --- | --- | --- | --- |
| GL-01 Forms chronology | #52 | Importer refuses native conflicts, older or ambiguous responses; keeps Forms and import times and provenance; idempotent | Done | Form owner confirms the legacy Form is closed and its response count; any reconciliation needs approval |
| GL-02 Premature disclosure | #51 | One fail-closed publication check for site, archives and bridge; full-artifact inspection | Done | None (gate active on merge) |
| GL-03 Publication durability | #51 | `publish_reveal.py` writes canonical season inputs with three-way parity; survives rebuilds | Done | Name the reveal approver; run the reveal procedure after GL27 locks |
| GL-04 Rule drift | #51 | `rule_config.py` compares every rule-bearing field; bridge and Pages workflow refuse drift | Done | None (live API showed zero drift) |
| GL-05 Rate units | #52 | Unit-aware canonicalization; `4.00%` = `4.0` for rates; result validation | Done | None |
| GL-06 Cancelled/postponed | #52 | Handled once in the shared scorer used by site, archives and bridge | Done | Robert rules on exceptional cancellations ([open interpretations](open-rule-interpretations.md)) |
| GL-07 Aliases and Unicode | #52 | Accent/width-safe matching, per-question aliases, conflict detection, “Robert to rule” flags | Done | Robert rules on flagged free-text picks at settlement |
| GL-08 Rollback and caching | #53 | `SUBMISSIONS_PAUSED` server-side stop, accurate outage text, content-hashed assets, rollback order | Done (assets deployed with Pages) | Approved Worker release for the pause switch |
| GL-09 Mobile tabs | #54 | Six tabs in a 3×2 grid below 720px; no page overflow at 320–1280px | Done (deployed with Pages) | None |
| GL-10 Deployment gate | #51 | Read-only build with pinned deps and release checks; separate commit and deploy jobs; main-only write-back with checksummed manifest | Done (deployed) | Pages workflow ran build and deploy successfully on the `main` pushes for #51 and #56; confirm the next scheduled run |
| GL-11 Market freshness | #53 | Last valid observations kept, per-symbol dates, refresh status, conservative `as_of` | Done | None (frequency unchanged) |
| GL-12 Invitation reissue | #53 | Authorized, capped, idempotent reissue; old link revoked; additive migration `0006` | Done | Apply `0006` to production and release the Worker (approval); each reissue needs approval. **Since 2026-12-04 reissue is the lost-link recovery path, so `0006` must be applied before the Worker release that enforces mandatory links** ([procedure](operations-runbook.md#enforce-mandatory-invitation-links)) |
| GL-13 Lifecycle operations | #53 | [Operations runbook](operations-runbook.md), validated `lifecycle.mjs`, [operations log](operations-log.md) | Done | Use the runbook for the GL27 lock and reveal |
| GL-14 SQLite atomicity | #52 | `sqlite3 -bail`; mid-batch failure regression | Done | None |
| GL-15 Email safeguards | #54 | Explicit roster consent; shared announcements validated against the roster and refuse invitation links | Done | Check the private roster has explicit `emailOptIn` before the next import |
| GL-16 HTTPS | #51 | Worker redirects/refuses plain HTTP; zone and Pages plan documented | Done (code) | Zone owner enables Always Use HTTPS (approval); Worker release; HSTS deferred |
| GL-17 Recovery and custody | #53 | Restore procedure with bookmarks, `recovery-diff.mjs`, verification before reopening | Done (procedure) | Reconfirm the accepted 7-day window; decide on an independent encrypted checkpoint |
| GL-18 Release provenance | #53 | Live Worker verified to match `744c4fa`; tagged releases with rollback targets | Done (procedure) | Tag the next release; decide on Robert’s Cloudflare access and rehearse from a second computer |
| GL-19 Archive concurrency | #53 | Writers generate from the current branch tip and abort conflicting rebases | Done | Confirm the next weekly and monthly runs |
| GL-20 `ws` advisory | #54 | Wrangler 4.171.0 and vitest-plugin 1.10.3; `npm audit` reports 0 | Done | None |

**Decision of 2026-12-04 (not an audit finding).** After the audit, the maintainer reversed the earlier trust-based name-selection decision: every participant prediction write now requires the contestant’s own private invitation link (`fix/require-invitation-for-writes`). It is on `main` only after that PR merges and is **live only after** migration `0006` is applied and the Worker is released ([procedure](operations-runbook.md#enforce-mandatory-invitation-links)). Until then the live Worker still accepts tokenless writes. See the [architecture note](workers-d1-architecture.md#participant-access-since-2026-12-04).
