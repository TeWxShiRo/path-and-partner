# Path & Partner

Backend for a values-based social and dating app that still includes the original couples hub: check-ins, journals, health logs, and private chat.

**Status:** early prototype (v0.3.0). Not production-ready.

## What it does
- **Accounts:** register and sign in with JWT auth
- **Couples hub:** check-ins, milestones, reflection journal, health logs, wallets, XR session metadata
- **Private chat:** authenticated WebSocket and REST messages delivered only to the two participants
- **Discovery (opt-in, 18+):** public profile with values, interests, relationship intent, city-level location, visibility controls, and blocking
- **Communities:** create, join, and list
- **Search:** FastAPI-proxied member and community search. Uses Algolia when keys are set, otherwise a local database fallback

Existing couples data stays private. Discovery is off until a member opts in.

## Run it
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn path_partner:app --reload
```
Then open http://127.0.0.1:8000/docs.

## Environment variables
| Name | Required | Purpose |
| --- | --- | --- |
| `ENVIRONMENT` | No | `development` (default) or `production` |
| `SECRET_KEY` | Yes in production | JWT signing secret. Production refuses to start if this is missing or still the development default |
| `DATABASE_URL` | No | Defaults to `sqlite:///./path_partner.db` |
| `CORS_ORIGINS` | No | Comma-separated origins. Defaults to `*` |
| `ALGOLIA_APP_ID` | No | Algolia application ID |
| `ALGOLIA_ADMIN_API_KEY` | No | Server-only write/settings key. Never send this to clients |
| `ALGOLIA_SEARCH_API_KEY` | No | Server-only search key used by the FastAPI proxy |
| `ALGOLIA_INDEX_PREFIX` | No | Optional prefix such as `dev_` |

If any Algolia variable is missing, the API still runs and `/discovery/search/*` queries the database. No Algolia keys belong in git.

## Tests
```bash
pytest
```
Algolia tests mock the client. They do not call Algolia or need keys.

## Discovery and search notes
- Members choose a `city_id` from `GET /discovery/cities`. Exact coordinates and street addresses are not stored.
- Search always goes through FastAPI so age, visibility, and blocks are enforced even if an index is briefly stale.
- Profile and community writes enqueue a search outbox row. Eligible records are saved to Algolia; hidden, inactive, underage, private, or deleted records are removed.
- Never indexed: health logs, journals, private chat, wallets, emails, passwords, contact info, date of birth, or exact location.

### Adding click and conversion events later
Recommendations can use Algolia Insights after members opt in to analytics:

1. Turn on `clickAnalytics` in proxied search requests so hits include `queryID`.
2. Give each consenting member a pseudonymous `userToken`. Do not use email or internal numeric IDs.
3. From the backend, send events with the Insights API, for example:
   - click: `Profile Clicked` / `Community Clicked` with `objectID`, position, and `queryID`
   - conversion: `Member Liked`, `Mutual Match`, `Community Joined`
4. Keep event names stable. Do not send passes, blocks, reports, message text, health data, journal data, or location.
5. Proxy recommendation reads through FastAPI and reapply age, visibility, and bidirectional block filters.
6. Until enough events exist, rank “people you may like” from shared values, interests, intent, and city in the database.

## Roadmap
- Likes, matches, reports, and community posts
- Consent-based Algolia Insights events and recommendations
- Mobile and web clients

## License
MIT. See LICENSE.

Built by Travis Jones.
