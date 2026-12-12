#!/usr/bin/env python3
"""
verify_fit.py: re-runnable fit verification for the security-questionnaire outbound case.

For each company in an input CSV it checks, from the company's OWN public pages:
  1. Is there a public statement that the company has a SOC 2 Type II report?  (URL + excerpt + date checked)
  2. Which trust-center platform hosts it, if any (SafeBase, Vanta, Drata, Conveyor, Whistic, ...).
     A company already on a platform that ships questionnaire automation is flagged, not dropped.
  3. Optional: HQ country and employee band from the company's public LinkedIn page (logged out, slow).
Then it writes one row per company with a verdict: PASS / REVIEW / FAIL and the reason.

Standard library only. Python 3.9+.
  python verify_fit.py input.csv output.csv                 # own-site checks only (free)
  python verify_fit.py input.csv output.csv --render        # also read JS-rendered trust pages via r.jina.ai
  python verify_fit.py input.csv output.csv --search        # also one Google query per company via Serper (SERPER_API_KEY)
  python verify_fit.py input.csv output.csv --linkedin      # also HQ + size from the public LinkedIn page (12 s pause each)

Input CSV columns: company, domain   (optional: linkedin_url)
Every fetch is cached in ./cache so a re-run costs nothing; delete ./cache to re-check live.
A run log (requests, paid calls, seconds) is written next to the output as <output>.run.json.
"""
import csv, json, os, re, sys, time, hashlib, html, datetime as dt, urllib.request, urllib.error, urllib.parse

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
os.makedirs(CACHE, exist_ok=True)
TODAY = dt.date.today().isoformat()
LOG = {"started": dt.datetime.now().isoformat(timespec="seconds"), "http_fetches": 0, "cache_hits": 0,
       "jina_calls": 0, "serper_queries": 0, "linkedin_fetches": 0}

# Pages a company usually uses to state its compliance. Order matters: own trust pages first.
PATHS = ["https://trust.{d}", "https://security.{d}", "https://{d}/trust", "https://{d}/security",
         "https://{d}/trust-center", "https://{d}/compliance", "https://{d}/legal/security", "https://{d}"]

SOC2_T2 = re.compile(r"SOC\s*[-‐-–]?\s*2(?:\s*®)?[\s,:-]*(?:\(\s*)?Type\s*(?:II|2)\b|\bType\s*(?:II|2)\s*SOC\s*-?\s*2\b", re.I)
SOC2_T1_ONLY = re.compile(r"SOC\s*[-‐-–]?\s*2(?:\s*®)?[\s,:-]*Type\s*(?:I|1)\b(?!\s*I)", re.I)
NOT_YET = re.compile(r"(in progress|underway|pursuing|working (?:towards|toward)|expected|planned|upcoming|in the process of|on track to)", re.I)

# Trust-center hosts. "qa" = the platform also sells security-questionnaire automation (public product pages,
# checked 12 Dec 2026). A hit is a signal to verify, not proof the company uses that feature.
PLATFORMS = [
    ("SafeBase (Drata)", ["portals.safebase.io", "safebase.io", "powered by safebase"], True),
    ("Vanta Trust Center", ["assets.vanta.com", "powered by vanta", "trust.vanta", "vanta-trust", "app.vanta.com/trust"], True),
    ("Drata Trust Center", ["trust.drata", "drata.com/trust", "powered by drata"], True),
    ("Conveyor", ["powered by conveyor", "conveyor.com", "conveyorhq"], True),
    ("Whistic", ["whistic.com"], True),
    ("Secureframe Trust", ["secureframetrust.com", "powered by secureframe"], True),
    ("HyperComply", ["hypercomply.io"], True),
    ("Sprinto Trust", ["sprinto.com/trust", "trust.sprinto", "powered by sprinto"], True),
    ("TrustCloud", ["trustcloud.ai"], True),
    ("Hyperproof", ["hyperproof.io"], False),
]


