
"""
AutoTrader - main.py
Email listener → parse alert → reference lookup → place trade → log + notify.
Transport-agnostic design: swap email for webhook by replacing the ingestion layer.
"""

import os
import ssl
import json
import re
import logging
import logging.config
import time
import yaml
from datetime import datetime, timezone
from dotenv import load_dotenv
from email.header import decode_header
from imapclient import IMAPClient
import email as email_lib
import certifi
import platform

load_dotenv()

# --- Logging ---
os.makedirs('log', exist_ok=True)
try:
    with open("config/logging.yml", "r") as f:
        logging.config.dictConfig(yaml.load(f, Loader=yaml.FullLoader))
except FileNotFoundError:
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(name)s %(levelname)s: %(message)s',
        handlers=[logging.StreamHandler(), logging.FileHandler('log/application.log')]
    )
logger = logging.getLogger('main')

# --- Env ---
EMAIL_HOST = os.getenv("EMAIL_HOST", "imap.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "993"))
EMAIL_USER = os.getenv("EMAIL_USER", "")
EMAIL_PASS = os.getenv("EMAIL_PASS", "")
SENDER_EMAIL = os.getenv("SENDER_EMAIL", "noreply@tradingview.com")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_ECP_CHANNEL_CHAT_ID", "")
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")
SUPABASE_POLL_INTERVAL = int(os.getenv("SUPABASE_POLL_INTERVAL", "3"))
SUPABASE_MAX_AGE_MINUTES = int(os.getenv("SUPABASE_MAX_AGE_MINUTES", "180"))

telegram_bot = None
try:
    if TELEGRAM_BOT_TOKEN:
        import telebot
        telegram_bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
except Exception:
    logger.warning("Telegram init failed, continuing without notifications")

# --- Dedup tracking (in-memory, survives within one session) ---
processed_uids = set()

# --- Retry queue for SELLs that were blocked because BUY hadn't filled yet ---
# List of dicts: {queued_at, account_id, ibkr_symbol, alert_ticker, quantity, price, notification_dt, sl_val, tp_val, tpsl_method, row_id, strategy, ref_instrument_type}
SELL_RETRY_DELAY_SECONDS = int(os.getenv("SELL_RETRY_DELAY_SECONDS", "60"))
sell_retry_queue = []

# --- Strategy order tracker: maps (strategy, ticker, account) → list of order IDs ---
# Populated on BUY, consumed on SELL to cancel only that strategy's orders
strategy_order_tracker = {}  # key: (strategy_name, ibkr_symbol, account) → [order_id, tp_id, sl_id]

# --- Bot start timestamp (set at startup, used to ignore old alerts) ---
bot_start_time_utc = None

# --- Idle timeout (None on Windows = poll mode) ---
IDLE_TIMEOUT = 10


# =============================================================
# Reference file loader
# =============================================================

def load_reference(path: str = "config/reference.json") -> dict:
    """
    Load reference file. Supports two formats:

    Multi-account format (new):
    {
      "accounts": {
        "DUO840640": {
          "enabled": true,
          "tickers": { "AAPL": {"ibkr_symbol": "AAPL", ...}, ... }
        },
        "DUO840641": { ... }
      }
    }

    Flat format (legacy, backwards compatible):
    {
      "AAPL": {"ibkr_symbol": "AAPL", "instrument_type": "STK", "quantity": 1},
      ...
    }
    Flat format uses IBKR_ACCOUNT env var as the single account.

    Returns: {"accounts": {"ACCT_ID": {"enabled": bool, "tickers": {...}}, ...}}
    """
    if not os.path.exists(path):
        logger.error(f"No reference file found at {path}")
        return {}

    with open(path, 'r') as f:
        ref = json.load(f)

    # Detect format
    if "accounts" in ref:
        # Multi-account format
        total_tickers = sum(len(a.get("tickers", {})) for a in ref["accounts"].values())
        enabled = [aid for aid, a in ref["accounts"].items() if a.get("enabled", True)]
        logger.info(f"Loaded reference: {len(ref['accounts'])} accounts, {total_tickers} total tickers, {len(enabled)} enabled from {path}")
        return ref
    else:
        # Flat format — wrap in single-account structure
        acct = os.getenv("IBKR_ACCOUNT", "")
        if not acct:
            acct = "DEFAULT"
        wrapped = {
            "accounts": {
                acct: {
                    "enabled": True,
                    "tickers": ref,
                }
            }
        }
        logger.info(f"Loaded reference: {len(ref)} tickers for account {acct} from {path} (flat format)")
        return wrapped


# =============================================================
# Email parsing
# =============================================================

def parse_alert(subject: str, body: str) -> dict:
    """
    Parse TradingView alert email into trade intent.
    Returns dict or None if unparseable.
    """
    result = {}

    # --- Action, price, quantity, ticker from body ---
    body_pattern = r'order\s+(\w+)\s+@\s+(\d+\.?\d*)\s+for\s+(\d+\.?\d*)\s+filled\s+on\s+([\w!]+)\s+at\s+(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)'
    m = re.search(body_pattern, body, re.IGNORECASE)
    if not m:
        logger.debug(f"Body regex no match: {body[:150]}")
        return None

    result['action'] = m.group(1).upper()  # BUY or SELL
    result['price'] = float(m.group(2))
    result['alert_quantity'] = float(m.group(3))  # NOT used for trading, just logged
    result['alert_ticker'] = m.group(4)
    result['timestamp'] = datetime.strptime(m.group(5), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

    # --- SL/TP from body: (, val1, val2, val3, SL, TP) ---
    sl_val, tp_val, sl_tp_mode = None, None, "pct"

    body_sltp = re.search(r'\(,\s*[+-]?\d+\.?\d*,\s*[+-]?\d+\.?\d*,\s*[+-]?\d+\.?\d*,\s*(\d+\.?\d*),\s*(\d+\.?\d*)\)', body)
    if body_sltp:
        sl_val = float(body_sltp.group(1))
        tp_val = float(body_sltp.group(2))

    # --- SL/TP from subject ---
    # Priority order: body > subject pct > subject pts > subject TP-only
    subj_pct = re.search(r'(\d+\.?\d*)%SL\s+(\d+\.?\d*)%TP', subject)
    subj_pts = re.search(r'(\d+\.?\d*)SL\s+(\d+\.?\d*)TP', subject)
    subj_ratio = re.search(r'(\d+)SL:(\d+)TP', subject)  # Only "3SL:1TP" colon format — NOT "100SL 50TP"

    # TP-only patterns: "50TP", "5%TP", "3ATR TP", "30PTs TP"
    subj_tp_only_pct = re.search(r'(\d+\.?\d*)%TP', subject) if not subj_pct else None
    subj_tp_only_pts_num = re.search(r'(?<!\d)(\d+\.?\d*)TP', subject) if not subj_pts else None  # "50TP"
    subj_tp_only_pts_label = re.search(r'(\d+\.?\d*)PTs?\s*TP', subject, re.IGNORECASE) if not subj_pts else None
    subj_atr_tp = re.search(r'(\d+\.?\d*)ATR\s*TP', subject, re.IGNORECASE)

    if body_sltp:
        # Body takes priority
        sl_tp_mode = "pct"  # body params are always pct
    elif subj_pct:
        sl_val = float(subj_pct.group(1))
        tp_val = float(subj_pct.group(2))
        sl_tp_mode = "pct"
    elif subj_ratio:
        # "3SL:1TP" — ratio label, not actual SL/TP values
        logger.info(f"SL:TP ratio detected in subject ({subj_ratio.group(0)}) — no bracket order, plain BUY/SELL only")
        sl_val = None
        tp_val = None
        sl_tp_mode = "pts"
    elif subj_pts:
        sl_val = float(subj_pts.group(1))
        tp_val = float(subj_pts.group(2))
        sl_tp_mode = "pts"
    elif subj_atr_tp:
        # 3ATR TP — this is a strategy label, not an actual TP price
        # Bot places plain order; exit comes as separate SELL email
        logger.info(f"ATR TP detected in subject — no bracket order, plain BUY/SELL only")
        tp_val = None
        sl_tp_mode = "pts"
    elif subj_tp_only_pct:
        tp_val = float(subj_tp_only_pct.group(1))
        sl_tp_mode = "pct"
    elif subj_tp_only_pts_label:
        tp_val = float(subj_tp_only_pts_label.group(1))
        sl_tp_mode = "pts"
    elif subj_tp_only_pts_num:
        tp_val = float(subj_tp_only_pts_num.group(1))
        sl_tp_mode = "pts"

    # Handle "no SL" or "No SL" explicitly
    if re.search(r'no\s*SL', subject, re.IGNORECASE):
        sl_val = None

    result['sl_val'] = sl_val
    result['tp_val'] = tp_val
    result['sl_tp_mode'] = sl_tp_mode

    # --- Alert ID from subject (if present) ---
    result['alert_name'] = subject.replace("Alert: ", "").strip()

    logger.info(
        f"Parsed: {result['action']} {result['alert_ticker']} "
        f"@${result['price']} SL={sl_val} TP={tp_val} mode={sl_tp_mode}"
    )
    return result


# =============================================================
# Notify
# =============================================================

def notify(message: str):
    """Send telegram + log. Never crash."""
    logger.info(f"NOTIFY: {message}")
    try:
        if telegram_bot and TELEGRAM_CHAT_ID:
            telegram_bot.send_message(TELEGRAM_CHAT_ID, message)
    except Exception as e:
        logger.warning(f"Telegram send failed: {e}")


# =============================================================
# Process one alert
# =============================================================

def process_alert(subject: str, body: str, reference: dict, msg_uid: str = ""):
    """Parse → lookup → trade on each matching account → log. One alert = multiple outcomes."""
    from trade import place_trade

    # Dedup
    if msg_uid and msg_uid in processed_uids:
        logger.info(f"IGNORED [dup]: uid={msg_uid}")
        return
    if msg_uid:
        processed_uids.add(msg_uid)

    # Parse
    alert = parse_alert(subject, body)
    if not alert:
        logger.warning(f"IGNORED [unparseable]: {subject[:80]}")
        notify(f"[WARN] Unparseable alert: {subject[:80]}")
        return

    alert_ticker = alert['alert_ticker']
    action = alert['action']

    # Loop through all enabled accounts
    accounts = reference.get("accounts", {})
    matched_any = False

    for account_id, account_cfg in accounts.items():
        if not account_cfg.get("enabled", True):
            continue

        tickers = account_cfg.get("tickers", {})
        if alert_ticker not in tickers:
            continue

        matched_any = True
        ref = tickers[alert_ticker]
        ibkr_symbol = ref['ibkr_symbol']
        instrument_type = ref.get('instrument_type', 'STK')
        quantity = ref['quantity']

        logger.info(f"[{account_id}] Processing {action} {alert_ticker} qty={quantity}")

        # Place trade for this account
        result = place_trade(
            ticker=alert_ticker,
            ibkr_symbol=ibkr_symbol,
            instrument_type=instrument_type,
            action=action,
            quantity=quantity,
            price=alert['price'],
            notification_dt=alert['timestamp'],
            sl_val=alert.get('sl_val'),
            tp_val=alert.get('tp_val'),
            sl_tp_mode=alert.get('sl_tp_mode', 'pct'),
            alert_id=msg_uid,
            alert_name=alert.get('alert_name', ''),
            account=account_id,
        )

        # Structured log line
        log_line = (
            f"[{result['outcome'].upper()}] "
            f"account={account_id} "
            f"alert_id={msg_uid} "
            f"alert_name={alert.get('alert_name','')} "
            f"action={action} ticker={alert_ticker} ibkr={ibkr_symbol} "
            f"qty={quantity} price=${alert['price']} "
            f"sl={alert.get('sl_val')} tp={alert.get('tp_val')} mode={alert.get('sl_tp_mode')} "
            f"order_id={result.get('order_id')} reason={result.get('reason')}"
        )
        logger.info(log_line)

        # Append to trades.csv
        try:
            import csv as _csv
            import pytz
            est = pytz.timezone('America/New_York')

            trades_file = os.path.join("log", "trades.csv")

            order_sent = datetime.now(est).strftime("%Y-%m-%d %H:%M:%S")
            order_filled = result.get('fill_time', '')

            needs_header = not os.path.exists(trades_file) or os.path.getsize(trades_file) == 0

            try:
                f = open(trades_file, "a", newline="")
            except PermissionError:
                alt_file = os.path.join("log", f"trades_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
                logger.warning(f"trades.csv locked, writing to {alt_file}")
                f = open(alt_file, "a", newline="")
                needs_header = True

            header_row = [
                "order_sent_est", "order_filled_est", "account", "alert_id", "alert_name",
                "outcome", "action", "ticker", "ibkr_symbol", "instrument_type",
                "quantity", "price", "sl", "tp", "sl_tp_mode", "order_id", "reason"
            ]

            with f:
                if not needs_header:
                    try:
                        with open(trades_file, "r") as check:
                            first_line = check.readline().strip()
                            if first_line and not first_line.startswith("order_sent"):
                                needs_header = True
                    except Exception:
                        pass

                writer = _csv.writer(f)
                if needs_header:
                    writer.writerow(header_row)
                writer.writerow([
                    order_sent,
                    order_filled,
                    account_id,
                    msg_uid,
                    alert.get('alert_name', ''),
                    result['outcome'],
                    action,
                    alert_ticker,
                    ibkr_symbol,
                    instrument_type,
                    quantity,
                    alert['price'],
                    alert.get('sl_val'),
                    alert.get('tp_val'),
                    alert.get('sl_tp_mode'),
                    result.get('order_id'),
                    result.get('reason'),
                ])
        except Exception as e:
            logger.warning(f"Failed to write trades.csv: {e}")

        # Notify
        emoji = {"executed": "[OK]", "rejected": "[X]", "error": "[ERR]"}.get(result['outcome'], "[?]")
        notify(f"{emoji} [{account_id}] {result['outcome'].upper()}: {action} {ibkr_symbol} x{quantity} @${alert['price']} | {result['reason']}")

    if not matched_any:
        logger.warning(f"REJECTED: {alert_ticker} not in any account's reference — skipping trade")
        notify(f"[X] {alert_ticker} not in any account — trade skipped")


# =============================================================
# Email fetcher
# =============================================================

def fetch_and_process(mail: IMAPClient, reference: dict):
    """Fetch unseen emails, process each."""
    try:
        email_ids = mail.search(['UNSEEN', 'FROM', SENDER_EMAIL])
        if not email_ids:
            return

        logger.info(f"Found {len(email_ids)} unseen emails")
        msg_data = mail.fetch(email_ids, [b"RFC822", b"UID"])

        for eid, data in msg_data.items():
            try:
                uid = str(eid)  # Use IMAP UID for dedup
                raw = data.get(b'RFC822') or data.get('RFC822')
                if not raw:
                    logger.warning(f"Empty email body for uid={uid}, skipping")
                    continue
                msg = email_lib.message_from_bytes(raw)

                subject, enc = decode_header(msg["Subject"])[0]
                if isinstance(subject, bytes):
                    subject = subject.decode(enc or "utf-8")
                subject = subject.strip()

                body = msg.get_payload(decode=True)
                if body:
                    body = body.decode().strip()
                else:
                    body = ""

                logger.info(f"Email uid={uid} subject={subject[:80]}")
                process_alert(subject, body, reference, msg_uid=uid)

            except Exception as e:
                logger.exception(f"Error processing email {eid}: {e}")

    except Exception as e:
        logger.exception(f"Error fetching emails: {e}")


# =============================================================
# Supabase alert processing
# =============================================================

def process_supabase_alert(row: dict, reference: dict):
    """Process a single Supabase alert row. Fields are already parsed by the edge function."""
    from trade import place_trade

    row_id = row.get("id", "")
    strategy = row.get("strategy_name") or row.get("name") or row.get("strategy") or ""
    ticker = row.get("ticker") or row.get("symbol") or ""
    action = (row.get("action") or "").upper()
    price = row.get("price")
    sl_val = row.get("sl_val")
    tp_val = row.get("tp_val")
    tpsl_method = row.get("tpsl_method") or "pts"
    instrument_type = (row.get("instrument_type") or "STK").upper()
    timestamp_str = row.get("time") or row.get("timestamp") or ""

    # Normalize instrument_type
    if instrument_type in ("FUTURE", "FUTURES", "FUT"):
        instrument_type = "FUT"
    elif instrument_type in ("CRYPTO", "EQUITIES", "STOCK", "STK"):
        instrument_type = "STK"

    # Dedup
    if row_id in processed_uids:
        logger.info(f"IGNORED [dup]: supabase id={row_id}")
        return
    processed_uids.add(row_id)

    if not action or not ticker or not price:
        logger.warning(f"IGNORED [incomplete]: supabase id={row_id} action={action} ticker={ticker} price={price}")
        return

    try:
        price = float(price)
    except (ValueError, TypeError):
        logger.warning(f"IGNORED [bad price]: supabase id={row_id} price={price}")
        return

    # Parse timestamp
    try:
        notification_dt = datetime.strptime(timestamp_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        notification_dt = datetime.now(timezone.utc)

    # Map ticker to reference format (e.g., "CL1!" from TradingView)
    # Try direct match first, then try with common suffixes
    alert_ticker = ticker
    if alert_ticker not in _flatten_tickers(reference):
        # Try adding "1!" for futures
        if instrument_type == "FUT" and not alert_ticker.endswith("!"):
            alt = alert_ticker + "1!"
            if alt in _flatten_tickers(reference):
                alert_ticker = alt

    logger.info(f"Supabase alert: {action} {alert_ticker} @${price} SL={sl_val} TP={tp_val} mode={tpsl_method} strategy={strategy[:60]}")

    # Loop through all enabled accounts
    accounts = reference.get("accounts", {})
    matched_any = False

    for account_id, account_cfg in accounts.items():
        if not account_cfg.get("enabled", True):
            continue

        # --- Strategy-based matching (new format) ---
        # Match strategy name from Supabase against strategies in reference
        # Then match ticker within that strategy
        strategies = account_cfg.get("strategies", {})
        matched_ref = None
        matched_strat_name = None

        for strat_name, strat_cfg in strategies.items():
            # All words in reference strategy name must appear in alert strategy name
            strat_words = strat_name.lower().split()
            if all(w in strategy.lower() for w in strat_words):
                strat_tickers = strat_cfg.get("tickers", {})
                if alert_ticker in strat_tickers:
                    matched_ref = strat_tickers[alert_ticker]
                    matched_strat_name = strat_name
                    break
                # Also try raw ticker (without 1!)
                if ticker in strat_tickers:
                    matched_ref = strat_tickers[ticker]
                    matched_strat_name = strat_name
                    alert_ticker = ticker
                    break

        if matched_ref:
            ibkr_symbol = matched_ref['ibkr_symbol']
            ref_instrument_type = matched_ref.get('instrument_type', 'STK')
            quantity = matched_ref['quantity']
            order_type_override = matched_ref.get('order_type', None)

            logger.info(f"[{account_id}] Strategy match: {matched_strat_name} | ticker={alert_ticker} ibkr={ibkr_symbol} qty={quantity}")
            matched_any = True
            # ATR bracket: if reference has "atr" and strategy has ratio (3SL:1TP),
            # calculate SL/TP as ratio × ATR
            ref_atr = matched_ref.get('atr')
            if ref_atr and (sl_val is None and tp_val is None):
                ratio_match = re.search(r'(\d+)SL[:](\d+)TP', strategy)
                if ratio_match:
                    sl_multiplier = int(ratio_match.group(1))
                    tp_multiplier = int(ratio_match.group(2))
                    sl_val = sl_multiplier * ref_atr
                    tp_val = tp_multiplier * ref_atr
                    tpsl_method = "pts"
                    logger.info(
                        f"[{account_id}] ATR bracket: {sl_multiplier}SL:{tp_multiplier}TP × ATR={ref_atr} → SL={sl_val} TP={tp_val} pts")

        else:
            # --- Ticker-based matching (legacy format) ---
            tickers = account_cfg.get("tickers", {})
            if alert_ticker not in tickers:
                continue

            ref = tickers[alert_ticker]
            ibkr_symbol = ref['ibkr_symbol']
            ref_instrument_type = ref.get('instrument_type', 'STK')
            quantity = ref['quantity']
            order_type_override = ref.get('order_type', None)
            matched_strat_name = None

            logger.info(f"[{account_id}] Ticker match: {alert_ticker} ibkr={ibkr_symbol} qty={quantity}")
            matched_any = True

        # === TRADING HOURS CHECK: skip BUY if outside strategy's allowed hours ===
        if action == "BUY" and matched_strat_name:
            strat_cfg = strategies.get(matched_strat_name, {})
            trading_hours = strat_cfg.get('trading_hours')
            if trading_hours:
                import pytz
                from datetime import time as dt_time
                et_now = datetime.now(pytz.timezone('America/New_York'))
                start_parts = trading_hours['start'].split(':')
                end_parts = trading_hours['end'].split(':')
                hrs_start = dt_time(int(start_parts[0]), int(start_parts[1]))
                hrs_end = dt_time(int(end_parts[0]), int(end_parts[1]))
                if not (hrs_start <= et_now.time() <= hrs_end):
                    logger.info(
                        f"[{account_id}] BUY blocked — outside trading hours for '{matched_strat_name}' (now={et_now.strftime('%H:%M')} ET, allowed={trading_hours['start']}-{trading_hours['end']})")
                    notify(
                        f"[X] [{account_id}] BUY {ibkr_symbol} blocked — outside trading hours ({trading_hours['start']}-{trading_hours['end']} ET)")
                    continue
        # === BUY GATE: block re-entry if strategy already has a live position ===
        if action == "BUY" and matched_strat_name:
            import position_state
            if position_state.is_open(matched_strat_name, ibkr_symbol, account_id):
                logger.warning(f"[{account_id}] BUY blocked — strategy '{matched_strat_name}' already has an open position for {ibkr_symbol}")
                notify(f"[X] [{account_id}] BUY {ibkr_symbol} blocked — strategy already has open position")
                continue

        # === SELL GATE ===
        # Check 1: position_state is the primary gate — runs for ALL SELLs.
        # When matched_strat_name is set (strategy-matched alert): check that specific
        # strategy's open position. Hard-block if not open — no IBKR call needed.
        # When matched_strat_name is None (legacy ticker-match): check if ANY strategy
        # has an open position for this symbol/account. If none do, hard-block.
        # This prevents the gate being skipped entirely on ticker-matched alerts.
        if action == "SELL":
            import position_state as _ps
            if matched_strat_name:
                # Gate 1: position_state says this strategy is open
                if not _ps.is_open(matched_strat_name, ibkr_symbol, account_id):
                    logger.warning(
                        f"[{account_id}] SELL blocked — position_state shows no open position "
                        f"for strategy '{matched_strat_name}' on {ibkr_symbol}. "
                        f"SL/TP likely already closed it. Ignoring alert."
                    )
                    notify(
                        f"[IGNORED] [{account_id}] SELL {ibkr_symbol} blocked — "
                        f"'{matched_strat_name}' has no recorded open position (SL/TP already closed?)"
                    )
                    continue

                # Gate 2: bracket orders still live in IBKR.
                # The fill event and SELL alert can arrive in the same poll cycle.
                # is_open() may still return True the moment the SL fires because
                # record_close() and is_open() run on the same thread. Checking
                # IBKR open orders directly is unambiguous: if the SL/TP order ID
                # is gone from openTrades(), the bracket already closed the position.
                # This is strategy-scoped — only checks THIS strategy's order IDs,
                # so other strategies' or manual brackets are completely unaffected.
                try:
                    from trade import ensure_connected
                    _conn = ensure_connected()
                    bracket_status = _ps.are_bracket_orders_live(
                        matched_strat_name, ibkr_symbol, account_id, _conn
                    )
                    logger.info(
                        f"[STATE] bracket_liveness check: are_bracket_orders_live("
                        f"{matched_strat_name}/{ibkr_symbol}/{account_id}) = '{bracket_status}'"
                    )
                    if bracket_status == "closed":
                        # SL/TP already closed this position — block the SELL.
                        _ps.record_close(
                            matched_strat_name, ibkr_symbol, account_id,
                            reason="SL/TP closed position (detected via bracket order check at SELL)"
                        )
                        logger.info(
                            f"[STATE] record_close (bracket check) -> "
                            f"{matched_strat_name}/{ibkr_symbol}/{account_id} "
                            f"reason='SL/TP closed (bracket Filled or position gone)'"
                        )
                        tracker_key = (matched_strat_name, ibkr_symbol, account_id)
                        if tracker_key in strategy_order_tracker:
                            del strategy_order_tracker[tracker_key]
                        logger.warning(
                            f"[{account_id}] SELL blocked — bracket orders for "
                            f"'{matched_strat_name}' on {ibkr_symbol} are Filled/gone from IBKR. "
                            f"SL/TP already closed this position. State cleared."
                        )
                        notify(
                            f"[IGNORED] [{account_id}] SELL {ibkr_symbol} blocked — "
                            f"bracket Filled/gone, SL/TP already closed '{matched_strat_name}'"
                        )
                        continue
                    elif bracket_status == "unknown":
                        # Brackets gone but position still exists — timing lag or manual
                        # position alongside strategy. Allow SELL using state qty.
                        logger.info(
                            f"[{account_id}] Bracket orders not found/active for "
                            f"'{matched_strat_name}' on {ibkr_symbol} but position still live — "
                            f"proceeding with SELL (manual position or timing lag)"
                        )
                    # bracket_status == "live": fall through, proceed normally
                except Exception as e:
                    logger.warning(
                        f"[{account_id}] bracket liveness check failed for "
                        f"'{matched_strat_name}' on {ibkr_symbol}: {e} — proceeding with SELL"
                    )
            else:
                # Ticker-match fallback: check if ANY bot strategy holds this symbol/account
                open_for_symbol = {
                    k: v for k, v in _ps.get_all_open().items()
                    if v.get("ibkr_symbol") == ibkr_symbol and v.get("account") == account_id
                }
                if not open_for_symbol:
                    logger.warning(
                        f"[{account_id}] SELL blocked — position_state shows no open position "
                        f"for {ibkr_symbol} on any strategy (ticker-matched alert). Ignoring."
                    )
                    notify(
                        f"[IGNORED] [{account_id}] SELL {ibkr_symbol} blocked — "
                        f"no open position found for any strategy on this symbol"
                    )
                    continue
                else:
                    logger.info(
                        f"[{account_id}] SELL (ticker-match): found {len(open_for_symbol)} open "
                        f"position(s) for {ibkr_symbol} — proceeding. "
                        f"Strategies: {[v['strategy'] for v in open_for_symbol.values()]}"
                    )

        # Build cancel list and sell quantity for SELL orders
        cancel_ids = None
        sell_quantity = quantity  # default from reference config
        if action == "SELL" and matched_strat_name:
            import position_state as _ps

            # Use quantity recorded at BUY time — not reference config, not total IBKR position.
            # This ensures the bot only ever closes the contracts it opened, regardless of how
            # many manual or other-strategy contracts exist on the same symbol/account.
            state_entry = _ps.get_open_entry(matched_strat_name, ibkr_symbol, account_id)
            if state_entry.get("quantity"):
                sell_quantity = state_entry["quantity"]
                if sell_quantity != quantity:
                    logger.info(
                        f"[{account_id}] SELL qty override: using state qty={sell_quantity} "
                        f"(reference config qty={quantity}) for '{matched_strat_name}'"
                    )

            # Cancel only this strategy's bracket orders — never cancel-all
            tracker_key = (matched_strat_name, ibkr_symbol, account_id)
            tracked = strategy_order_tracker.get(tracker_key, [])
            if tracked:
                cancel_ids = tracked
                logger.info(f"[{account_id}] SELL will cancel strategy orders: {cancel_ids}")
            else:
                state_ids = _ps.get_order_ids(matched_strat_name, ibkr_symbol, account_id)
                if state_ids:
                    cancel_ids = state_ids
                    logger.info(
                        f"[{account_id}] SELL: tracker empty, using state file IDs "
                        f"{cancel_ids} for '{matched_strat_name}'"
                    )
                else:
                    # No IDs anywhere — bracket was already cleaned up (SL/TP path)
                    # Send SELL with empty cancel list so no other orders are touched
                    cancel_ids = []
                    logger.info(
                        f"[{account_id}] SELL: no bracket order IDs found for "
                        f"'{matched_strat_name}' — sending SELL without cancel "
                        f"(bracket already cleaned up by SL/TP)"
                    )

        result = place_trade(
            ticker=alert_ticker,
            ibkr_symbol=ibkr_symbol,
            instrument_type=ref_instrument_type,
            action=action,
            quantity=sell_quantity if action == "SELL" else quantity,
            price=price,
            notification_dt=notification_dt,
            sl_val=sl_val,
            tp_val=tp_val,
            sl_tp_mode=tpsl_method or "pct",
            alert_id=row_id,
            alert_name=strategy,
            account=account_id,
            order_type_override=order_type_override or "",
            cancel_order_ids=cancel_ids,
        )

        # Track order IDs for strategy-specific cancellation later
        if result['outcome'] == 'executed' and action == 'BUY':
            order_ids = [result.get('order_id')]
            if result.get('tp_order_id'):
                order_ids.append(result['tp_order_id'])
            if result.get('sl_order_id'):
                order_ids.append(result['sl_order_id'])
            strat_key = matched_strat_name or strategy
            tracker_key = (strat_key, ibkr_symbol, account_id)
            strategy_order_tracker[tracker_key] = order_ids
            logger.info(f"[{account_id}] Tracked orders for {strat_key}/{ibkr_symbol}: {order_ids}")

            # Persist to state file
            import position_state
            position_state.record_open(
                strategy=strat_key,
                ibkr_symbol=ibkr_symbol,
                account=account_id,
                quantity=quantity,
                entry_price=price,
                order_id=result.get('order_id'),
                tp_order_id=result.get('tp_order_id'),
                sl_order_id=result.get('sl_order_id'),
                perm_id=result.get('perm_id'),
                tp_perm_id=result.get('tp_perm_id'),
                sl_perm_id=result.get('sl_perm_id'),
            )

        # Clean up tracker and state on SELL
        if result['outcome'] == 'executed' and action == 'SELL':
            if matched_strat_name:
                tracker_key = (matched_strat_name, ibkr_symbol, account_id)
                if tracker_key in strategy_order_tracker:
                    del strategy_order_tracker[tracker_key]
                import position_state
                try:
                    position_state.record_close(matched_strat_name, ibkr_symbol, account_id, reason="SELL alert")
                    logger.info(f"[STATE] record_close -> {matched_strat_name}/{ibkr_symbol}/{account_id} reason='SELL alert'")
                except Exception as e:
                    logger.error(f"[STATE] record_close EXCEPTION for {matched_strat_name}/{ibkr_symbol}: {e}")

            # Post-execution short-sell guard.
            # The SL bracket can fire DURING place_trade()'s conn.sleep() calls — after all
            # pre-flight checks passed. If that happened, the fill event cleared state and the
            # SELL just created a short (sold into a position that was already being closed).
            # Detect by checking IBKR position immediately after execution.
            # If pos < 0, cover the short with an immediate market BUY.
            try:
                from trade import get_position, place_trade as _place_cover, ensure_connected
                import time as _time
                _time.sleep(1)  # brief settle for IBKR position cache
                post_sell_pos = get_position(ibkr_symbol, account=account_id)
                logger.info(f"[SHORT GUARD] Post-SELL position: {ibkr_symbol} pos={post_sell_pos} on {account_id}")
                if post_sell_pos < 0:
                    logger.error(
                        f"[SHORT GUARD] SHORT DETECTED on {ibkr_symbol} (pos={post_sell_pos}) — "
                        f"SL likely fired during SELL execution. Placing immediate cover BUY."
                    )
                    notify(
                        f"[EMERGENCY] [{account_id}] SHORT on {ibkr_symbol} pos={post_sell_pos}. "
                        f"SL fired during SELL execution. Covering immediately."
                    )
                    cover_result = _place_cover(
                        ticker=alert_ticker,
                        ibkr_symbol=ibkr_symbol,
                        instrument_type=ref_instrument_type,
                        action="BUY",
                        quantity=abs(int(post_sell_pos)),
                        price=price,
                        notification_dt=notification_dt,
                        sl_val=None,
                        tp_val=None,
                        sl_tp_mode="pct",
                        alert_id=row_id,
                        alert_name=f"SHORT_COVER_{strategy}",
                        account=account_id,
                        order_type_override="MKT",
                        cancel_order_ids=[],
                    )
                    logger.info(
                        f"[SHORT GUARD] Cover BUY result: outcome={cover_result.get('outcome')} "
                        f"order_id={cover_result.get('order_id')} reason={cover_result.get('reason')}"
                    )
                    notify(
                        f"[COVERED] [{account_id}] Short on {ibkr_symbol} covered: "
                        f"outcome={cover_result.get('outcome')} order={cover_result.get('order_id')}"
                    )
            except Exception as e:
                logger.error(f"[SHORT GUARD] Post-sell position check failed for {ibkr_symbol}: {e}")

        # Log
        logger.info(
            f"[{result['outcome'].upper()}] account={account_id} "
            f"alert_id={row_id} strategy={strategy} "
            f"action={action} ticker={alert_ticker} ibkr={ibkr_symbol} "
            f"qty={quantity} price=${price} sl={sl_val} tp={tp_val} mode={tpsl_method} "
            f"order_id={result.get('order_id')} reason={result.get('reason')}"
        )

        # CSV
        try:
            import csv as _csv
            import pytz
            est = pytz.timezone('America/New_York')
            trades_file = os.path.join("log", "trades.csv")
            order_sent = datetime.now(est).strftime("%Y-%m-%d %H:%M:%S")
            order_filled = result.get('fill_time', '')
            needs_header = not os.path.exists(trades_file) or os.path.getsize(trades_file) == 0
            try:
                f = open(trades_file, "a", newline="")
            except PermissionError:
                alt_file = os.path.join("log", f"trades_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
                logger.warning(f"trades.csv locked, writing to {alt_file}")
                f = open(alt_file, "a", newline="")
                needs_header = True
            header_row = [
                "order_sent_est", "order_filled_est", "account", "alert_id", "alert_name",
                "outcome", "action", "ticker", "ibkr_symbol", "instrument_type",
                "quantity", "price", "sl", "tp", "sl_tp_mode", "order_id", "reason"
            ]
            with f:
                if not needs_header:
                    try:
                        with open(trades_file, "r") as check:
                            first_line = check.readline().strip()
                            if first_line and not first_line.startswith("order_sent"):
                                needs_header = True
                    except Exception:
                        pass
                writer = _csv.writer(f)
                if needs_header:
                    writer.writerow(header_row)
                writer.writerow([
                    order_sent, order_filled, account_id, row_id, strategy,
                    result['outcome'], action, alert_ticker, ibkr_symbol, ref_instrument_type,
                    quantity, price, sl_val, tp_val, tpsl_method,
                    result.get('order_id'), result.get('reason'),
                ])
        except Exception as e:
            logger.warning(f"Failed to write trades.csv: {e}")

        # Notify
        emoji = {"executed": "[OK]", "rejected": "[X]", "error": "[ERR]"}.get(result['outcome'], "[?]")
        notify(f"{emoji} [{account_id}] {result['outcome'].upper()}: {action} {ibkr_symbol} x{quantity} @${price} | {result['reason']}")

    if not matched_any:
        logger.warning(f"REJECTED: {alert_ticker} not in any account's reference — skipping trade")
        notify(f"[X] {alert_ticker} not in any account — trade skipped")


def _flatten_tickers(reference: dict) -> set:
    """Get all tickers across all accounts (from both tickers and strategies)."""
    all_tickers = set()
    for acfg in reference.get("accounts", {}).values():
        all_tickers.update(acfg.get("tickers", {}).keys())
        for strat in acfg.get("strategies", {}).values():
            all_tickers.update(strat.get("tickers", {}).keys())
    return all_tickers


def _mark_processed(row_id: str):
    """Mark a Supabase alert row as processed."""
    import requests
    try:
        resp = requests.patch(
            f"{SUPABASE_URL}/rest/v1/alerts?id=eq.{row_id}",
            headers={
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
                "Content-Type": "application/json",
            },
            json={"processed": 1},
        )
        if resp.status_code not in (200, 204):
            logger.warning(f"Failed to mark processed: {row_id} status={resp.status_code}")
    except Exception as e:
        logger.warning(f"Failed to mark processed: {row_id} error={e}")


def fetch_and_process_supabase(reference: dict):
    """Poll Supabase for unprocessed alerts and process them."""
    import requests
    try:
        cutoff = bot_start_time_utc or (datetime.now(timezone.utc) - __import__('datetime').timedelta(minutes=SUPABASE_MAX_AGE_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
        resp = requests.get(
            f"{SUPABASE_URL}/rest/v1/alerts?processed=eq.0&time=gte.{cutoff}&order=time.asc",
            headers={
                "apikey": SUPABASE_KEY,
                "Authorization": f"Bearer {SUPABASE_KEY}",
            },
        )
        if resp.status_code != 200:
            logger.error(f"Supabase query failed: status={resp.status_code} body={resp.text[:200]}")
            return

        rows = resp.json()
        if not rows:
            return

        logger.info(f"Found {len(rows)} unprocessed Supabase alerts")
        for row in rows:
            try:
                process_supabase_alert(row, reference)
            except Exception as e:
                logger.exception(f"Error processing Supabase alert {row.get('id')}: {e}")
            finally:
                # Always mark as processed to avoid reprocessing
                _mark_processed(row.get("id", ""))

    except Exception as e:
        logger.exception(f"Error polling Supabase: {e}")


def process_sell_retries(reference: dict):
    """Process queued SELL retries. After delay, either execute SELL or cancel unfilled BUY."""
    from trade import get_position, get_open_orders_for, place_trade, ensure_connected

    if not sell_retry_queue:
        return

    now = time.time()
    still_pending = []

    for item in sell_retry_queue:
        elapsed = now - item["queued_at"]
        if elapsed < SELL_RETRY_DELAY_SECONDS:
            still_pending.append(item)
            continue

        account_id = item["account_id"]
        ibkr_symbol = item["ibkr_symbol"]
        alert_ticker = item["alert_ticker"]
        matched_strat_name = item.get("matched_strat_name")

        logger.info(f"[{account_id}] SELL retry for {ibkr_symbol} after {int(elapsed)}s")

        # Check position_state first — if SL/TP fired while this was queued,
        # the fill event will have already cleared state. No point asking IBKR.
        import position_state as _ps
        if matched_strat_name and not _ps.is_open(matched_strat_name, ibkr_symbol, account_id):
            logger.info(
                f"[{account_id}] SELL retry cancelled — position_state shows '{matched_strat_name}' "
                f"on {ibkr_symbol} is no longer open (SL/TP filled while queued). Discarding retry."
            )
            notify(f"[IGNORED] [{account_id}] SELL retry {ibkr_symbol} discarded — SL/TP already closed position for '{matched_strat_name}'")
            continue  # drop from queue — don't add to still_pending

        current_pos = get_position(ibkr_symbol, account=account_id)

        if current_pos > 0:
            # BUY filled — now execute the SELL
            logger.info(f"[{account_id}] Position found (pos={current_pos}), executing SELL {ibkr_symbol}")
            result = place_trade(
                ticker=alert_ticker,
                ibkr_symbol=ibkr_symbol,
                instrument_type=item["ref_instrument_type"],
                action="SELL",
                quantity=min(item["quantity"], int(current_pos)),
                price=item["price"],
                notification_dt=item["notification_dt"],
                sl_val=item["sl_val"],
                tp_val=item["tp_val"],
                sl_tp_mode=item["tpsl_method"] or "pct",
                alert_id=item["row_id"],
                alert_name=item["strategy"],
                account=account_id,
            )
            emoji = {"executed": "[OK]", "rejected": "[X]", "error": "[ERR]"}.get(result['outcome'], "[?]")
            logger.info(f"[{account_id}] SELL retry result: {result['outcome']} — {result.get('reason')}")
            notify(f"{emoji} [{account_id}] SELL RETRY {ibkr_symbol}: {result['outcome']} | {result.get('reason')}")
        else:
            # BUY never filled — cancel any unfilled BUY orders for this symbol
            logger.warning(f"[{account_id}] Still no position for {ibkr_symbol} after {int(elapsed)}s — canceling unfilled BUY orders")
            try:
                conn = ensure_connected()
                open_orders = get_open_orders_for(ibkr_symbol, account=account_id)
                for t in open_orders:
                    if t.order.action == "BUY":
                        conn.cancelOrder(t.order)
                        logger.info(f"  Canceled unfilled BUY order {t.order.orderId}")
                notify(f"[CLEANUP] [{account_id}] Canceled unfilled BUY for {ibkr_symbol} — SELL retry gave up")
            except Exception as e:
                logger.error(f"Failed to cancel unfilled BUY orders for {ibkr_symbol}: {e}")

    sell_retry_queue.clear()
    sell_retry_queue.extend(still_pending)


def _register_fill_event_handler(conn):
    """Subscribe to IBKR order status events to clear tracker when SL/TP fills."""
    # Reverse index: order_id/perm_id → tracker_key
    _order_id_to_tracker_key = {}

    def _rebuild_reverse_index():
        _order_id_to_tracker_key.clear()
        for tracker_key, order_ids in strategy_order_tracker.items():
            for oid in order_ids:
                _order_id_to_tracker_key[oid] = tracker_key

    def _on_order_status(trade):
        status = trade.orderStatus.status
        if status != 'Filled':
            return

        # Only act on SELL legs (TP or SL) — not on the parent BUY fill
        if trade.order.action != 'SELL':
            return

        order_id = trade.order.orderId
        perm_id = trade.order.permId

        # --- Primary lookup: in-memory reverse index ---
        _rebuild_reverse_index()
        tracker_key = _order_id_to_tracker_key.get(order_id) or _order_id_to_tracker_key.get(perm_id)

        # --- Fallback: scan position_state file ---
        if not tracker_key:
            try:
                import position_state as _ps
                for entry in _ps.get_all_open().values():
                    entry_ids = {
                        entry.get("order_id"), entry.get("tp_order_id"), entry.get("sl_order_id"),
                        entry.get("perm_id"), entry.get("tp_perm_id"), entry.get("sl_perm_id"),
                    } - {None, 0}
                    if order_id in entry_ids or (perm_id and perm_id in entry_ids):
                        tracker_key = (entry["strategy"], entry["ibkr_symbol"], entry["account"])
                        logger.info(
                            f"[FILL EVENT] Resolved tracker via position_state fallback "
                            f"for order={order_id} perm={perm_id} → {tracker_key}"
                        )
                        break
            except Exception as e:
                logger.warning(f"[FILL EVENT] position_state fallback lookup failed: {e}")

        if not tracker_key:
            return

        strategy_name, ibkr_symbol, account_id = tracker_key
        sl_or_tp = "SL" if trade.order.orderType in ("STP", "STP LMT") else "TP"
        logger.info(
            f"[FILL EVENT] {trade.order.action} {ibkr_symbol} filled "
            f"(order={order_id} perm={perm_id}) — {sl_or_tp} for {strategy_name}, clearing tracker"
        )

        if tracker_key in strategy_order_tracker:
            del strategy_order_tracker[tracker_key]

        try:
            import position_state as _ps
            _ps.record_close(strategy_name, ibkr_symbol, account_id, reason=f"{sl_or_tp} filled (perm={perm_id})")
        except Exception as e:
            logger.warning(f"Failed to update position state on fill: {e}")

        notify(f"[FILL] [{account_id}] {sl_or_tp} filled for {strategy_name}/{ibkr_symbol} — position closed automatically")

    conn.orderStatusEvent += _on_order_status
    logger.info("Fill event handler registered — tracker will auto-clear on SL/TP fills")

    # Expose index for external seeding (used after reconciliation on restart)
    global _seed_fill_handler_index
    def _seed_fill_handler_index(index: dict):
        """Seed the reverse index with entries from reconciliation (order_id/perm_id → tracker_key)."""
        for k, v in index.items():
            if k is not None and k != 0:
                _order_id_to_tracker_key[k] = v
        logger.info(f"Fill handler index seeded with {len(index)} entries")

    globals()['_seed_fill_handler_index'] = _seed_fill_handler_index


def run_supabase(ref_path="config/reference.json"):
    """Supabase polling loop. Checks for unprocessed alerts every 15 seconds."""
    if not SUPABASE_URL or not SUPABASE_KEY:
        logger.error("SUPABASE_URL or SUPABASE_KEY not set. Cannot start.")
        return

    reference = load_reference(ref_path)
    if not reference:
        logger.error("Reference file empty or missing. Cannot trade.")
        return

    logger.info(f"AutoTrader starting. Polling Supabase for alerts.")
    accounts = reference.get("accounts", {})
    enabled_accounts = {aid: a for aid, a in accounts.items() if a.get("enabled", True)}
    logger.info(f"Accounts: {len(enabled_accounts)} enabled")
    for aid, acfg in enabled_accounts.items():
        tickers_count = len(acfg.get('tickers', {})); strategies_count = len(acfg.get('strategies', {})); logger.info(f"  {aid}: {tickers_count} tickers, {strategies_count} strategies")

    # Connect to IBKR at startup
    from trade import connect_ibkr, ensure_connected
    try:
        connect_ibkr()
        logger.info("IBKR connection OK")

        # Register fill event handler — clears tracker when SL/TP fills
        _register_fill_event_handler(ensure_connected())

    except ConnectionError as e:
        logger.error(f"IBKR connection failed at startup: {e}")
        logger.error("Bot will NOT start without IBKR. Fix connection and restart.")
        return

    # Reconcile position state with IBKR and seed fill handler reverse index with perm_ids
    # This is critical after a restart: the fill handler's reverse index starts empty.
    # reconcile_with_ibkr now returns {order_id/perm_id → tracker_key} so the fill handler
    # can match SL/TP fills even when pre-restart orderIds differ in the new client session.
    try:
        import position_state
        reconcile_index = position_state.reconcile_with_ibkr(ensure_connected(), enabled_accounts, strategy_order_tracker)
        if reconcile_index:
            _seed_fill_handler_index(reconcile_index)
            logger.info(f"Fill handler reverse index seeded with {len(reconcile_index)} entries from reconciliation")
        position_state.prune_old_closed()
    except Exception as e:
        logger.warning(f"Position state reconciliation error: {e}")

    # Show current positions and open orders per account
    try:
        conn = ensure_connected()
        for account_id in enabled_accounts:
            positions = [p for p in conn.positions() if p.account == account_id]
            acct_trades = [t for t in conn.openTrades() if t.order.account == account_id]
            if positions:
                portfolio = conn.portfolio(account_id)
                portfolio_map = {item.contract.conId: item for item in portfolio}
                logger.info(f"--- [{account_id}] OPEN POSITIONS ({len(positions)}) ---")
                for p in positions:
                    sym = p.contract.localSymbol or p.contract.symbol
                    qty = p.position
                    avg_cost = p.avgCost
                    multiplier = float(p.contract.multiplier) if p.contract.multiplier else 1.0
                    entry_price = avg_cost / multiplier if p.contract.secType == 'FUT' else avg_cost
                    pnl_str = ""
                    pf = portfolio_map.get(p.contract.conId)
                    if pf:
                        mkt_price = pf.marketPrice
                        unrealized = pf.unrealizedPNL
                        cost_basis = entry_price * abs(qty) * multiplier
                        pnl_pct = (unrealized / cost_basis * 100) if cost_basis else 0
                        arrow = "[+]" if unrealized >= 0 else "[-]"
                        pnl_str = f" | now=${mkt_price:.2f} PnL=${unrealized:+,.2f} ({pnl_pct:+.2f}%) {arrow}"
                    logger.info(f"  {sym}: qty={qty} entry=${entry_price:.2f}{pnl_str}")
            else:
                logger.info(f"--- [{account_id}] NO OPEN POSITIONS ---")
            if acct_trades:
                logger.info(f"--- [{account_id}] OPEN ORDERS ({len(acct_trades)}) ---")
                for t in acct_trades:
                    sym = t.contract.localSymbol or t.contract.symbol
                    logger.info(f"  {t.order.action} {sym} x{t.order.totalQuantity} type={t.order.orderType} status={t.orderStatus.status} id={t.order.orderId}")
            else:
                logger.info(f"--- [{account_id}] NO OPEN ORDERS ---")
    except Exception as e:
        logger.warning(f"Could not fetch positions/orders: {e}")

    # Poll loop
    global bot_start_time_utc
    bot_start_time_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    logger.info(f"Bot start time (UTC): {bot_start_time_utc} — ignoring all alerts before this")
    logger.info(f"Supabase polling mode: checking every {SUPABASE_POLL_INTERVAL} seconds (max age: {SUPABASE_MAX_AGE_MINUTES} min)")
    poll_count = 0
    heartbeat_every = max(1, 300 // SUPABASE_POLL_INTERVAL)
    sync_every = max(1, 60 // SUPABASE_POLL_INTERVAL)  # background sync every ~60 seconds

    while True:
        try:
            fetch_and_process_supabase(reference)
            process_sell_retries(reference)

            poll_count += 1

            # Background position sync — runs every ~60s to catch manual closes
            # and missed fill events so position_state stays accurate mid-session
            if poll_count % sync_every == 0:
                try:
                    from trade import ensure_connected
                    force_closed = position_state.background_sync(
                        ensure_connected(), enabled_accounts, strategy_order_tracker
                    )
                    for key in force_closed:
                        logger.warning(f"[SYNC] Position force-closed mid-session: {key}")
                        notify(f"[SYNC] Position closed in IBKR but not by bot alert — state updated: {key}")
                except Exception as e:
                    logger.warning(f"background_sync error: {e}")

            if poll_count % heartbeat_every == 0:
                pending = len(sell_retry_queue)
                logger.info(f"[HEARTBEAT] alive, {poll_count} polls completed (supabase mode){f', {pending} SELL retries pending' if pending else ''}")

            time.sleep(SUPABASE_POLL_INTERVAL)
        except KeyboardInterrupt:
            logger.info("Shutting down...")
            break
        except Exception as e:
            logger.error(f"Supabase poll loop error: {e}")
            time.sleep(5)

def run(email_mode="polling", ref_path="config/reference.json"):
    """Email monitoring loop. Reconnects on failure. Fails loudly if no creds.
    email_mode: 'polling' (check every 15s) or 'idle' (IMAP IDLE push notifications)
    ref_path: path to reference config file
    """
    if not EMAIL_USER or not EMAIL_PASS:
        logger.error("EMAIL_USER or EMAIL_PASS not set. Cannot start.")
        return

    reference = load_reference(ref_path)
    if not reference:
        logger.error("Reference file empty or missing. Cannot trade.")
        return

    logger.info(f"AutoTrader starting. Monitoring {EMAIL_USER} for alerts from {SENDER_EMAIL}")
    accounts = reference.get("accounts", {})
    enabled_accounts = {aid: a for aid, a in accounts.items() if a.get("enabled", True)}
    logger.info(f"Accounts: {len(enabled_accounts)} enabled")
    for aid, acfg in enabled_accounts.items():
        tickers_count = len(acfg.get('tickers', {})); strategies_count = len(acfg.get('strategies', {})); logger.info(f"  {aid}: {tickers_count} tickers, {strategies_count} strategies")

    # Connect to IBKR at startup to fail fast
    from trade import connect_ibkr, ensure_connected
    try:
        connect_ibkr()
        logger.info("IBKR connection OK")
    except ConnectionError as e:
        logger.error(f"IBKR connection failed at startup: {e}")
        logger.error("Bot will NOT start without IBKR. Fix connection and restart.")
        return

    # Show current positions and open orders per account
    try:
        conn = ensure_connected()

        for account_id in enabled_accounts:
            positions = [p for p in conn.positions() if p.account == account_id]
            acct_trades = [t for t in conn.openTrades() if t.order.account == account_id]

            if positions:
                portfolio = conn.portfolio(account_id)
                portfolio_map = {item.contract.conId: item for item in portfolio}

                logger.info(f"--- [{account_id}] OPEN POSITIONS ({len(positions)}) ---")
                for p in positions:
                    sym = p.contract.localSymbol or p.contract.symbol
                    qty = p.position
                    avg_cost = p.avgCost
                    multiplier = float(p.contract.multiplier) if p.contract.multiplier else 1.0
                    entry_price = avg_cost / multiplier if p.contract.secType == 'FUT' else avg_cost

                    pnl_str = ""
                    pf = portfolio_map.get(p.contract.conId)
                    if pf:
                        mkt_price = pf.marketPrice
                        unrealized = pf.unrealizedPNL
                        cost_basis = entry_price * abs(qty) * multiplier
                        pnl_pct = (unrealized / cost_basis * 100) if cost_basis else 0
                        arrow = "[+]" if unrealized >= 0 else "[-]"
                        pnl_str = f" | now=${mkt_price:.2f} PnL=${unrealized:+,.2f} ({pnl_pct:+.2f}%) {arrow}"

                    logger.info(f"  {sym}: qty={qty} entry=${entry_price:.2f}{pnl_str}")
            else:
                logger.info(f"--- [{account_id}] NO OPEN POSITIONS ---")

            if acct_trades:
                logger.info(f"--- [{account_id}] OPEN ORDERS ({len(acct_trades)}) ---")
                for t in acct_trades:
                    sym = t.contract.localSymbol or t.contract.symbol
                    logger.info(f"  {t.order.action} {sym} x{t.order.totalQuantity} type={t.order.orderType} status={t.orderStatus.status} id={t.order.orderId}")
            else:
                logger.info(f"--- [{account_id}] NO OPEN ORDERS ---")
    except Exception as e:
        logger.warning(f"Could not fetch positions/orders: {e}")

    ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    max_retries = 10
    retry_count = 0
    first_connect = True

    while retry_count < max_retries:
        mail = None
        try:
            mail = IMAPClient(EMAIL_HOST, EMAIL_PORT, use_uid=True, ssl=True, ssl_context=ssl_ctx)
            mail.login(EMAIL_USER, EMAIL_PASS)
            mail.select_folder("INBOX")
            logger.info("Connected to email server")
            retry_count = 0  # reset on success

            if first_connect:
                # First startup: flush old unseen emails — only trade on NEW emails
                existing_unseen = mail.search(['UNSEEN', 'FROM', SENDER_EMAIL])
                if existing_unseen:
                    logger.info(f"Skipping {len(existing_unseen)} pre-existing unseen emails (arrived before bot started)")
                    mail.add_flags(existing_unseen, [b'\\Seen'])
                    logger.info("Marked pre-existing emails as seen")
                first_connect = False
            else:
                # Reconnect after sleep/disconnect: process any missed emails
                logger.info("Reconnected — checking for emails missed during downtime")
                fetch_and_process(mail, reference)

            logger.info(f"Email mode: {email_mode}")
            poll_count = 0

            while True:
                try:
                    if email_mode == "idle":
                        # IDLE mode: wait for Gmail push notification
                        mail.idle()
                        mail.idle_check(timeout=IDLE_TIMEOUT)
                        mail.idle_done()

                    # Check for unseen emails
                    fetch_and_process(mail, reference)

                    # Keepalive: send NOOP to prevent Gmail from dropping connection
                    mail.noop()

                    poll_count += 1
                    # Heartbeat every 5 minutes
                    interval = IDLE_TIMEOUT if email_mode == "idle" else 15
                    heartbeat_every = max(1, 300 // interval)
                    if poll_count % heartbeat_every == 0:
                        logger.info(f"[HEARTBEAT] alive, {poll_count} cycles completed ({email_mode} mode)")

                    if email_mode == "polling":
                        time.sleep(15)

                except Exception as e:
                    logger.error(f"Poll loop error: {e}")
                    time.sleep(5)
                    break  # reconnect

        except Exception as e:
            retry_count += 1
            logger.error(f"Email connection error (attempt {retry_count}/{max_retries}): {e}")
            if "authentication" in str(e).lower():
                logger.error("Auth failed — check EMAIL_USER and EMAIL_PASS (Gmail app password)")
                if retry_count >= 3:
                    logger.error("Too many auth failures, stopping.")
                    break
        finally:
            if mail:
                try:
                    mail.logout()
                except Exception:
                    pass

        wait = min(30, 5 * retry_count)
        logger.info(f"Reconnecting in {wait}s...")
        time.sleep(wait)

    logger.error("Max retries exceeded. Bot stopped.")


if __name__ == "__main__":
    import sys
    os.makedirs('log', exist_ok=True)
    os.makedirs('config', exist_ok=True)
    logger.info("=== AutoTrader Starting ===")
    logger.info(f"Python: {sys.version}")
    logger.info(f"Args: {sys.argv}")
    logger.info(f"Working dir: {os.getcwd()}")

    # Reference file: reference.json (default) or --multi for reference_multi.json
    ref_file = "config/reference_multi.json" if ('--multi' in sys.argv or '-multi' in sys.argv) else "config/reference.json"

    supabase_mode = '--supabase' in sys.argv or '-supabase' in sys.argv

    if supabase_mode:
        # Supabase mode: poll Supabase for alerts
        logger.info("MODE: Supabase (--supabase flag detected)")
        logger.info(f"SUPABASE_URL: {'SET (' + SUPABASE_URL[:30] + '...)' if SUPABASE_URL else 'NOT SET'}")
        logger.info(f"SUPABASE_KEY: {'SET (' + SUPABASE_KEY[:10] + '...)' if SUPABASE_KEY else 'NOT SET'}")
        if not SUPABASE_URL or not SUPABASE_KEY:
            logger.error("FATAL: --supabase flag used but SUPABASE_URL or SUPABASE_KEY not set in .env")
            logger.error("Add SUPABASE_URL and SUPABASE_KEY to your .env file and restart.")
            sys.exit(1)
        run_supabase(ref_path=ref_file)
    else:
        # Email mode: polling (default) or --idle
        logger.info("MODE: Email (no --supabase flag)")
        mode = "idle" if '--idle' in sys.argv else "polling"
        run(email_mode=mode, ref_path=ref_file)