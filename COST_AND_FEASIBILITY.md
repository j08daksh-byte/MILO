# MILO — Cost and Feasibility Analysis (Revision 2)

**Author:** Principal AI Systems Architect & Research Lead  
**Project:** CFO MILO  
**Date:** 2026-11-02  
**Target Initial Outlay:** ₹0 to ₹3,000 INR (~$0 to $36 USD)  
**Monthly Operating Target:** < ₹1,000 INR (~$12 USD)

---

## 1. Crucial Distinction: Consumer Subscriptions vs. Developer API Credits

A common and dangerous misconception is assuming that web/app subscriptions include API access. **They do not.** The table below strictly delineates subscription entitlements versus API billing:

| Service / Provider | Consumer Subscription ($/mo) | What the Subscription Actually Grants | Does it Grant Developer API Credits? | Developer API Billing Model |
| :--- | :--- | :--- | :--- | :--- |
| **OpenAI (ChatGPT)** | **Plus** ($20/mo) / **Pro** ($200/mo) | Web UI, ChatGPT iOS/Android app, Custom GPTs, canvas tools. | **NO**. Zero API credits included. | Pay-as-you-go via OpenAI Platform (`api.openai.com`). Must add credit balance ($5 min). |
| **Anthropic (Claude)** | **Pro** ($20/mo) / **Team** | Web UI at `claude.ai`, Artifacts, Claude desktop app. | **NO**. Zero API credits included. | Pay-as-you-go via Anthropic Console (`api.anthropic.com`). Pre-paid balance required. |
| **Google Gemini** | **Google One AI Premium** ($20/mo) | Gemini Advanced web UI, 2TB Google Drive storage, Docs integration. | **NO**. Zero Google Cloud / Vertex credits included. | Google AI Studio offers a **Free Tier** (15 RPM / 1M TPM). Beyond that, requires Google Cloud billing. |
| **Antigravity** | Included in platform tier | Direct agent interactions in Antigravity IDE and CLI (`agy.exe`). | **YES (Internal)**: Uses Antigravity session quotas for Gemini 3.8 Flash & Pro. | Built-in platform quotas; no external credit card spend for Antigravity-native actions. |
| **OpenRouter** | None (No subscription) | Aggregator dashboard, key management. | **N/A** | Unified prepaid wallet for Claude, GPT, and open-source models with hard spend caps. |

---

## 2. Infrastructure & Hosting Cost Analysis

| Infrastructure Component | Selected Technology | Initial Setup Cost | Monthly Recurring Cost | Free Tier Limits & Conditions |
| :--- | :--- | :--- | :--- | :--- |
| **Local Host Machine** | Windows 11 Laptop (i7, 16GB RAM) | **₹0** | **₹0** | Local hardware already owned. |
| **Storage & Databases** | Drive `E:\` (LanceDB + SQLite) | **₹0** | **₹0** | 154+ GB free space available locally. |
| **Secret Management** | Windows Credential Manager (`keyring`) | **₹0** | **₹0** | Native OS feature; zero cloud vault fees. |
| **Desktop Dashboard** | NiceGUI (Python web UI) | **₹0** | **₹0** | Runs locally on `localhost:8080`. |
| **Mobile Gateway** | Telegram Bot API | **₹0** | **₹0** | Unlimited 1-on-1 personal messaging bot. |
| **24/7 Cloud Sentinel** | Cloudflare Workers (Cron Triggers) | **₹0** | **₹0** | Free tier allows 100,000 requests/day (MILO needs ~50/day). |
| **Local Tunnel (Bridge)** | Cloudflare Tunnel (`cloudflared`) | **₹0** | **₹0** | Free zero-trust secure tunnel to expose local bridge. |
| **Total Infrastructure Spend** | — | **₹0.00** | **₹0.00** | **100% Zero Recurring Infrastructure Cost.** |

---

## 3. Realistic Monthly API Budget Scenarios

Because MILO's infrastructure is completely free, **100% of the ₹0–₹3,000 budget is preserved for model API tokens**.

### Scenario A: Zero-Spend Baseline (₹0.00 / Month)
- Primary assistant tasks, research, and routine coding are handled by **Gemini 3.8 Flash** via Google AI Studio's free tier (15 requests/minute, 1,000,000 tokens/minute) and Antigravity native quotas.
- The Multi-Model Council is restricted to Gemini Flash vs Gemini Pro (within free quotas).
- **Monthly Spend: ₹0.00**.

### Scenario B: Active Business & Multi-Model Council (₹800 – ₹1,500 / Month)
- Routine coding & research: Handled via Tier 1 Gemini Flash (Free).
- Code refactoring & specialist tasks: Handled via Aider using Gemini Flash or Claude Sonnet.
- Multi-Model Council: Invoked ~10–15 times/month for important architectural decisions and security reviews (Claude Sonnet as Proposer, GPT-OSS as Challenger).
- An OpenRouter prepaid wallet is topped up with **₹1,000 (~$12 USD)**. This provides ~2 months of active council debates.

---

## 4. Verification of Budget Controls: Do They Genuinely Enforce Limits?

Can LiteLLM and provider settings guarantee that spending does not exceed the budget?

### 1. LiteLLM Software Interceptor
- **Mechanism**: `litellm` calculates estimated token costs based on model pricing tables. If `current_spend + estimated_cost > max_budget`, LiteLLM raises `BudgetExceededError` **locally before dispatching the HTTP network request**.
- **Strength**: Immediate, zero-latency protection; prevents infinite loop spend.
- **Vulnerability**: If an external script bypasses LiteLLM and calls the API directly, LiteLLM cannot stop it.

### 2. Provider-Side Hard Pre-Payment (The Second Line of Defense)
- **Mechanism**: Use an **OpenRouter prepaid balance** or an Anthropic account with **prepaid credits only**.
- **Strength**: **Physically impossible to overdraft.** When the balance drops to $0.00, the API returns an HTTP 402/429 error and shuts down.
- **Directive**: **Never link a post-paid credit card with auto-recharge.** Always use prepaid balances.

---

## 5. Summary Feasibility Verdict

The CFO MILO project is **financially and technically feasible within the ₹0–₹3,000 envelope**. 
- Initial setup cost: **₹0**.
- Recommended initial wallet top-up: **₹1,000 (~$12 USD)** on OpenRouter to fund Tier 2 Claude Sonnet council deliberations.
- Remaining budget reserve: **₹2,000** preserved.
