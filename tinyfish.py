"""Thin client for the TinyFish REST APIs (Search, Fetch, Agent).

Docs: https://docs.tinyfish.ai  — auth is the X-API-Key header.
If TinyFish changes a field name, this is the only file to touch.
"""
import json
import threading
import time

import requests

SEARCH_URL = "https://api.search.tinyfish.ai"
FETCH_URL = "https://api.fetch.tinyfish.ai"
AGENT_URL = "https://agent.tinyfish.ai/v1/automation/run"

TRANSIENT_STATUS = {429, 500, 502, 503, 504}


class TinyFishError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class AgentBudget:
    """Caps paid TinyAgent runs per search (credits are limited)."""

    def __init__(self, limit):
        self.limit, self.used = limit, 0
        self._lock = threading.Lock()

    def take(self):
        with self._lock:
            if self.used >= self.limit:
                return False
            self.used += 1
            return True


class TinyFish:
    def __init__(self, api_key, timeout=150):
        if not api_key:
            raise TinyFishError("TINYFISH_API_KEY is not set", code="no_key")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"X-API-Key": api_key, "Content-Type": "application/json"})

    # Retry only on transient failures (network errors, 429, 5xx).
    def _request(self, method, url, retries=2, timeout=None, **kw):
        last = None
        for attempt in range(retries + 1):
            try:
                r = self.session.request(method, url, timeout=timeout or self.timeout, **kw)
                if r.status_code in TRANSIENT_STATUS and attempt < retries:
                    time.sleep(2 ** attempt)
                    continue
                if r.status_code >= 400:
                    raise TinyFishError(f"HTTP {r.status_code}: {r.text[:200]}", code=f"http_{r.status_code}")
                return r.json()
            except (requests.ConnectionError, requests.Timeout) as e:
                last = e
                if attempt < retries:
                    time.sleep(2 ** attempt)
        raise TinyFishError(f"network error: {last}", code="network")

    def search(self, query, location="IN", language="en"):
        """Returns [{position, site_name, title, url, snippet}, ...]."""
        data = self._request("GET", SEARCH_URL,
                             params={"query": query, "location": location, "language": language})
        return data.get("results", []) or []

    def fetch(self, urls, live=False):
        """Returns (results, errors). results: [{url, final_url, title, text, ...}]."""
        body = {"urls": list(urls), "format": "markdown"}
        if live:
            body["ttl"] = 0  # force a live fetch (used for verification)
        data = self._request("POST", FETCH_URL, json=body)
        return data.get("results", []) or [], data.get("errors", []) or []

    def agent(self, url, goal, browser_profile="lite"):
        """Runs a multi-step goal on a real site. Returns the parsed `result`."""
        data = self._request("POST", AGENT_URL, retries=1, timeout=300,
                             json={"url": url, "goal": goal, "browser_profile": browser_profile})
        if data.get("status") != "COMPLETED":
            err = (data.get("error") or {}).get("message") or data.get("status")
            raise TinyFishError(f"agent run not completed: {err}", code="agent_failed")
        result = data.get("result")
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                pass
        return result
