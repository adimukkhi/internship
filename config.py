"""All settings come from environment variables (.env). Never commit real keys."""
import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "dev-only-change-me")
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///internships.db")
    # Background threads write to SQLite, so allow cross-thread connections.
    SQLALCHEMY_ENGINE_OPTIONS = {"connect_args": {"check_same_thread": False}}

    TINYFISH_API_KEY = os.getenv("TINYFISH_API_KEY", "")
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    SEARCH_LOCATION = os.getenv("SEARCH_LOCATION", "IN")  # country code for TinySearch

    # Economy + reliability knobs (FR-1.4)
    MAX_WORKERS = int(os.getenv("MAX_WORKERS", "4"))            # bounded concurrency
    SOURCE_TIMEOUT = int(os.getenv("SOURCE_TIMEOUT", "180"))    # seconds per source
    MAX_QUERIES = int(os.getenv("MAX_QUERIES", "12"))           # TinySearch is free within the daily allowance
    MAX_CANDIDATE_PAGES = int(os.getenv("MAX_CANDIDATE_PAGES", "20"))
    MAX_AGENT_RUNS = int(os.getenv("MAX_AGENT_RUNS", "3"))      # TinyAgent costs credits
    MAX_DETAIL_PAGES = int(os.getenv("MAX_DETAIL_PAGES", "25"))
    VERIFY_TOP_N = int(os.getenv("VERIFY_TOP_N", "15"))
    PAGE_TIMEOUT = int(os.getenv("PAGE_TIMEOUT", "90"))         # seconds per search / detail / verify task
    FOLLOW_THROUGH_N = int(os.getenv("FOLLOW_THROUGH_N", "8"))  # platform results traced to the employer
    AI_FIT_TOP_N = int(os.getenv("AI_FIT_TOP_N", "20"))         # results the LLM judges (one batched call)
    PAGE_CACHE_TTL = int(os.getenv("PAGE_CACHE_TTL", "1800"))   # reuse fetched pages across reruns
