# Security

Path and Partner keeps account, chat, and private hub data behind the app login. The published app is also behind Grok Bot sign-in.

## Protections

- Passwords are hashed with Argon2. Older bcrypt hashes still verify and are upgraded on the next successful sign-in.
- New passwords must be at least 10 characters and include upper case, lower case, and a number.
- Sign-in and registration are rate limited. Five failed sign-ins lock that email and address for 15 minutes.
- Access tokens last 15 minutes. Refresh tokens rotate, and logout revokes the refresh token.
- The browser sends the access token as a bearer token. The app does not set its own session cookie.
- CORS allows only the configured local origins. Wildcard origins are ignored.
- Responses include CSP, HSTS, `X-Content-Type-Options`, `X-Frame-Options`, and `frame-ancestors 'none'`.
- Request bodies are size limited. Profile photos must be JPEG, PNG, or WebP, are re-encoded to drop metadata, and are stored under random names.
- Database access uses SQLModel queries with bound values. Search text is not interpolated into SQL.
- Profile, chat, health, and journal routes require the signed-in member. Chat is limited to matches and linked partners. Admin routes require an admin account.
- Email, name, date of birth, health logs, and journal text are encrypted before they are stored. The key comes from `FIELD_ENCRYPTION_KEY`, or from `SECRET_KEY` when that field key is unset.
- Auth and admin actions are written to an audit log without passwords, tokens, or message text.
- Secrets are read from the environment. Explore demo stays available, and on the published app it requires the Grok Bot signed-in viewer.
- CI runs the test suite and Bandit.

## Remaining risks

- Access and refresh tokens are stored in browser local storage, so a script injection bug could read them.
- Uploaded profile photos are served from unguessable URLs without a second login check, because image tags cannot send the bearer token.
- Rate limits are stored in the app database. A multi-instance host shares that store, but a wiped database resets the counters.
- If `FIELD_ENCRYPTION_KEY` changes, previously encrypted fields cannot be read until they are rewritten.
- The Persona webhook still depends on the signature secret and on the published app being reachable by that provider.
- python-jose was replaced with PyJWT because python-jose has no fixed release for its algorithm-confusion advisory. App tokens are verified with HS256 only, and gate identity tokens with RS256 only.
- Pillow 13.0.0 is flagged for an ImageMath crash. This app does not call ImageMath, and Pillow 13.1.0 is not released yet.
- Dependency audits should be re-run when packages change. This file does not replace a hosted penetration test.
