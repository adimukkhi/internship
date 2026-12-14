"""Stage 6 — re-open shortlisted links live (ttl=0) and label open / closed / unverified."""
import re

from rapidfuzz import fuzz

from pipeline.normalise import deadline_passed

CLOSED_PATTERNS = re.compile(
    r"no longer accepting|no longer available|position (has been )?filled|job (is )?closed|"
    r"this job has expired|applications? (are |is )?closed|posting (has )?expired|"
    r"job not found|page not found|role is no longer|internship (is )?closed|"
    r"this position is closed|not accepting applications", re.I)


def classify_page(text, role_title):
    """Pure function (easy to test). Returns (status, confidence, reason)."""
    if not text or not text.strip():
        return "unverified", 0.3, "page returned no content"
    if CLOSED_PATTERNS.search(text):
        return "closed", 0.9, "page says the role is closed or expired"
    sim = fuzz.partial_ratio(role_title.lower(), text.lower()) if role_title else 0
    if sim >= 85:
        return "open", 0.85, "live page still shows this role"
    return "unverified", 0.4, "page loaded but the role title was not found on it"


GONE = re.compile(r"\b(404|410)\b|not[_ ]found|\bgone\b", re.I)


def verify_posting(tf, posting):
    """Re-open the link live. Returns {status, confidence, status_reason}; never mutates input."""
    if deadline_passed(posting.get("deadline")):
        return dict(status="closed", confidence=0.95, status_reason="deadline has passed")
    url = posting.get("apply_url") or posting.get("preferred_source")
    if not url:
        return dict(status="unverified", confidence=0.2, status_reason="no link to check")
    try:
        results, errors = tf.fetch([url], live=True)
        if results:
            status, conf, reason = classify_page(results[0].get("text", ""), posting.get("role_title", ""))
        elif errors and GONE.search(str(errors)):
            status, conf, reason = "closed", 0.7, "link returns 404/410: the posting appears to have been removed"
        else:
            code = (errors[0].get("code") if errors else None) or "fetch_error"
            status, conf, reason = "unverified", 0.3, f"could not re-open link ({code})"
    except Exception as e:
        status, conf, reason = "unverified", 0.2, f"verification failed: {type(e).__name__}"
    return dict(status=status, confidence=conf, status_reason=reason)
