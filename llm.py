"""Gemini wrapper that always returns parsed JSON. Swap in another LLM here if you like."""
import json
import time

from google import genai
from google.genai import types


class LLMError(Exception):
    pass


class LLM:
    def __init__(self, api_key, model):
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set")
        self.client = genai.Client(api_key=api_key)
        self.model = model

    def json(self, prompt, retries=2):
        last = None
        for attempt in range(retries + 1):
            try:
                resp = self.client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json", temperature=0),
                )
                return json.loads(resp.text)
            except Exception as e:  # rate limits / malformed JSON
                last = e
                time.sleep(2 ** attempt)
        raise LLMError(f"LLM failed: {last}")