def dns_platform(host):
    """Free check: follow a trust subdomain's CNAME (e.g. trust.acme.com -> acme.portals.safebase.io)."""
    import socket
    try:
        canonical, aliases, _ = socket.gethostbyname_ex(host)
    except Exception:
        return []
    names = " ".join([canonical] + aliases).lower()
    return [(n, qa) for n, marks, qa in PLATFORMS if any(m.split("/")[0] in names for m in marks if "." in m and " " not in m)]


class _Redirect308(urllib.request.HTTPRedirectHandler):
    """Python < 3.11 does not follow HTTP 308; treat it like 307."""
    def http_error_308(self, req, fp, code, msg, headers):
        return self.http_error_307(req, fp, code, msg, headers)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if code == 308:
            code = 307
        return super().redirect_request(req, fp, code, msg, headers, newurl)


urllib.request.install_opener(urllib.request.build_opener(_Redirect308))


def _key(s):
    return hashlib.sha1(s.encode()).hexdigest()[:20]


def fetch(url, timeout=20, headers=None, kind="http"):
    """GET with a disk cache. Returns (status, final_url, text)."""
    f = os.path.join(CACHE, kind + "_" + _key(url) + ".json")
    if os.path.exists(f):
        LOG["cache_hits"] += 1
        d = json.load(open(f))
        return d["status"], d["final_url"], d["text"]
    LOG[{"http": "http_fetches", "jina": "jina_calls", "li": "linkedin_fetches"}[kind]] += 1
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=headers or UA), timeout=timeout)
        status, final, raw = r.status, r.geturl(), r.read(2_500_000).decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        status, final, raw = e.code, url, ""
    except Exception as e:
        status, final, raw = 0, url, ""
    json.dump({"status": status, "final_url": final, "text": raw, "fetched": TODAY}, open(f, "w"))
    if kind == "li":
        time.sleep(12)  # logged-out LinkedIn: stay slow and polite
    return status, final, raw


def visible_text(raw):
    raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))).strip()


def excerpt(text, m, width=160):
    a, b = max(0, m.start() - width), min(len(text), m.end() + width)
    return ("..." if a else "") + text[a:b].strip() + ("..." if b < len(text) else "")


def owned_by(final_url, domain):
    """True if the page is on the company's own domain or a subdomain of it,
    or on the same brand under another ending reached by redirect (thatch.ai -> trust.thatch.com)."""
    host = urllib.parse.urlparse(final_url).netloc.lower().split(":")[0]
    if host == domain or host.endswith("." + domain):
        return True
    brand = domain.split(".")[0]
    return len(brand) >= 4 and host.split(".")[-2:-1] == [brand]


def platform_of(final_url, raw):
    blob = (final_url + " " + raw[:400_000]).lower()
    return [(name, qa) for name, marks, qa in PLATFORMS if any(m in blob for m in marks)]


def check_page(url, domain, render):
    status, final, raw = fetch(url)
    text = visible_text(raw) if raw else ""
    plats = platform_of(final, raw) if raw else []
    hit = SOC2_T2.search(text) if text else None
    rendered = False
    # Trust centers are often JavaScript apps: the raw HTML has no text. Ask a reader to render it.
    if render and status == 200 and not hit and (plats or "trust" in final.lower() or len(text) < 400):
        time.sleep(3.5)
        js_status, _, md = fetch("https://r.jina.ai/" + final, timeout=40,
                                 headers={**UA, "Accept": "text/plain"}, kind="jina")
        if js_status == 200 and md and len(md) < 800:  # rendered before the content loaded: wait longer once
            time.sleep(3.5)
            js_status, _, md = fetch("https://r.jina.ai/" + final + "#wait", timeout=60,
                                     headers={**UA, "Accept": "text/plain", "X-Timeout": "25"}, kind="jina")
        if js_status == 200 and md:
            text, rendered = re.sub(r"\s+", " ", md), True
            hit = SOC2_T2.search(text)
    return {"url": url, "status": status, "final_url": final, "text": text, "platforms": plats, "hit": hit, "rendered": rendered}


