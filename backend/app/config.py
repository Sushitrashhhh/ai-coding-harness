import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_RPM = int(os.getenv("GEMINI_RPM", "10"))
GEMINI_THOUGHTS = os.getenv("GEMINI_THOUGHTS", "1") == "1"
MOCK_LLM = os.getenv("MOCK_LLM", "0") == "1"

# Where agents run: "docker" (local containers) or "e2b" (cloud microVMs)
SANDBOX_BACKEND = os.getenv("SANDBOX_BACKEND", "docker").strip().lower()
SANDBOX_IMAGE = os.getenv("SANDBOX_IMAGE", "harness-sandbox:latest")
E2B_API_KEY = os.getenv("E2B_API_KEY", "")
E2B_TEMPLATE = os.getenv("E2B_TEMPLATE", "harness-sandbox")
E2B_SANDBOX_TIMEOUT = int(os.getenv("E2B_SANDBOX_TIMEOUT", "3600"))  # max lifetime, seconds
MAX_CONCURRENT_RUNS = int(os.getenv("MAX_CONCURRENT_RUNS", "100"))
MAX_STEPS = int(os.getenv("MAX_STEPS", "25"))
# Containers booted ahead of time (0 = cold start every sandbox)
WARM_POOL_SIZE = int(os.getenv("WARM_POOL_SIZE", "10"))
CACHE_DIR = Path(os.getenv("CACHE_DIR", ".repo-cache")).resolve()
