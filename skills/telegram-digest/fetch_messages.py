#!/usr/bin/env python3
"""
fetch_messages.py — Telethon-based Telegram channel message fetcher.

Usage:
    python fetch_messages.py --channel <username_or_id> [--hours <N>] [--session <path>]

Output:
    JSON array to stdout. Each element represents one message.
    Errors are written to stderr; stdout always contains valid JSON.

Exit codes:
    0  — success (even if zero messages found)
    1  — fatal error (auth failure, channel not found, etc.)
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path


# ---------------------------------------------------------------------------
# Dependency check — give a clear error before Telethon import fails.
# ---------------------------------------------------------------------------
try:
    from telethon import TelegramClient
    from telethon.errors import (
        SessionPasswordNeededError,
        FloodWaitError,
        ChannelPrivateError,
        UsernameNotOccupiedError,
        UsernameInvalidError,
    )
    from telethon.tl.types import (
        MessageMediaPhoto,
        MessageMediaDocument,
        MessageMediaWebPage,
        MessageMediaUnsupported,
        PeerChannel,
    )
except ImportError:
    print(json.dumps({
        "error": "telethon is not installed. Run: pip install telethon",
        "messages": []
    }), file=sys.stdout)
    sys.exit(1)


# ---------------------------------------------------------------------------
# CLI arguments
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch Telegram channel messages and output JSON."
    )
    parser.add_argument(
        "--channel",
        required=True,
        help="Channel username (e.g. durov) or numeric ID (e.g. -1001234567890).",
    )
    parser.add_argument(
        "--hours",
        type=float,
        default=24.0,
        help="How many hours back to fetch (default: 24).",
    )
    parser.add_argument(
        "--session",
        default=None,
        help=(
            "Path to the Telethon .session file (without extension). "
            "Defaults to TELEGRAM_SESSION env var, then ~/.openclaw/tg_digest."
        ),
    )
    parser.add_argument(
        "--api-id",
        default=None,
        help="Telegram API ID. Defaults to TELEGRAM_API_ID env var.",
    )
    parser.add_argument(
        "--api-hash",
        default=None,
        help="Telegram API Hash. Defaults to TELEGRAM_API_HASH env var.",
    )
    return parser.parse_args()


# ---------------------------------------------------------------------------
# Media type classifier
# ---------------------------------------------------------------------------
def classify_media(message) -> str | None:
    """Return a short string describing the media type, or None if no media."""
    media = getattr(message, "media", None)
    if media is None:
        return None
    if isinstance(media, MessageMediaPhoto):
        return "photo"
    if isinstance(media, MessageMediaDocument):
        # Try to identify videos, GIFs, voice notes by MIME type
        doc = getattr(media, "document", None)
        mime = getattr(doc, "mime_type", "") or ""
        if mime.startswith("video/"):
            return "video"
        if mime == "image/gif":
            return "gif"
        if mime.startswith("audio/"):
            return "audio"
        return "document"
    if isinstance(media, MessageMediaWebPage):
        return "webpage_preview"
    if isinstance(media, MessageMediaUnsupported):
        return "unsupported_media"
    return "other_media"


# ---------------------------------------------------------------------------
# Message serialiser
# ---------------------------------------------------------------------------
def serialise_message(message, fetch_window_end: datetime) -> dict:
    """
    Convert a Telethon Message object into a plain dict safe for JSON output.

    Fields returned:
        id          — Telegram message ID (int)
        date        — ISO 8601 UTC timestamp string
        text        — message text (may be empty string for media-only posts)
        media_type  — "photo" / "video" / "document" / ... or null
        has_media   — bool shorthand
        is_pinned   — bool (pinned messages are elevated in importance)
        views       — view count if available (int or null)
        forwards    — forward count if available (int or null)
        reply_to_id — ID of the message this is a reply to (int or null)
        edit_date   — ISO 8601 UTC timestamp if the message was edited, else null
        url         — first URL extracted from entities, or null
    """
    text = message.message or ""

    # Extract first URL from entities (links are often the payload of channel posts)
    url = None
    if message.entities:
        for entity in message.entities:
            entity_type = type(entity).__name__
            if entity_type in ("MessageEntityUrl", "MessageEntityTextUrl"):
                if entity_type == "MessageEntityTextUrl":
                    url = getattr(entity, "url", None)
                else:
                    # Plain URL — slice it from the text
                    try:
                        url = text[entity.offset : entity.offset + entity.length]
                    except (AttributeError, TypeError):
                        pass
                if url:
                    break

    media_type = classify_media(message)

    msg_date: datetime = message.date
    if msg_date.tzinfo is None:
        msg_date = msg_date.replace(tzinfo=timezone.utc)

    edit_date = getattr(message, "edit_date", None)
    edit_date_str = None
    if edit_date is not None:
        if edit_date.tzinfo is None:
            edit_date = edit_date.replace(tzinfo=timezone.utc)
        edit_date_str = edit_date.isoformat()

    return {
        "id": message.id,
        "date": msg_date.isoformat(),
        "text": text,
        "media_type": media_type,
        "has_media": media_type is not None,
        "is_pinned": bool(getattr(message, "pinned", False)),
        "views": getattr(message, "views", None),
        "forwards": getattr(message, "forwards", None),
        "reply_to_id": (
            getattr(message.reply_to, "reply_to_msg_id", None)
            if getattr(message, "reply_to", None)
            else None
        ),
        "edit_date": edit_date_str,
        "url": url,
    }


# ---------------------------------------------------------------------------
# Core async fetch logic
# ---------------------------------------------------------------------------
async def fetch(
    channel_target: str,
    hours: float,
    session_path: str,
    api_id: int,
    api_hash: str,
) -> list[dict]:
    """Connect, fetch messages from the last `hours` hours, return list of dicts."""

    client = TelegramClient(session_path, api_id, api_hash)

    try:
        await client.connect()

        if not await client.is_user_authorized():
            # This should never happen in production — the session file was created
            # during the one-time setup. Surface a clear error if it does.
            raise RuntimeError(
                "Telegram session is not authorised. "
                "Run the one-time setup: python fetch_messages.py --setup"
            )

        # Resolve channel — accept @username, plain username, or numeric ID
        if channel_target.lstrip("-").isdigit():
            entity = await client.get_entity(int(channel_target))
        else:
            username = channel_target.lstrip("@")
            entity = await client.get_entity(username)

        # Calculate the time window
        now_utc = datetime.now(timezone.utc)
        cutoff = now_utc - timedelta(hours=hours)

        messages_out: list[dict] = []

        # iter_messages returns newest first; we stop as soon as we pass the cutoff
        async for message in client.iter_messages(entity, reverse=False):
            msg_date = message.date
            if msg_date.tzinfo is None:
                msg_date = msg_date.replace(tzinfo=timezone.utc)

            # Stop iterating once we've gone past the time window
            if msg_date < cutoff:
                break

            # Skip service messages (pin notices, join/leave, etc.)
            if message.action is not None:
                continue

            messages_out.append(serialise_message(message, now_utc))

        # Return in chronological order (oldest first) — more natural for the LLM
        messages_out.reverse()
        return messages_out

    except FloodWaitError as e:
        raise RuntimeError(
            f"Telegram rate limit hit. Must wait {e.seconds} seconds before retrying."
        ) from e
    except ChannelPrivateError:
        raise RuntimeError(
            f"Channel '{channel_target}' is private or the account is not a member."
        )
    except (UsernameNotOccupiedError, UsernameInvalidError):
        raise RuntimeError(
            f"Channel '{channel_target}' not found. Check the username or ID."
        )
    finally:
        await client.disconnect()


# ---------------------------------------------------------------------------
# One-time interactive setup (creates the session file)
# ---------------------------------------------------------------------------
async def run_setup(session_path: str, api_id: int, api_hash: str) -> None:
    """Interactive first-time authentication. Run this manually once."""
    print(f"Starting one-time Telegram authentication...", file=sys.stderr)
    print(f"Session will be saved to: {session_path}.session", file=sys.stderr)

    client = TelegramClient(session_path, api_id, api_hash)
    await client.start()  # Prompts for phone number + OTP interactively

    me = await client.get_me()
    print(
        f"\nAuthenticated successfully as: {me.first_name} (@{me.username})",
        file=sys.stderr,
    )
    print(
        f"Session saved. You can now use this script non-interactively.",
        file=sys.stderr,
    )
    await client.disconnect()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> None:
    # Handle --setup as a special early-exit mode
    if "--setup" in sys.argv:
        # Minimal arg parsing for setup mode
        setup_parser = argparse.ArgumentParser(add_help=False)
        setup_parser.add_argument("--session", default=None)
        setup_parser.add_argument("--api-id", default=None)
        setup_parser.add_argument("--api-hash", default=None)
        setup_args, _ = setup_parser.parse_known_args()

        api_id_raw = setup_args.api_id or os.environ.get("TELEGRAM_API_ID")
        api_hash_val = setup_args.api_hash or os.environ.get("TELEGRAM_API_HASH")
        session_val = (
            setup_args.session
            or os.environ.get("TELEGRAM_SESSION")
            or str(Path.home() / ".openclaw" / "tg_digest")
        )

        if not api_id_raw or not api_hash_val:
            print(
                "Error: --api-id and --api-hash (or TELEGRAM_API_ID / TELEGRAM_API_HASH "
                "env vars) are required for setup.",
                file=sys.stderr,
            )
            sys.exit(1)

        Path(session_val).parent.mkdir(parents=True, exist_ok=True)
        asyncio.run(run_setup(session_val, int(api_id_raw), api_hash_val))
        sys.exit(0)

    # Normal fetch mode
    args = parse_args()

    # Resolve credentials from args → env vars → error
    api_id_raw = args.api_id or os.environ.get("TELEGRAM_API_ID")
    api_hash_val = args.api_hash or os.environ.get("TELEGRAM_API_HASH")

    if not api_id_raw:
        print(
            json.dumps({
                "error": (
                    "Telegram API ID not found. Set TELEGRAM_API_ID env var "
                    "or pass --api-id."
                ),
                "messages": [],
            })
        )
        sys.exit(1)

    if not api_hash_val:
        print(
            json.dumps({
                "error": (
                    "Telegram API Hash not found. Set TELEGRAM_API_HASH env var "
                    "or pass --api-hash."
                ),
                "messages": [],
            })
        )
        sys.exit(1)

    try:
        api_id_int = int(api_id_raw)
    except ValueError:
        print(
            json.dumps({"error": "TELEGRAM_API_ID must be a number.", "messages": []})
        )
        sys.exit(1)

    # Resolve session path
    session_path = (
        args.session
        or os.environ.get("TELEGRAM_SESSION")
        or str(Path.home() / ".openclaw" / "tg_digest")
    )
    # Strip .session extension if the user accidentally included it
    if session_path.endswith(".session"):
        session_path = session_path[:-8]

    try:
        messages = asyncio.run(
            fetch(
                channel_target=args.channel,
                hours=args.hours,
                session_path=session_path,
                api_id=api_id_int,
                api_hash=api_hash_val,
            )
        )

        output = {
            "channel": args.channel,
            "hours": args.hours,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "message_count": len(messages),
            "messages": messages,
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))

    except RuntimeError as e:
        # Known, handleable errors — exit 1 but still emit valid JSON
        print(
            json.dumps({"error": str(e), "messages": []}),
            file=sys.stdout,
        )
        sys.exit(1)

    except Exception as e:
        # Unexpected errors
        print(
            json.dumps({"error": f"Unexpected error: {e}", "messages": []}),
            file=sys.stdout,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