def serper_find(domain):
    k = os.environ.get("SERPER_API_KEY")
    if not k:
        return []
    q = f'site:{domain} "SOC 2 Type II"'
    f = os.path.join(CACHE, "serper_" + _key(q) + ".json")
    if os.path.exists(f):
        LOG["cache_hits"] += 1
        return json.load(open(f))
    LOG["serper_queries"] += 1
    req = urllib.request.Request("https://google.serper.dev/search", data=json.dumps({"q": q, "num": 5}).encode(),
                                 headers={"X-API-KEY": k, "Content-Type": "application/json"}, method="POST")
    try:
        links = [o["link"] for o in json.loads(urllib.request.urlopen(req, timeout=30).read()).get("organic", [])]
    except Exception:
        links = []
    json.dump(links, open(f, "w"))
    return links


def linkedin_firmo(url):
    """HQ and size from a public LinkedIn company page (logged out). Stops being polite: 12 s between calls."""
    if not url:
        return {}
    status, final, raw = fetch(url, kind="li")
    if status != 200 or not raw:
        return {"li_status": status}
    out = {"li_status": status, "li_url": url}
    # Declared size band (the company's own setting) is the rule; LinkedIn member count is the cross-check.
    m = re.search(r"[Cc]ompany size.{0,250}?([\d,]+-[\d,]+|[\d,]+\+) employees", re.sub(r"<[^>]+>", " ", raw), re.S)
    if m:
        out["li_size_band"] = m.group(1)
    m = re.search(r'"numberOfEmployees"\s*:\s*\{\s*"value"\s*:\s*(\d+)', raw)
    if m:
        out["li_members"] = m.group(1)
    m = re.search(r'"addressCountry"\s*:\s*"([A-Z]{2})"', raw)
    if m:
        out["li_hq_country"] = m.group(1)
    m = re.search(r'"addressLocality"\s*:\s*"([^"]+)"', raw)
    if m:
        out["li_hq_city"] = m.group(1)
    return out


def band_ok(band):
    nums = [int(x.replace(",", "")) for x in re.findall(r"[\d,]+", band or "")]
    if not nums:
        return None
    lo, hi = nums[0], nums[-1]
    return lo >= 50 and hi <= 500 if len(nums) > 1 else 50 <= lo <= 500


