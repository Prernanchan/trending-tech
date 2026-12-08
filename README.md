<div align="center">

# ◆ Trending Tech

### AI & semiconductor research, industry tech and big tech news, collected automatically.

<!-- Live site badge: add once deployed to Cloudflare Pages -->
[![Update site](https://img.shields.io/github/actions/workflow/status/Prernanchan/trending-tech/update.yml?style=for-the-badge&label=auto%20update)](https://github.com/Prernanchan/trending-tech/actions/workflows/update.yml)

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![Astro](https://img.shields.io/badge/Astro-7-BC52EE?logo=astro&logoColor=white)
![Cloudflare Pages](https://img.shields.io/badge/Cloudflare-Pages-F38020?logo=cloudflare&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub-Actions-2088FF?logo=githubactions&logoColor=white)
![Cost](https://img.shields.io/badge/running%20cost-%240-2ea44f)

</div>

---

## ✨ What it does

Every **3 hours**, Trending Tech reads **29 sources** on **artificial intelligence** and **semiconductors** and sorts what it finds into three sections. Every item links back to its original publisher.

| Section | What you'll find | Sources |
|---|---|---|
| 🔬 **Research** | The papers the industry is reading, plus new work from corporate research labs | Hugging Face Daily Papers, arXiv (AI · ML · NLP · Hardware Architecture), Google Research, Google DeepMind, Microsoft Research, Apple ML Research, IBM Research |
| 🏭 **Industry Tech** | The technology big companies are building, shipping and using, straight from their own blogs | NVIDIA, Google AI, AWS, Meta Engineering, OpenAI, Hugging Face, Samsung Semiconductor, AMD, Arm, SemiEngineering |
| 📰 **Big Tech News** | Deals, launches, policy and the business of tech | TechCrunch, The Verge, MIT Technology Review, IEEE Spectrum, Tom's Hardware, EE Times, Hacker News |

| | |
|---|---|
| ⭐ **Top 10 per section** | Every article gets an importance score from how many outlets cover the story, Hugging Face upvotes and Hacker News points, source weight and freshness. Each section opens with its Top 10, and the home page shows today's top 5 |
| 🎛️ **Topic filters** | Every section can be filtered to **AI** or **Chips** |
| 📒 **Notepad reader** | Links on the left; the selected article opens on the right as a handwritten notepad page with AI notes: summary, key points, “why it matters” |
| ✍️ **Author's note** | The welcome page opens with a personal note (edit `web/src/lib/author.ts`) |
| 🎯 **Topic filter** | 80+ AI and chip keywords drop off-topic stories and label each one *AI*, *Semiconductors* or *AI × Chips* |
| 🔁 **No duplicates** | URLs are normalized (tracking parameters removed), so a story shared by two sources appears once |
| 🤝 **Polite crawling** | Conditional requests (ETag / Last-Modified): feeds that haven't changed aren't downloaded again |
| ⚡ **Static & fast** | Plain HTML on a global CDN, in a light design with soft gradients |
| 💸 **$0 to run** | GitHub Actions and Cloudflare Pages free tiers. No server running all the time |

**New:** 🧠 a [multi-agent research tracker](agents/README.md): LangGraph supervisor with Searcher / Reader / Writer agents, its own MCP server, agentic RAG, human-approved daily digest, prompt-injection guardrails, an eval suite, Langfuse tracing and a FastAPI backend.

**Coming next:** 🔥 "Trending now" story clusters · 🔎 search

---

## 🏗️ How it works

```mermaid
flowchart LR
    A["📡 RSS feeds · HF Papers<br/>· Hacker News"] --> B["🐍 Collect"]
    B --> C["🧹 Dedup &<br/>topic filter"]
    C --> D[("🗄️ SQLite<br/>research · industry · news")]
    D --> E["📦 Export JSON"]
    E --> F["🚀 Astro build"]
    F --> G["☁️ Cloudflare Pages"]
    H(["⏰ GitHub Actions<br/>every 3 h"]) -.runs.-> B
```

There is no backend server. A scheduled GitHub Action runs the Python pipeline, rebuilds the static site, and uploads it to Cloudflare's CDN.

---

## 🧰 Tech stack

| Layer | Tool |
|---|---|
| Pipeline | Python · `feedparser` · `httpx` · `PyYAML` · `pytest` |
| Storage | SQLite (moving to Turso in Phase 4) |
| Website | Astro 7 (static output) · hand-written CSS |
| Automation | GitHub Actions (cron) |
| Hosting | Cloudflare Pages |
| AI (next) | Google Gemini, with Cloudflare Workers AI as a fallback |

---

## 🚀 Run it locally

**Requirements:** Python 3.11+ and Node 22+.

```powershell
# 1. Collect news
cd pipeline
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m app.run collect     # fetch feeds into pipeline/data/dev.db
.venv\Scripts\python -m app.run summarize   # AI notes (put GEMINI_API_KEY in .env)
.venv\Scripts\python -m app.run export      # write web/src/data/articles.json
.venv\Scripts\python -m app.run stats       # what's in the database?

# 2. Start the website
cd ..\web
npm install
npm run dev                                 # http://localhost:4321
```

On macOS or Linux, use `.venv/bin/python` instead of `.venv\Scripts\python`.

**Run the tests:** `cd pipeline && .venv\Scripts\python -m pytest -q`

---

## 📰 Add a news source

Edit [`pipeline/sources.yaml`](pipeline/sources.yaml). No code changes are needed:

```yaml
- name: My Favourite Blog
  type: rss
  url: https://example.com/feed/
  section: industry     # research | industry | news
  category: ai          # ai | semiconductor | both
  filter: true          # true = keep only items matching AI/chip keywords
```

---

## 📁 Project structure

```
.
├── pipeline/                 🐍 Python data pipeline
│   ├── app/
│   │   ├── collectors/       RSS, Hugging Face Papers and Hacker News readers
│   │   ├── pipeline/         collect · dedup · topic filter · export
│   │   └── run.py            CLI: collect | export | stats
│   ├── tests/
│   └── sources.yaml          the list of news sources
├── web/                      🌐 Astro website
│   └── src/  home + [section] pages · components · styles
├── .github/workflows/        ⏰ scheduled update and deploy
└── PLAN.md                   🗺️ full architecture and roadmap
```

---

## ☁️ Deployment

The [Update site](.github/workflows/update.yml) workflow runs on every push to `main`, every 3 hours, and on demand. To enable deploys, add two **repository secrets** (*Settings → Secrets and variables → Actions*):

| Secret | Where to get it |
|---|---|
| `CLOUDFLARE_ACCOUNT_ID` | Cloudflare dashboard → *Workers & Pages* → Account ID |
| `CLOUDFLARE_API_TOKEN` | Cloudflare → *My Profile → API Tokens* → create a token with **Cloudflare Pages: Edit** permission |

For **AI summaries**, add one more secret:

| Secret | Where to get it |
|---|---|
| `GEMINI_API_KEY` | Free at [aistudio.google.com/apikey](https://aistudio.google.com/apikey). Each run summarizes up to 20 articles, Top 10s first |
| `CLOUDFLARE_AI_TOKEN` *(optional backup)* | Cloudflare API token with **Workers AI** permission, used if Gemini fails |

---

## 🗺️ Roadmap

- [x] **Phase 0:** project setup
- [x] **Phase 1:** news collector with dedup and topic filter
- [x] **Phase 2:** JSON export and website with Research, Industry Tech and News sections
- [x] **Phase 3:** 🤖 AI summaries, key points and "why it matters" (Gemini)
- [ ] **Phase 4:** Turso cloud database
- [ ] **Phase 5:** 🔥 trending-topic clustering
- [ ] **Phase 6:** 🔎 search, tag pages, RSS output
- [ ] **Phase 7:** weekly digest and more sources

See [PLAN.md](PLAN.md) for details.

---

<div align="center">
<sub>Headlines and excerpts belong to their publishers. Trending Tech only links to the original articles.</sub>
</div>
