# 🚀 General-Purpose AI Agent

<div align="center">

[![Next.js](https://img.shields.io/badge/Next.js-20252B?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/docs)
[![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white)](https://www.typescriptlang.org/docs/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169A1?style=flat-square&logo=postgresql&logoColor=white)](https://www.postgresql.org/docs/)
[![Telegram Bot API integration](https://img.shields.io/badge/Telegram-Bot%20API-146C91?style=flat-square&logo=telegram&logoColor=white)](https://core.telegram.org/bots/api)

**An experimental reference implementation of an autonomous AI agent with long-term memory, dynamic tool execution, and multi-channel interface**

[Features](#-features) • [Architecture](#️-architecture) • [Quick Start](#-quick-start) • [Deployment](#-deployment) • [Documentation](#-admin--control-pages)

</div>

---

## 📑 Table of Contents

- [Overview](#-overview)
- [Features](#-features)
- [Tech Stack](#️-tech-stack)
- [Architecture](#️-architecture)
- [Quick Start](#-quick-start)
- [Deployment](#-deployment)
- [Admin & Control Pages](#-admin--control-pages)
- [Contributing](#-contributing)
- [License](#-license)

---

## 🎯 Overview

Antigravity is an experimental reference implementation of a general-purpose autonomous AI agent built on Next.js App Router. It combines the power of the Vercel AI SDK with Composio external tool integrations, Supermemory long-term memory, Telegram bot interface, and Vercel Cron scheduled automation to create a truly intelligent assistant that learns, remembers, and acts on your behalf.

---

## ✨ Features

### 🛠️ Core Capabilities

- **Dynamic Tool Execution** — Native Composio integration with Tool Router session API for discovering and invoking external tools (Gmail, GitHub, Notion, Slack, etc.) scoped per-user
- **Persistent Long-Term Memory** — Supermemory-powered scoped containers storing durable facts, preferences, and user profiles across conversations and channels
- **Conversational Onboarding & Agent Soul** — Automated discovery flow that tailors the agent's voice, tone, and principles into a persistent markdown "Soul"
- **Graceful Degradation** — Seamless operation even when optional services (Composio, Supermemory, Telegram) are unavailable

### 🔌 Integration & Channels

- **Unified Telegram Bot Interface** — Access the same agent, memory, and tools directly through Telegram via deep-linked account pairing
- **Automated Scheduled Tasks** — Vercel Cron-managed recurring background tasks (daily briefings, reminders, etc.)
- **Guest vs. Regular Mode** — Privacy safeguards preventing external OAuth credential exposure and long-term memory contamination

---

## 🛠️ Tech Stack

| Category | Technology |
|----------|-----------|
| **Framework** | Next.js 15 (App Router) |
| **Language** | TypeScript 5.0 |
| **AI SDK** | Vercel AI SDK |
| **Database** | Neon Postgres |
| **ORM** | Drizzle ORM |
| **Tool Integration** | Composio |
| **Memory** | Supermemory |
| **Bot Platform** | Telegram Bot API |
| **Deployment** | Vercel |
| **Package Manager** | pnpm |

---

## 🏗️ Architecture

```mermaid
flowchart TD
    UserWeb[Web Chat Interface] -->|Stream /api/chat| ChatRoute[/api/chat Route/]
    UserTG[Telegram DM] -->|Webhook /api/telegram-webhook| TGRoute[/api/telegram-webhook Route/]
    CronTrigger[Vercel Cron / Scheduled Tick] -->|Tick /api/cron/tick| CronRoute[/api/cron/tick Route/]

    ChatRoute --> AI[Vercel AI SDK Engine]
    TGRoute --> AI
    CronRoute --> AI

    AI --> LocalTools[Local Tools: setSoul, scheduleTask, etc.]
    AI --> Composio[Composio Tool Router]
    AI --> Supermemory[Supermemory Tools: addMemory, searchMemories]

    ChatRoute --> DB[(Neon Postgres DB: Users, Soul, Telegram, CronJobs)]
    TGRoute --> DB
    CronRoute --> DB

## Example Tool-Calling Flow

```text
User Request -> /api/chat (Next.js)
  -> Vercel AI SDK selects Composio tool
  -> External action executed (user-scoped session)
  -> Result grounded in Supermemory context -> Response streamed to Web / Telegram
```

---

**Author:** Taha Dhiab (`tahadeab60@gmail.com`) · [GitHub](https://github.com/tahadeab-ai) · [Hugging Face](https://huggingface.co/tahadhiab) · [LinkedIn](https://www.linkedin.com/in/taha-dhiab)