def verify(row, render, search, linkedin):
    d = row["domain"].strip().lower().replace("https://", "").replace("http://", "").strip("/")
    d = d[4:] if d.startswith("www.") else d
    pages, found, plats = [], None, {}
    urls = [p.format(d=d) for p in PATHS]
    for u in urls:
        pg = check_page(u, d, render)
        pages.append(pg)
        for name, qa in pg["platforms"]:
            plats[name] = qa
        if pg["hit"] and (owned_by(pg["final_url"], d) or pg["platforms"]):
            found = pg
            break
    if not found and search:
        for link in serper_find(d)[:3]:
            if owned_by(link, d) and link not in urls:
                pg = check_page(link, d, render)
                pages.append(pg)
                if pg["hit"]:
                    found = pg
                    break
    for host in (f"trust.{d}", f"security.{d}"):
        for name, qa in dns_platform(host):
            plats[name] = qa
    out = {"company": row["company"], "domain": d, "checked_on": TODAY}
    if found:
        ex = excerpt(found["text"], found["hit"])
        claim_window = found["text"][max(0, found["hit"].start() - 120): found["hit"].end() + 120]
        flags = []
        if NOT_YET.search(claim_window):
            flags.append("wording suggests not completed")
        if re.match(r"[\s\w]{0,12}controls?\b", found["text"][found["hit"].end(): found["hit"].end() + 25], re.I):
            flags.append("claims Type II controls, not a report")
        # Articles (news, press releases, blogs) can discuss SOC 2 in general, describe someone else, or be old.
        # Trust, security, product and home pages are the company speaking about itself now.
        url = found["final_url"].lower()
        article = re.search(r"//blog\.|/(news|press|blog|blog-posts|press-release|press-releases|press-releases-archive|announc)", url)
        brand = d.split(".")[0].lower()
        if article and not re.search(r"\b(we|our|us)\b|" + re.escape(brand), claim_window.lower()):
            flags.append("claim subject unclear (article may describe someone else)")
        if article:
            near = found["text"][max(0, found["hit"].start() - 300): found["hit"].end() + 300]
            near = re.sub(r"27001:20\d\d|since 20\d\d", " ", near)
            dated = [(abs(m.start() - 300), int(m.group(1))) for m in re.finditer(r"\b(20[0-3]\d)\b", near)]
            if dated:
                year = min(dated)[1]  # the year closest to the claim
                if year <= dt.date.today().year - 2:
                    flags.append(f"article dated {year}: may not be current")
        out.update(soc2_type2="yes", soc2_url=found["final_url"], soc2_excerpt=ex,
                   soc2_on_own_domain="yes" if owned_by(found["final_url"], d) else "no (hosted trust page)",
                   soc2_needs_review="; ".join(flags),
                   rendered_with_reader="yes" if found["rendered"] else "no")
    else:
        t1 = next((p for p in pages if p["text"] and SOC2_T1_ONLY.search(p["text"])), None)
        out.update(soc2_type2="not found", soc2_url=t1["final_url"] if t1 else "",
                   soc2_excerpt=excerpt(t1["text"], SOC2_T1_ONLY.search(t1["text"])) if t1 else "",
                   soc2_on_own_domain="", soc2_needs_review="Type I mention only" if t1 else "",
                   rendered_with_reader="")
    out["trust_platform"] = "; ".join(plats) or "none detected"
    out["platform_sells_questionnaire_automation"] = "yes" if any(plats.values()) else "no"
    out["pages_checked"] = " ".join(f'{p["url"]}[{p["status"]}]' for p in pages)
    # HQ and size are only checked for companies that already have a clean SOC 2 Type II statement.
    if linkedin and out["soc2_type2"] == "yes" and not out["soc2_needs_review"]:
        out.update(linkedin_firmo(row.get("linkedin_url", "")))
    # Verdict
    reasons = []
    if out["soc2_type2"] != "yes":
        reasons.append("no public SOC 2 Type II statement found")
    elif out["soc2_needs_review"]:
        reasons.append(out["soc2_needs_review"])
    if linkedin and "li_status" in out:
        if out.get("li_hq_country") and out["li_hq_country"] != "US":
            reasons.append("HQ not US: " + out["li_hq_country"])
        ok, members = band_ok(out.get("li_size_band")), int(out.get("li_members") or 0)
        if ok is False and members and 50 <= members <= 500:
            reasons.append(f'size edge: declared {out["li_size_band"]}, {members} on LinkedIn')
        elif ok is False:
            reasons.append("size outside 50-500: declared " + out.get("li_size_band", ""))
        if not out.get("li_size_band") or not out.get("li_hq_country"):
            reasons.append("HQ/size not confirmed from LinkedIn")
    hard = [r for r in reasons if r.startswith(("no public", "HQ not", "size outside"))]
    out["verdict"] = "FAIL" if hard else ("REVIEW" if reasons else "PASS")
    out["verdict_reason"] = "; ".join(reasons) or "SOC 2 Type II statement on own page" + ("" if not linkedin else ", US HQ, 50-500")
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 2:
        sys.exit(__doc__)
    flags = set(a for a in sys.argv[1:] if a.startswith("--"))
    rows = list(csv.DictReader(open(args[0], newline="", encoding="utf-8")))
    t0, results = time.time(), []
    for i, r in enumerate(rows, 1):
        res = verify(r, "--render" in flags, "--search" in flags, "--linkedin" in flags)
        results.append(res)
        print(f'[{i}/{len(rows)}] {res["company"]:<30} {res["verdict"]:<6} {res["trust_platform"]:<22} {res["verdict_reason"]}', flush=True)
    cols = list(dict.fromkeys(k for r in results for k in r))
    with open(args[1], "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(results)
    LOG.update(finished=dt.datetime.now().isoformat(timespec="seconds"), seconds=round(time.time() - t0, 1),
               companies=len(rows), passed=sum(r["verdict"] == "PASS" for r in results),
               review=sum(r["verdict"] == "REVIEW" for r in results), failed=sum(r["verdict"] == "FAIL" for r in results),
               flags=sorted(flags))
    json.dump(LOG, open(args[1] + ".run.json", "w"), indent=1)
    print(json.dumps(LOG, indent=1))


if __name__ == "__main__":
    main()
