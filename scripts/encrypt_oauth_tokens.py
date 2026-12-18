#!/usr/bin/env python3
"""Controlled, idempotent encryption migration for OAuth tokens and credentials.

Reuses ``app.security`` (Fernet derived from ``QUICKLY_ENCRYPTION_KEY``) and
inspects/migrates sensitive credential columns across:
  - ``gmail_account.access_token``, ``gmail_account.refresh_token``
  - ``office365_account.access_token``, ``office365_account.refresh_token``
  - ``smtp_account.smtp_password``, ``smtp_account.imap_password``
  - ``http_email_account.api_key``
  - ``app_user.notif_access_token``, ``app_user.notif_refresh_token``

Never prints secret values or tokens. Safe to run repeatedly (idempotent).

Examples::

    # Audit plaintext vs encrypted counts without writing anything
    python scripts/encrypt_oauth_tokens.py --dry-run

    # Encrypt remaining plaintext credentials using QUICKLY_ENCRYPTION_KEY
    python scripts/encrypt_oauth_tokens.py --apply

    # Verify all existing ciphertext rows decrypt cleanly with current key
    python scripts/encrypt_oauth_tokens.py --verify

    # Emergency rollback to plaintext (only if rolling back code before EncryptedText)
    python scripts/encrypt_oauth_tokens.py --decrypt-rollback --confirm-plaintext-rollback

    # After QUICKLY_ENCRYPTION_KEY is moved to Render env vars, remove legacy DB copy
    python scripts/encrypt_oauth_tokens.py --purge-db-key
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from cryptography.fernet import InvalidToken
import sqlalchemy as sa
from sqlalchemy import delete, select, update

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


TARGET_MODELS = None


def _get_targets():
    from app.models import (
        GmailAccount,
        HttpEmailAccount,
        Office365Account,
        SmtpAccount,
        User,
    )

    return [
        ("gmail_account", GmailAccount, ("access_token", "refresh_token")),
        ("office365_account", Office365Account, ("access_token", "refresh_token")),
        ("smtp_account", SmtpAccount, ("smtp_password", "imap_password")),
        ("http_email_account", HttpEmailAccount, ("api_key",)),
        ("app_user", User, ("notif_access_token", "notif_refresh_token")),
    ]


async def run_migration(
    *,
    mode: str,
    batch_size: int = 200,
    confirm_rollback: bool = False,
) -> int:
    from app.database import AsyncSessionLocal
    from app.models import AppSetting
    from app.security import _derive_key, is_encrypted
    from cryptography.fernet import Fernet

    env_key = (os.getenv("QUICKLY_ENCRYPTION_KEY") or "").strip()
    if mode in ("apply", "verify", "decrypt-rollback") and not env_key:
        print("ERROR: QUICKLY_ENCRYPTION_KEY environment variable must be set.", file=sys.stderr)
        return 2

    if mode == "decrypt-rollback" and not confirm_rollback:
        print(
            "ERROR: Refusing plaintext rollback without --confirm-plaintext-rollback.",
            file=sys.stderr,
        )
        return 2

    fernet = Fernet(_derive_key(env_key)) if env_key else None

    if mode == "purge-db-key":
        if not env_key:
            print(
                "ERROR: Set QUICKLY_ENCRYPTION_KEY in the environment before purging the DB copy.",
                file=sys.stderr,
            )
            return 2
        async with AsyncSessionLocal() as db:
            res = await db.execute(
                select(AppSetting).where(AppSetting.key == "quickly_encryption_key")
            )
            row = res.scalar_one_or_none()
            if row is None:
                print("No legacy quickly_encryption_key row found in app_setting.")
                return 0
            if (row.value or "").strip() != env_key:
                print(
                    "ERROR: QUICKLY_ENCRYPTION_KEY env var does NOT match app_setting.quickly_encryption_key! "
                    "Aborting to prevent data loss.",
                    file=sys.stderr,
                )
                return 2
            await db.execute(delete(AppSetting).where(AppSetting.key == "quickly_encryption_key"))
            await db.commit()
            print("Purged legacy app_setting.quickly_encryption_key (matches env key).")
            return 0

    targets = _get_targets()
    decrypt_failures = 0

    # Use raw Table(..., Column(..., sa.Text)) metadata so EncryptedText's
    # TypeDecorator never silently decrypts on SELECT or double-encrypts on UPDATE.
    raw_meta = sa.MetaData()
    async with AsyncSessionLocal() as db:
        for table_label, model, cols in targets:
            tbl = sa.Table(
                model.__tablename__,
                raw_meta,
                sa.Column("id", sa.Integer, primary_key=True),
                *[sa.Column(c, sa.Text) for c in cols],
                extend_existing=True,
            )
            pk_col = tbl.c.id
            select_cols = [pk_col] + [tbl.c[c] for c in cols]
            offset_id = 0

            counts = {
                "total": 0,
                "empty": 0,
                "encrypted": 0,
                "plaintext": 0,
                "updated": 0,
                "failed": 0,
            }

            while True:
                stmt = (
                    select(*select_cols)
                    .where(pk_col > offset_id)
                    .order_by(pk_col.asc())
                    .limit(batch_size)
                )
                rows = (await db.execute(stmt)).all()
                if not rows:
                    break

                for row in rows:
                    row_id = row[0]
                    offset_id = max(offset_id, int(row_id))
                    counts["total"] += 1
                    updates: dict[str, str] = {}

                    for idx, col_name in enumerate(cols, start=1):
                        raw_val = row[idx]
                        if not raw_val:
                            counts["empty"] += 1
                            continue
                        val_str = str(raw_val)
                        if is_encrypted(val_str):
                            counts["encrypted"] += 1
                            if mode in ("verify", "decrypt-rollback") and fernet is not None:
                                try:
                                    plain = fernet.decrypt(val_str.encode()).decode()
                                except InvalidToken:
                                    counts["failed"] += 1
                                    decrypt_failures += 1
                                    continue
                                if mode == "decrypt-rollback":
                                    updates[col_name] = plain
                        else:
                            counts["plaintext"] += 1
                            if mode == "apply" and fernet is not None:
                                updates[col_name] = fernet.encrypt(val_str.encode()).decode()

                    if updates:
                        await db.execute(
                            update(tbl).where(pk_col == row_id).values(**updates)
                        )
                        counts["updated"] += 1

                if mode in ("apply", "decrypt-rollback"):
                    await db.commit()

            print(
                f"[{table_label}] rows={counts['total']} encrypted_fields={counts['encrypted']} "
                f"plaintext_fields={counts['plaintext']} empty_fields={counts['empty']} "
                f"updated_rows={counts['updated']} decrypt_failures={counts['failed']}"
            )

    if decrypt_failures:
        print(f"ERROR: {decrypt_failures} field(s) failed decryption!", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Controlled idempotent encryption migration for OAuth tokens and credentials."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="Inspect plaintext vs encrypted counts only.")
    group.add_argument("--apply", action="store_true", help="Encrypt plaintext rows idempotently.")
    group.add_argument("--verify", action="store_true", help="Verify all ciphertext rows decrypt cleanly.")
    group.add_argument(
        "--decrypt-rollback",
        action="store_true",
        help="Decrypt ciphertext back to plaintext (requires --confirm-plaintext-rollback).",
    )
    group.add_argument(
        "--purge-db-key",
        action="store_true",
        help="Remove legacy quickly_encryption_key from app_setting after moving it to env.",
    )
    parser.add_argument(
        "--confirm-plaintext-rollback",
        action="store_true",
        help="Explicit acknowledgement required with --decrypt-rollback.",
    )
    parser.add_argument("--batch-size", type=int, default=200, help="Batch size per transaction.")
    args = parser.parse_args()

    if args.dry_run:
        mode = "dry-run"
    elif args.apply:
        mode = "apply"
    elif args.verify:
        mode = "verify"
    elif args.decrypt_rollback:
        mode = "decrypt-rollback"
    else:
        mode = "purge-db-key"

    return asyncio.run(
        run_migration(
            mode=mode,
            batch_size=max(1, args.batch_size),
            confirm_rollback=args.confirm_plaintext_rollback,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
