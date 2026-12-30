"""Re-encrypt stored fields after FIELD_ENCRYPTION_KEY changes.

Set FIELD_ENCRYPTION_KEY to the new key and FIELD_ENCRYPTION_KEY_PREVIOUS to the
old key, then run:

    python scripts/rotate_fields.py

The job decrypts with the previous key when needed and writes values with the
current key. It also rebuilds email lookup hashes for the new key.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlmodel import Session, select

from path_partner import HealthLog, SpiritualEntry, User, engine, ensure_schema, plain_dob, plain_email, plain_name, protect_user_secrets
from security import decrypt_text, encrypt_text


def rotate() -> None:
    ensure_schema()
    with Session(engine) as session:
        for user in session.exec(select(User)).all():
            user.email = plain_email(user)
            user.full_name = plain_name(user)
            dob = plain_dob(user)
            user.date_of_birth = dob
            user.dob_secret = None
            user.email_lookup = None
            protect_user_secrets(user)
            session.add(user)
        for log in session.exec(select(HealthLog)).all():
            log.value = encrypt_text(decrypt_text(log.value))
            log.notes = encrypt_text(decrypt_text(log.notes))
            session.add(log)
        for entry in session.exec(select(SpiritualEntry)).all():
            entry.title = encrypt_text(decrypt_text(entry.title))
            entry.content = encrypt_text(decrypt_text(entry.content))
            session.add(entry)
        session.commit()
    print("Re-encrypted user secrets, health logs, and journal entries.")


if __name__ == "__main__":
    rotate()
