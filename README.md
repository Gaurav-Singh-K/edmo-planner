# EDMO 360 Campaign Planner

A campaign planner for the fictional Connected University. A marketing user turns an event brief into approved, launch-ready campaigns. Launch is simulated.

## Setup

You need Python 3.12 and a running PostgreSQL server. Run these from the project folder (macOS/Linux):

```bash
pip install -r requirements.txt
createdb -U postgres edmo
export DATABASE_URL="postgresql://postgres:YOUR_PASSWORD@localhost:5432/edmo"
uvicorn main:app --reload
```

Open http://127.0.0.1:8000. On Windows PowerShell, replace the third command with `$env:DATABASE_URL="postgresql://postgres:YOUR_PASSWORD@localhost:5432/edmo"`.

**Tests:** set `TEST_DATABASE_URL` to a PostgreSQL connection string, then run `pytest -q`. Each test uses a temporary schema.

**Optional LLM copy:** set `ANTHROPIC_API_KEY` (and optionally `LLM_MODEL`). Without a key, the offline templates are used. Never commit keys.

## Architecture

```mermaid
flowchart LR
    UI["Browser UI<br>static/index.html"] -->|"JSON + X-Token"| API["FastAPI: main.py"]
    API --> RULES["Role checks, approval gates,<br>copy checks"]
    API --> GEN["Generator interface<br>generators.py"]
    GEN --> T["TemplateGenerator<br>offline"]
    GEN -.optional.-> L["LLMGenerator<br>Anthropic API"]
    API --> DB[("PostgreSQL")]
```

Flow: brief → recommendations → plan approval → drafts → asset approval → confirmed launch.

## Data model

| Table | Columns |
|---|---|
| `campaigns` | `seq`, `id` (primary key), `data` (JSONB) |
| `audit` | `seq` (primary key), `created_at` (UTC), `username`, `action` (includes the campaign ID) |

Shape of `campaigns.data`:

```text
id
status     recommended → plan_approved → drafts → launched
brief      event_type, program, title, starts_at, audience, goal, budget
options[]  channel, label, cpr, budget, audience, reason
selected[] approved channels
assets[]   id, kind (ad | landing | form), channel, content, variant, approved, errors[]
live[]     what was launched (simulated)
```

Users are two fixed demo accounts in code: Maya (Marketing) and Arun (Admissions advisor).

## Key decisions

- **The server enforces the rules.** Role checks, approval gates and copy checks do not rely on the UI.
- **Checks run at approval and again at launch.** Editing or regenerating an asset removes its approval.
- **One JSON document per campaign.** It keeps this slice simple, at the cost of harder reporting and weaker database constraints.
- **State changes and audit entries share a transaction**, so one is not saved without the other.
- **One generator interface.** Templates always work; a failed LLM call falls back to them. The registration form always uses the template.
- **Estimates are simple:** budget ÷ a fixed cost per registration per channel. These costs are assumptions, not market data.
- **Selected budgets cannot exceed the paid budget**, including email and organic.
- **Character limits** for Google come from the brief. Limits for other channels are assumptions.

## Known limitations

- The demo sign-in uses fixed tokens and is not secure.
- The promise check is a phrase list, so it can miss wording or over-block.
- The write lock is in memory, so run a single server process.

## What I would build next

1. Real login with hashed passwords and roles stored in the database.
2. Database-level locking, so several server processes can run safely.
3. A chat panel that runs the same flow, with a confirm button before every approval or launch.
4. Separate tables for assets and approvals, with database migrations and version history.
5. A stronger promise check: an LLM review in addition to the phrase list, with people making the final call.
6. Real ad platform connections, and cost estimates based on actual results.
