"""Stage 3c — follow a job-platform result through to the employer's own listing (FR-1.3).

Job platforms are used for discovery. For the best platform-only results we run one
TinySearch for the employer's own posting and accept it only if TinyFetch shows the same
role title live on an employer career site or employer-linked ATS page. Search and Fetch
are free within the daily allowance; no TinyAgent credits are spent here.
"""
from pipeline.discovery import classify_source, domain_of, url_mentions_company
from pipeline.extraction import NOT_STATED, fetch_page
from pipeline.verify import classify_page

MAX_PAGES_TRIED = 3


def find_employer_listing(tf, cache, posting, country, search_location):
    """Returns {"url", "source_type", "domain"} or None. Never mutates `posting`."""
    company, title = posting.get("company"), posting.get("role_title")
    if posting.get("source_type") != "job_platform" or not company or company == NOT_STATED or not title:
        return None
    q = f"{company} {title} careers {country}"
    results = cache.remember(("search", q, search_location), lambda: tf.search(q, search_location))
    tried = 0
    for r in results or []:
        url = r.get("url") or ""
        stype = classify_source(url)
        if stype not in {"employer_ats", "official_career_site"} or not url_mentions_company(url, company):
            continue
        tried += 1
        page, _ = fetch_page(tf, cache, url)
        if page and classify_page(page.get("text", ""), title)[0] == "open":
            return {"url": url, "source_type": stype, "domain": domain_of(url)}
        if tried >= MAX_PAGES_TRIED:
            break
    return None


def apply_follow_through(posting, found):
    platform = posting.get("source_domain") or domain_of(posting.get("source_url") or "")
    if not found:
        posting["provenance_note"] = (f"Only found on {platform} (job platform); "
                                      "no matching listing on the employer's own site was found.")
        return posting
    urls = [found["url"]] + [u for u in posting.get("all_source_urls") or [] if u != found["url"]]
    posting.update(all_source_urls=urls, preferred_source=found["url"], apply_url=found["url"],
                   source_type=found["source_type"], source_domain=found["domain"],
                   provenance_note=f"Found on {platform}; confirmed live on the employer's own listing ({found['domain']}).")
    return posting
