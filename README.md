# Path & Partner

An open-source backend for a couples and partner hub: one place for two people to keep their relationship organized, whether they live together or long distance.

**Status:** early prototype (v0.2.0). Not production-ready. The AI coaching features are on the roadmap; the current demo uses a rule-based preview, not a live model.

## What it does
- **Accounts:** register and sign in with JWT auth
- **Check-ins:** gratitude, support requests, repair conversations, letters, milestone updates (private or shared)
- **Milestones:** shared goals with target dates
- **Reflection journal:** personal and shared entries with an energy level
- **Health logs:** heart rate, sleep, steps, energy (manual or synced)
- **Chat:** text, voice notes, video links over a WebSocket
- **Session metadata** for future AR/VR check-in spaces

## Run it
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn path_partner:app --reload
```
Then open http://127.0.0.1:8000/docs.

Set `SECRET_KEY` in a `.env` file before deploying anywhere.

## Roadmap
- AI-assisted relationship coaching (check-in prompts, repair-conversation guidance)
- Speech-to-text for voice check-ins
- Mobile and web clients

## License
MIT. See LICENSE.

Built by Travis Jones.
