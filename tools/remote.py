"""Remote control via Telegram (Stage 11).

Runs a Telegram bot that forwards text messages into Javes and returns replies.
Dangerous actions still pass through the permission layer; approval requests are
sent as inline buttons so you can approve from your phone.

The bot never executes commands for user IDs outside ``allowed_user_ids`` (when
that list is non-empty). All traffic is plain Telegram traffic to api.telegram.org;
nothing else leaves the machine.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.request
from typing import Any, Callable

from security.redaction import safe_json
from tools.base import Tool

TOKEN = ""
ALLOWED: set[int] = set()
APPROVAL_TIMEOUT = 180.0
LAST_CHAT: int | None = None
_handler: Callable[[str], str] | None = None
APPROVALS: Any = None
CREDENTIALS: Any = None

_pending: dict[str, dict[str, Any]] = {}
_pending_lock = threading.Lock()


def configure(
    token: str,
    allowed_ids: list[int],
    handler: Callable[[str], str],
    approvals: Any = None,
) -> None:
    global TOKEN, ALLOWED, _handler, APPROVALS, CREDENTIALS
    TOKEN = token or ""
    ALLOWED = {int(x) for x in (allowed_ids or [])}
    _handler = handler
    APPROVALS = approvals
    CREDENTIALS = approvals.register_approver("telegram") if approvals is not None else None


def available() -> bool:
    try:
        import telegram  # noqa: F401
    except ImportError:
        return False
    return bool(TOKEN)


def _api(method: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not TOKEN:
        raise RuntimeError("telegram not configured")
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8", "ignore") or "{}")
    if not data.get("ok", False):
        raise RuntimeError(data.get("description", "telegram API error"))
    return data


def _default_chat() -> int | None:
    if LAST_CHAT is not None:
        return LAST_CHAT
    return next(iter(ALLOWED), None)


def send_message(text: str, chat_id: int | None = None) -> str:
    """Send a Telegram message. Used both as a tool and for alerts."""
    if not TOKEN:
        return "telegram not configured"
    target = chat_id if chat_id is not None else _default_chat()
    if target is None:
        return "no chat id available (send the bot a message first)"
    try:
        _api("sendMessage", {"chat_id": target, "text": text[:4000]})
    except Exception as exc:
        return f"telegram send failed: {exc}"
    return f"sent to chat {target}"


# ---------------------------------------------------------------- approvals

def request_approval(request) -> Any:
    """Send an inline yes/no prompt to Telegram.

    With the shared :class:`ApprovalManager`, this is a *channel*: it registers
    the prompt and returns ``None``; the manager blocks with a deadline and the
    button callback resolves the exact request with authenticated credentials.
    Without a manager (legacy/standalone use) it blocks locally and returns a
    strict decision.
    """
    if not TOKEN:
        return False
    target = _default_chat()
    if target is None:
        return False

    tool = getattr(request, "tool", "action")
    risk = getattr(getattr(request, "risk", None), "value",
                   getattr(request, "risk", "unknown"))
    reason = getattr(request, "reason", "")
    args = getattr(request, "args_display", None) or safe_json(
        getattr(request, "args", {}) or {}, limit=1200
    )
    is_deferred = APPROVALS is not None and APPROVALS.is_pending(getattr(request, "id", ""))
    token = getattr(request, "id", "") if is_deferred else secrets.token_urlsafe(24)
    event = threading.Event()
    entry = {"id": token, "event": event, "approved": False, "created": time.time()}
    with _pending_lock:
        _pending[token] = entry

    from security.redaction import redact_text
    text = redact_text(
        f"Javes wants permission to run: {tool}\n"
        f"risk: {risk}\n"
        f"reason: {reason}\n"
        f"args: {args}"
    )
    keyboard = {
        "inline_keyboard": [[
            {"text": "Approve", "callback_data": f"approve:{token}"},
            {"text": "Deny", "callback_data": f"deny:{token}"},
        ]]
    }
    try:
        _api("sendMessage", {
            "chat_id": target,
            "text": text[:4000],
            "reply_markup": keyboard,
        })
    except Exception:
        with _pending_lock:
            _pending.pop(token, None)
        return False
    if is_deferred:
        return None  # ApprovalManager owns the wait; callback resolves it

    try:
        event.wait(APPROVAL_TIMEOUT)
    finally:
        with _pending_lock:
            _pending.pop(token, None)
    return bool(entry["approved"])


def resolve_approval(token: str, approved: Any) -> bool:
    """Resolve a Telegram button press; never coerce arbitrary truthy values."""
    if APPROVALS is not None and CREDENTIALS is not None and APPROVALS.is_pending(str(token)):
        from security.approval import coerce_decision

        decision = coerce_decision(approved)
        if decision is None:
            return False
        return APPROVALS.resolve(str(token), decision, CREDENTIALS.secret,
                                 reason="Telegram inline approval")
    with _pending_lock:
        entry = _pending.get(str(token))
        if entry is None:
            return False
        entry["approved"] = approved is True
        entry["event"].set()
        return True


# ---------------------------------------------------------------- bot

def _run_bot_blocking() -> None:
    import asyncio

    from telegram import Update
    from telegram.ext import (
        Application,
        CallbackQueryHandler,
        CommandHandler,
        MessageHandler,
        filters,
    )

    async def start(update: Update, context) -> None:
        global LAST_CHAT
        LAST_CHAT = update.effective_chat.id
        await update.message.reply_text("Javes online. Send me a command.")

    async def handle(update: Update, context) -> None:
        global LAST_CHAT
        user_id = update.effective_user.id
        if ALLOWED and user_id not in ALLOWED:
            await update.message.reply_text("Not authorized.")
            return
        LAST_CHAT = update.effective_chat.id
        text = update.message.text or ""
        # Run the (blocking) Javes turn off the event loop so inline approval
        # callbacks can still be received while it waits for an answer.
        try:
            reply = (await asyncio.to_thread(_handler, text)
                     if _handler else "no handler configured")
        except Exception as exc:
            reply = f"Javes hit an error: {type(exc).__name__}: {exc}"
        await update.message.reply_text((reply or "(no reply)")[:4000])

    async def on_callback(update: Update, context) -> None:
        query = update.callback_query
        if query is None:
            return
        if ALLOWED and query.from_user.id not in ALLOWED:
            await query.answer("Not authorized", show_alert=True)
            return
        action, _, token = (query.data or "").partition(":")
        approved = action == "approve"
        resolved = resolve_approval(token, approved)
        await query.answer("Approved" if approved else "Denied")
        if resolved and query.message is not None:
            try:
                await query.edit_message_text(
                    (query.message.text or "") +
                    ("\n\nApproved." if approved else "\n\nDenied.")
                )
            except Exception:
                pass

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", start))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
    app.run_polling()


def start_bot_background() -> threading.Thread:
    thread = threading.Thread(target=_run_bot_blocking, daemon=True, name="javes-telegram")
    thread.start()
    return thread


def run_bot() -> None:
    """Run the bot in the current thread (Ctrl+C stops it)."""
    _run_bot_blocking()


def build_remote_tools() -> list[Tool]:
    from security.permissions import Risk

    return [
        Tool("telegram_send", "Send a message to you on Telegram.", Risk.SAFE,
             send_message, available),
    ]
