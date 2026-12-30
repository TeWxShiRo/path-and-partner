# Security

Path and Partner keeps account, chat, and private hub data behind the app login. The published app is also behind Grok Bot sign-in.

## Protections

- Passwords are hashed with Argon2. Older bcrypt hashes still verify and are upgraded on the next successful sign-in.
- New passwords must be at least 10 characters and include upper case, lower case, and a number.
- Sign-in and registration are rate limited. Five failed sign-ins lock that email and address for 15 minutes.
- Lockout state is stored in the database and mirrored to a local state file, then restored if a database row is missing.
- Access tokens last 15 minutes. Refresh tokens rotate, and logout revokes the refresh token.
- The web app keeps access and refresh tokens in Secure, HttpOnly, SameSite cookies. Mutating cookie requests must send the matching CSRF header.
- The mobile app stores tokens in Expo SecureStore and sends them as bearer tokens.
- CORS allows only the configured local origins. Wildcard origins are ignored.
- Responses include CSP, HSTS, `X-Content-Type-Options`, `X-Frame-Options`, and `frame-ancestors 'none'`.
- Request bodies are size limited. Profile photos must be JPEG, PNG, or WebP, are re-encoded to drop metadata, and are stored under random names.
- Profile photos are served only to a signed-in member through `/media/photos/...`. The old `/uploads/...` path returns not found.
- Database access uses SQLModel queries with bound values. Search text is not interpolated into SQL.
- Profile, chat, health, and journal routes require the signed-in member. Chat is limited to matches and linked partners. Admin routes require an admin account.
- Email, name, date of birth, health logs, and journal text are encrypted before they are stored. New values use the `enc:v1:` prefix and `FIELD_ENCRYPTION_KEY`, or `SECRET_KEY` when that field key is unset. If `SECRET_KEY` is also unset outside production, the app stores a generated secret and uses that. There is no built-in fallback key.
- Auth and admin actions are written to an audit log without passwords, tokens, or message text.
- Secrets are read from the environment. Explore demo stays available, and on the published app it requires the Grok Bot signed-in viewer.
- CI runs the test suite, Bandit, pip-audit, and npm audit for the web and mobile packages.
- Optional TOTP two-factor authentication uses an authenticator app. The TOTP secret is encrypted at rest. Recovery codes are hashed and work once.
- Sign-in asks for a second factor when it is enabled. Admin accounts must set up an authenticator before they receive a session.
- Two-factor code attempts are rate limited. A remembered device is stored in a signed HttpOnly cookie.
- Changing two-factor settings requires the password and a current code. Email codes are wired but stay off until Postmark is set up.

## Key rotation

1. Set `FIELD_ENCRYPTION_KEY_PREVIOUS` to the current key.
2. Set `FIELD_ENCRYPTION_KEY` to the new key.
3. Run `python scripts/rotate_fields.py`.
4. After the job finishes, remove `FIELD_ENCRYPTION_KEY_PREVIOUS`.

The job decrypts values written with the previous key, rewrites them with the current key, and rebuilds email lookup hashes.

## Remaining risks

- The Persona webhook still depends on the signature secret and on the published app being reachable by that provider.
- Pillow 13.0.0 is flagged for CVE-2026-137940, an ImageMath divide-by-minus-one crash. This app re-encodes profile photos and never calls ImageMath. Pillow 13.1.0 is scheduled for January 2, 2027, and is not released yet, so CI ignores only that advisory until a fixed release exists.
- Dependency audits should be re-run when packages change. This file does not replace a hosted penetration test.
- On a host with an ephemeral disk, the throttle mirror file is lost on restart. The published Postgres database remains the durable lockout store.
