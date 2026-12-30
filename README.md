# Path & Partner

Launch-ready web app for a values-based social and dating product, with the original private couples hub still included.

**Status:** v0.4.0 web preview. Phone apps can reuse the same API later. Not deployed.

## What it does
- Sign up, sign in, and an 18+ onboarding gate
- Opt-in discovery profiles, proxied search, likes, matches, blocking, and reporting
- Communities and posts
- Private chat
- Couples hub: check-ins, journal, health logs
- Admin review queue for user reports and automated moderation flags
- Optional integrations that stay off until env vars are set

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
alembic upgrade head
python scripts/seed.py
cd web && npm install && npm run build && cd ..
uvicorn path_partner:app --reload
```

Open http://127.0.0.1:8000. For frontend hot reload, run `npm run dev` in `web/` and open http://127.0.0.1:5173.

The web client is an installable PWA. Midnight Rose tokens live in `design/tokens.json`; run `python scripts/sync_tokens.py` after changing them. If the database is empty outside tests, the API seeds sample members, communities, posts, a match, and a chat.

Sample members are seeded for local demo use. Create your own account to sign in.

The API docs stay at http://127.0.0.1:8000/docs.

## Environment variables
| Name | Required | Purpose |
| --- | --- | --- |
| `ENVIRONMENT` | No | `development` (default) or `production` |
| `SECRET_KEY` | Yes in production | JWT signing secret. If unset outside production, the app creates and stores one |
| `DATABASE_URL` | No | Defaults to `sqlite:///./path_partner.db` |
| `CORS_ORIGINS` | No | Comma-separated origins. Defaults to local web origins |
| `ADMIN_EMAIL` | No | Unused. Registration never grants admin access |
| `ALGOLIA_APP_ID` | No | Algolia application ID. Defaults to `II1D9M225U`. Stay on the Free plan |
| `ALGOLIA_ADMIN_API_KEY` | No | Server-only write/settings key |
| `ALGOLIA_SEARCH_API_KEY` | No | Server-only search key used by the FastAPI proxy |
| `ALGOLIA_INDEX_PREFIX` | No | Optional prefix such as `dev_` |
| `OPENAI_API_KEY` | No | Enables OpenAI text moderation |
| `IMAGE_MODERATION_PROVIDER` | No | Reserved for a later image provider |
| `IMAGE_MODERATION_API_KEY` | No | Image moderation stays a no-op without a provider |
| `ANTHROPIC_API_KEY` | No | Enables icebreakers and check-in prompts |
| `ANTHROPIC_MODEL` | No | Defaults to `claude-3-5-haiku-latest` |
| `SENTRY_DSN` | No | Backend error monitoring |
| `SENTRY_DSN_FRONTEND` | No | Exposed to the web app through `/config/public` |
| `RESEND_API_KEY` | No | Transactional email via Resend |
| `POSTMARK_API_KEY` | No | Transactional email via Postmark |
| `EMAIL_FROM` | No | From address for email providers |
| `S3_BUCKET` | No | S3 or Cloudflare R2 bucket |
| `S3_ENDPOINT_URL` | No | Custom S3 endpoint, required for R2 |
| `S3_ACCESS_KEY_ID` | No | Object storage access key |
| `S3_SECRET_ACCESS_KEY` | No | Object storage secret |
| `S3_REGION` | No | Defaults to `auto` |
| `S3_PUBLIC_BASE_URL` | No | Public URL prefix for uploaded images |
| `IDENTITY_PROVIDER` | No | `manual` unless Persona sandbox keys are set |
| `PERSONA_API_KEY` | No | Persona sandbox API key only (`persona_sandbox_...`) |
| `PERSONA_TEMPLATE_ID` | No | Persona inquiry template ID |
| `PERSONA_WEBHOOK_SECRET` | No | Persona webhook signing secret |
| `PERSONA_ENVIRONMENT` | No | Must stay `sandbox`. Production keys are refused |
| `DISCOVERY_REQUIRE_VERIFICATION` | No | When `true`, discovery requires verified identity |

If Algolia keys are missing, search uses the database. If email keys are missing, messages print to the console. If storage keys are missing, photos save under `uploads/`. No secrets belong in git.

## Tests
```bash
pytest
```
Algolia and moderation tests do not call paid APIs.

## Privacy
Never indexed or sent to LLM prompts: health logs, journals, private chat, wallets, emails, passwords, date of birth, contact info, or exact location. Icebreakers use public display name, bio, values, and interests only.

## Mobile app
```bash
cd mobile
npm install
EXPO_PUBLIC_API_URL=http://127.0.0.1:8000 npx expo start
```
Open the project in Expo Go. Push tokens register with `/notifications/token` when Expo can issue one. Do not submit to app stores from this repo.

## Identity verification
Persona runs only in sandbox. Use a `persona_sandbox_` API key, a template ID, and a webhook pointed at `/verification/webhook`. To switch to live later, get Persona production approval and billing first, then replace the sandbox key. This app currently refuses production keys.

## Deferred
- App Store and Play Store accounts
- Live Persona verification and billing
- Live keys until they are added
- Algolia Insights / Recommend

## License
MIT. See LICENSE.

Built by Travis Jones.
