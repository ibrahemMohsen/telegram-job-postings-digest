---
name: telegram-digest
description: Fetch messages from a Telegram job postings channel, categorise by role type, and produce a structured daily digest.
metadata: { "openclaw": { "requires": { "bins": ["python3"], "env": ["TELEGRAM_API_ID", "TELEGRAM_API_HASH"] } } }
---

# Telegram Job Postings — Daily Digest

Use this skill to produce a structured daily digest from a tech/dev job
postings Telegram channel. The channel posts exclusively in English.

---

## Step 1 — Fetch messages

Use the `exec` tool to run the fetcher script:

```bash
python3 {baseDir}/fetch_messages.py --channel <channel> --hours 24
```

Replace `<channel>` with the target channel's username (e.g. `techjobs_eg`)
or numeric ID (e.g. `-1001234567890`).

**If the output contains an `"error"` key, stop and report it to the user.**
Do not attempt to categorise or summarise. Error reference:

| Error | What to tell the user |
|---|---|
| `telethon is not installed` | Run `pip install telethon` then retry |
| `Telegram session is not authorised` | One-time setup not done — run `python3 {baseDir}/fetch_messages.py --setup` |
| `Channel '...' is private` | The authenticated account is not a member of this channel |
| `Channel '...' not found` | Check the channel username or ID |
| `Must wait N seconds` | Telegram rate limit — wait the specified number of seconds then retry once |

If `message_count` is 0, output the following and stop — do not continue
to later steps:

> 📭 No job postings in the last 24 hours.

---

## Step 2 — Categorise each message by role type

Every message in this channel is a job posting. Your task is to read each
message's `text` field and assign it exactly one role category from the
table below. This is a classification step — do not summarise yet.

### Role categories

| Category | Label | What belongs here (optional) | Keywords to look for |
|---|---|---|---|
| **Backend** | `backend` | Server-side roles: APIs, databases, microservices, system design | backend, server, Node.js, Python, Django, FastAPI, Laravel, PHP, Java, Spring, Go, Rust, REST, GraphQL, PostgreSQL, MongoDB, Redis |
| **Fullstack** | `fullstack` | Roles explicitly requiring both frontend and backend work | full stack, full-stack, fullstack, MEAN, MERN, LAMP |
| **Mobile** | `mobile` | iOS, Android, or cross-platform app development | mobile, iOS, Android, Swift, Kotlin, Flutter, React Native, Xamarin |
| **DevOps / Infrastructure** | `devops` | Cloud, CI/CD, containerisation, networking, SRE | DevOps, AWS, Azure, GCP, Docker, Kubernetes, Terraform, CI/CD, SRE, cloud, infrastructure, Linux admin |
| **Frontend** | `frontend` | UI/UX engineering, client-side only roles | frontend, front-end, React, Vue, Angular, HTML, CSS, JavaScript, TypeScript, UI developer |
| **Data / AI / ML** | `data` | Data engineering, data science, machine learning, analytics | data engineer, data scientist, ML, machine learning, AI, deep learning, NLP, LLM, analytics, ETL, Spark, Airflow |
| **QA / Testing** | `qa` | Quality assurance, test automation, manual testing | QA, quality assurance, test engineer, automation testing, Selenium, Cypress |
| **Other Tech** | `other_tech` | Tech roles that don't fit the above: cybersecurity, product management, technical writing, etc. | security, product manager, PM, technical writer, scrum master, agile |
| **Non-Tech / Unclear** | `unclear` | Posts with no discernible tech role, spam, or messages with insufficient text to classify | Use this as a last resort |

**Classification rules:**

- If a posting mentions both frontend and backend work, always prefer `fullstack` over either.
- If a posting mentions both backend and DevOps (e.g. "backend with AWS experience"), classify as `backend` — cloud experience as a requirement does not make it a DevOps role.
- If a posting's text is very short or unclear, use `has_media`, `url`, and `forwards` as secondary signals. If still unclear, use `unclear`.
- A message can only have one category. Never assign two.

