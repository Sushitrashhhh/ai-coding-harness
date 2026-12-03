"""Build the E2B cloud template from the same Dockerfile as the local image.

    cd backend && .venv\\Scripts\\activate
    python ../sandbox-image/build_e2b_template.py          # needs E2B_API_KEY in backend/.env

E2B snapshots the built VM, so every sandbox later boots with Python, pytest,
Node and git already installed. Only needs re-running when the Dockerfile changes.
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from e2b import Template, default_build_logger

HERE = Path(__file__).resolve().parent
load_dotenv(HERE.parent / "backend" / ".env")

if not os.getenv("E2B_API_KEY"):
    sys.exit("Set E2B_API_KEY in backend/.env first (https://e2b.dev/dashboard?tab=keys)")

# `CMD sleep infinity` only keeps a Docker container alive; an E2B VM stays up on its own.
dockerfile = "\n".join(
    line for line in (HERE / "Dockerfile").read_text().splitlines()
    if not line.strip().upper().startswith("CMD")
)
alias = os.getenv("E2B_TEMPLATE", "harness-sandbox")

info = Template.build(
    Template().from_dockerfile(dockerfile),
    alias=alias,
    cpu_count=1,
    memory_mb=1024,
    on_build_logs=default_build_logger(),
)
print(f"\nbuilt E2B template '{alias}': {info}")
