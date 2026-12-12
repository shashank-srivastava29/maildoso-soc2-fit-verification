# SOC 2 Type II fit verification for outbound account lists

The re-runnable stage of my Maildoso case-study workflow: **qualification / fit verification**.
It takes a list of companies and checks, from each company's own public pages, whether it meets the case's baseline:

1. a public statement by the company that it **has a SOC 2 Type II report** (URL, excerpt, date checked),
2. **US headquarters** and **50-500 employees** (from the company's public LinkedIn page),
3. which **trust-center platform** it uses, if any (SafeBase, Vanta, Drata, Conveyor, Whistic, Secureframe ...), because several of those platforms also sell security-questionnaire automation.

Every row ends with a verdict: `PASS`, `REVIEW` (a person must look) or `FAIL`, and the reason.

Built with Claude Code. Python standard library only; no LLM calls in this stage, so the same inputs give the same outputs.

## Run it

```bash
python3 verify_fit.py data/input_b2b_saas_35.csv output/qualified.csv --render --search --linkedin
```

| Flag | What it adds | Cost |
|---|---|---|
| (none) | Reads 8 likely pages per company: `trust.` and `security.` subdomains, `/trust`, `/security`, `/trust-center`, `/compliance`, `/legal/security`, homepage | Free |
| `--render` | Reads JavaScript trust centers (SafeBase, Vanta and similar render client-side) through the free `r.jina.ai` reader | Free (keyless, rate-limited) |
| `--search` | One Google query per company that is still not found: `site:<domain> "SOC 2 Type II"` via Serper. Needs `SERPER_API_KEY` | 1 Serper credit per query |
| `--linkedin` | HQ and size from the public LinkedIn company page, logged out, 12 s apart. Only for companies that already passed the SOC 2 check | Free, slow |

Every fetch is cached in `./cache`, so a re-run costs nothing and gives the same result. Delete `./cache` to re-check live.
Each run also writes `<output>.run.json`: page fetches, renders, search queries, LinkedIn reads and seconds. That file is where the measured costs come from.

## Input
`data/input_b2b_saas_35.csv`: `company, domain, linkedin_url`.
These are the 35 companies left after discovery and the B2B SaaS check (`data/classification_b2b_saas_55.csv` records all 55 with the reason for each exclusion).
Discovery came from job posts that mention "security questionnaire" (TheirStack jobs API, US companies with 50-500 staff, last 90 days); the exact request is in `discovery/theirstack_request.json`.

## Output
`output/qualified_35.csv`, one row per company:
`verdict, verdict_reason, soc2_type2, soc2_url, soc2_excerpt, soc2_on_own_domain, soc2_needs_review, rendered_with_reader, trust_platform, platform_sells_questionnaire_automation, li_size_band, li_members, li_hq_city, li_hq_country, li_url, pages_checked, checked_on`.

Result of the run on 12 Dec 2026: **19 PASS, 8 REVIEW, 8 FAIL** (35 companies, 81 s from cache).

## Quality checks built in
- **Strict wording.** Only "SOC 2 Type II / Type 2" counts, in either order ("2026 Type II SOC 2 Report"). A bare "SOC 2" badge does not count.
- **Not finished yet.** "Underway", "in progress", "pursuing" and similar wording next to the claim sends the row to REVIEW.
- **Controls, not a report.** "SOC 2 Type II controls" sends the row to REVIEW (the case asks for a report).
- **Whose claim.** On articles (news, press, blog) the claim must name the company or use "we/our", or the row goes to REVIEW. This caught a blog post about a different company's audit.
- **Stale claims.** On articles, if the year nearest the claim is two or more years old, the row goes to REVIEW. ISO version years ("27001:2022") and "since 2013" are ignored.
- **Own domain.** The statement must sit on the company's domain, a subdomain, or the same brand reached by redirect (thatch.ai to trust.thatch.com).
- **Size rule.** The company's declared LinkedIn size band decides; the LinkedIn member count is the cross-check. If they fall on opposite sides of 50 or 500, the row goes to REVIEW.
- **Trust platform.** Detected from page markers and from the DNS record of `trust.` / `security.` subdomains (e.g. a CNAME to `*.portals.safebase.io`).

## Manual steps (by design)
1. **B2B SaaS check** before this stage (homepage read; reasons recorded).
2. **Read every PASS excerpt** and decide every REVIEW row. On this run that review agreed with the automatic flags on all 35 rows.
3. **Ownership check**: a subsidiary of a large group is excluded (ServiceChannel, part of Fortive since 2021) because its security program and buying sit with the parent. Not automated.
4. **HQ conflicts** between sources are resolved by hand and written down (e.g. LinkedIn says New York, YC says London).

## Limitations
- A statement that exists only as an image, a PDF behind a form, or a page the reader cannot render is missed (false FAIL). `--search` reduces this; it does not remove it.
- LinkedIn data is self-declared and logged-out pages can be rate-limited; the script slows down and never retries around a block.
- A trust-center platform shows the company *could* have questionnaire automation, not that it bought it.
- Discovery only finds companies that are hiring for this work right now; it misses companies with the same pain that are not hiring.
- Websites change: a live re-run can differ from the cached result.

## Measured cost of this run
See `measured_costs.csv`. On free tiers the cash cost was $0. Units used for the 55 discovered companies: 80 TheirStack job records + 1 probe, about 557 plain page fetches, 20 page renders, 20 Serper queries, 22 LinkedIn page reads.
