"""Upload the agents backend to a Hugging Face Space (Docker) and set its secrets. Run by CI.

Env: HF_TOKEN, HF_SPACE ("user/space-name"), and S_<NAME> for each Space secret to set.
"""

import os
import shutil
import tempfile
from pathlib import Path

from huggingface_hub import HfApi

AGENTS = Path(__file__).resolve().parent
SPACE_HEADER = """---
title: Trending Tech Agents
emoji: 🧠
colorFrom: indigo
colorTo: pink
sdk: docker
app_port: 7860
pinned: false
---

"""


def main() -> None:
    space = os.environ["HF_SPACE"]
    api = HfApi(token=os.environ["HF_TOKEN"])
    api.create_repo(space, repo_type="space", space_sdk="docker", exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp) / "space"
        shutil.copytree(AGENTS, dst, ignore=shutil.ignore_patterns(
            ".venv", "__pycache__", ".pytest_cache", "qdrant", "runs.jsonl", "reports", "deploy_space.py"))
        readme = dst / "README.md"
        readme.write_text(SPACE_HEADER + readme.read_text(encoding="utf-8"), encoding="utf-8")
        api.upload_folder(folder_path=str(dst), repo_id=space, repo_type="space",
                          commit_message="Deploy from GitHub Actions")

    for key, value in os.environ.items():
        if key.startswith("S_") and value:
            api.add_space_secret(space, key[2:], value)
    print(f"Deployed to https://huggingface.co/spaces/{space}")


if __name__ == "__main__":
    main()
