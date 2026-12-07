<div align="center">

# ◆ Trending Tech

### Fresh AI & semiconductor news, collected, filtered and summarized automatically.

[![Live site](https://img.shields.io/badge/live%20site-visit-5b4bff?style=for-the-badge&logo=cloudflare&logoColor=white)](__LIVE_URL__)
[![Update site](https://img.shields.io/github/actions/workflow/status/__REPO__/update.yml?style=for-the-badge&label=auto%20update)](https://github.com/__REPO__/actions/workflows/update.yml)

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![Astro](https://img.shields.io/badge/Astro-7-BC52EE?logo=astro&logoColor=white)
![Cloudflare Pages](https://img.shields.io/badge/Cloudflare-Pages-F38020?logo=cloudflare&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub-Actions-2088FF?logo=githubactions&logoColor=white)
![Cost](https://img.shields.io/badge/running%20cost-%240-2ea44f)

</div>

---

## ✨ What it does

Trending Tech reads the best technology publications every **3 hours**, keeps only the stories about **artificial intelligence** and **semiconductors**, and publishes them on a fast, clean website. Every story links back to its original publisher.

| | |
|---|---|
| 📰 **10 trusted sources** | TechCrunch, The Verge, MIT Technology Review, IEEE Spectrum, arXiv, Tom's Hardware, EE Times, SemiEngineering, Hacker News |
| 🎯 **Topic filter** | 80+ AI and chip keywords drop off-topic stories and label each one *AI*, *Semiconductors* or *AI × Chips* |
| 🔁 **No duplicates** | URLs are normalized (tracking parameters removed), so a story shared by two sources appears once |
| 🤝 **Polite crawling** | Conditional requests (ETag / Last-Modified): feeds that haven't changed aren't downloaded again |
| ⚡ **Static & fast** | Plain HTML on a global CDN, with automatic light and dark modes |
| 💸 **$0 to run** | GitHub Actions and Cloudflare Pages free tiers. No server running all the time |

**Coming next:** 🤖 AI-written summaries (Gemini) · 🔥 "Trending now" story clusters · 🔎 search

---

## 🏗️ How it works

```mermaid
flowchart LR
    A["📡 RSS feeds<br/>+ Hacker News"] --> B["🐍 Collect"]
    B --> C["🧹 Dedup &<br/>topic filter"]
    C --> D[("🗄️ SQLite")]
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
  category: ai          # ai | semiconductor | both
  filter: true          # true = keep only items matching AI/chip keywords
```

---

## 📁 Project structure

```
.
├── pipeline/                 🐍 Python data pipeline
│   ├── app/
│   │   ├── collectors/       RSS + Hacker News readers
│   │   ├── pipeline/         collect · dedup · topic filter · export
│   │   └── run.py            CLI: collect | export | stats
│   ├── tests/
│   └── sources.yaml          the list of news sources
├── web/                      🌐 Astro website
│   └── src/  pages · components · layouts · styles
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

---

## 🗺️ Roadmap

- [x] **Phase 0:** project setup
- [x] **Phase 1:** news collector with dedup and topic filter
- [x] **Phase 2:** JSON export and website
- [ ] **Phase 3:** 🤖 AI summaries, key points and "why it matters" (Gemini)
- [ ] **Phase 4:** Turso cloud database
- [ ] **Phase 5:** 🔥 trending-topic clustering
- [ ] **Phase 6:** 🔎 search, tag pages, RSS output
- [ ] **Phase 7:** weekly digest and more sources

See [PLAN.md](PLAN.md) for details.

---

<div align="center">
<sub>Headlines and excerpts belong to their publishers. Trending Tech only links to the original articles.</sub>
</div>
