# OnTime — rules for every session

OnTime: online booking for small and medium businesses in Belarus, with Telegram, Email and Google Calendar connected
through owner-editable workflows, and an AI administrator for clients. **No booking platform is integrated** (no
YCLIENTS, Altegio, DIKIDI, ZEN24 or similar, now or later). OnTime stores services, masters and records; Google Calendar
is the main place where records live for the owner and masters (one event per record) and holds the working hours.
The full implementation plan is in `PLAN.md`. Work through it **phase by phase, in order**. Do not start a phase
until the acceptance checks of the previous phase pass.

## MUST HAVE (non-negotiable)

1. **Russian UI only.** Every user-facing string (UI, emails, Telegram messages, API error `detail`, AI assistant
   replies) is in Russian. Code identifiers, file names, commits and comments are in English.
2. **As little code as possible.** Before writing code, ask: "can a library, a DB constraint, or an existing class
   do this?" No speculative abstractions, no unused parameters, no dead code, no boilerplate comments.
   Prefer one generic class over N copies (e.g. one `Repository[T]`, one CRUD router factory).
3. **OOP + SOLID.**
   - S: one class = one reason to change (services publish events; only workflow nodes send messages).
   - O: new behaviour = a new workflow node, subscriber or adapter, not edits to existing services or the
     `WorkflowEngine` (see the `EventBus` and node `REGISTRY` in PLAN.md).
   - L: every adapter fully honours its port's contract.
   - I: small ports (`Notifier`, `CredentialVault`, `CompanyRegistry`, `LLMClient`, `SpeechToText`, `TextToSpeech`,
     `CalendarSync`, `TelephonyGateway`). No god interfaces.
   - D: `domain/` depends on nothing outside `domain/`. Every external service (DB, SMTP, Telegram,
     Google, nalog.gov.by, LLM, speech) sits behind a port in `domain/ports.py` and is wired in `api/deps.py`.
4. **Normalised database (3NF).** No column may be derivable from another column or table.
   No `organization_id` on tables whose rows already reach the organization through a FK (e.g. `waitlist_entries` → `clients`).
   Never copy what Google holds: working hours, the masters' own events and free slots are read live through `CalendarSync`.
   Integrity belongs in the DB: FKs, `UNIQUE`, `CHECK`. Double booking is prevented by the `EXCLUDE` constraint on `records`.
   Every schema change goes through an Alembic migration.
5. **Brand design.** Use the tokens and components from `design/brandbook.html` (see PLAN.md §Design).
   `design/` is read-only reference. Never edit it; copy from it.

## Conventions

- Time zone `Europe/Minsk`. Store `timestamptz`, compare in UTC, show in Minsk time.
- Money (service prices): currency BYN, shown as `45 BYN` / `1,5 BYN` (`ru-RU`).
- Secrets of connected accounts live only in `credentials.secret` (Fernet). Never return them from the API or log them.
- No n8n code or packages: the workflow editor is our own (`@xyflow/react`).
- Python 3.12, type hints everywhere, `ruff` for lint+format. TypeScript `strict`.
- Tests: `pytest` for domain services plus one end-to-end workflow test. No tests for trivial CRUD or UI.
- Secrets only from env (`infrastructure/.env.example` lists all of them). Never commit `.env`.
- Look up current library/API docs before using an external API (Gemini/Groq, nalog.gov.by,
  Telegram, Google Calendar). Do not code from memory. If something contradicts PLAN.md, stop and ask the user.

## Folder ownership

- `backend/`: all engineers. Layers: `domain/` → `adapters/` → `api/`.
- `frontend/`: frontend developers.
- `infrastructure/`: DevOps (Docker, compose, nginx, CI).
- `design/`: reference only.

## Commands

```bash
docker compose -f infrastructure/docker-compose.yml up --build   # full stack on http://localhost:8080
cd backend && pytest                                              # backend tests
cd backend && alembic revision --autogenerate -m "<msg>" && alembic upgrade head
cd frontend && npm run dev                                        # SPA dev server (proxy /api → :8000)
```