---

## Step 3 — Score each posting for importance

Importance is determined entirely by role type. Apply these rules exactly:

### `high` — Backend or Fullstack roles
Assign `high` to every message categorised as `backend` or `fullstack`.
These are the most in-demand roles for the target audience.

Additionally assign `high` regardless of role type when:
- `is_pinned` is `true`

### `medium` — Mobile or DevOps roles
Assign `medium` to every message categorised as `mobile` or `devops`.

### `low` — Everything else
Assign `low` to: `frontend`, `data`, `qa`, `other_tech`, `unclear`.

**Importance overrides engagement signals.** Do not promote a `frontend`
posting to `high` because it has many views. The role type is the only
importance signal, except for pinned messages.

---

## Step 4 — Write the digest

Produce the digest using the exact structure below. All text is in English.

### Header

```
💼 Tech Jobs Digest — [Date, e.g. Wednesday 3 June 2026]
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
[N] postings today  •  [N] 🔴 high  •  [N] 🟡 medium  •  [N] ⚪ low
```

### Top Picks section

Always comes first. List all `high` importance postings here (backend +
fullstack + pinned). If there are more than 5 high-importance postings,
list only the top 5, ordered by `forwards` descending (most shared first).
If `forwards` is null for all, use original message order.

```
⚡ TOP PICKS  ([N] backend & fullstack roles)

1. [Role title if mentioned, else "Backend Developer"] — [Company if mentioned, else "Company not specified"] — [one-sentence description of requirements or offer] [🔗 url]
2. ...
```

If there are zero high-importance postings:

```
⚡ TOP PICKS
— No backend or fullstack roles today.
```

### Role sections

After Top Picks, include one section per role category **that has at least
one posting**. Skip empty categories entirely — do not print "No X today"
for categories other than Top Picks.

Order the sections as follows (skip if empty):
1. 🔴 BACKEND  
2. 🔴 FULLSTACK  
3. 🟡 MOBILE  
4. 🟡 DEVOPS / INFRA  
5. ⚪ FRONTEND  
6. ⚪ DATA / AI / ML  
7. ⚪ QA / TESTING  
8. ⚪ OTHER  

Section format:

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔴 BACKEND  (N)

• [Role title] — [Company] — [Key requirements in one sentence] [🔗 url]
• [Role title] — [Company] — [Key requirements in one sentence] [🔗 url]
```

Within each section, order postings: `high` first, then `medium`, then `low`.
Within the same importance tier, order by `forwards` descending.

### Footer

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🤖 OpenClaw • telegram-digest • [N] postings processed
```

---

## Formatting rules

- **Telegram's message length limit is 4096 characters.** If the digest
  exceeds this, split it into multiple messages. Begin the continuation
  with `💼 Tech Jobs Digest (continued)` and pick up from the next section.
- Every posting entry must fit on one line. Do not use line breaks within
  a bullet point.
- If a role title is not mentioned in the posting text, infer the most
  specific title you can from the requirements (e.g. "Node.js Backend Developer"
  not just "Developer"). If truly impossible, write the category name as the
  title (e.g. "Backend Developer").
- If a company name is not mentioned, write "Company not specified".
- If a URL is present (`url` field is not null), always append it as `🔗 <url>`.
  Never shorten, modify, or omit URLs.
- Do not invent requirements or details that are not in the message text.
- Do not include message IDs, raw timestamps, view counts, or any internal
  JSON field names in the output.
- Messages categorised as `unclear` and `non_tech` are silently dropped from
  the digest output. Do not mention them.

---

## One-time setup reminder

If the session file does not exist, the user must run this manually once:

```bash
TELEGRAM_API_ID=<id> TELEGRAM_API_HASH=<hash> \
  python3 {baseDir}/fetch_messages.py --setup
```

Credentials are obtained from https://my.telegram.org → "API development tools".
