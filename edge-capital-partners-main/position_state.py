"""
AutoTrader - position_state.py
Persistent position state manager. Tracks which strategies have open positions,
survives restarts, and reconciles with IBKR on startup.

State file: log/position_state.json
"""

import json
import os
import logging
from datetime import datetime, timezone

logger = logging.getLogger('position_state')

STATE_FILE = os.path.join("log", "position_state.json")


def _load() -> dict:
    """Load state from disk. Validates and auto-repairs corrupted structure."""
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r") as f:
            raw = json.load(f)

        # Validate and repair: every top-level value must have 'status'.
        # If a value is a dict without 'status', it's a corrupted account-keyed
        # entry containing nested strategy entries — flatten it.
        repaired = False
        flat = {}
        for k, v in raw.items():
            if not isinstance(v, dict):
                continue
            if 'status' in v:
                flat[k] = v
            else:
                # Corrupted nested structure — recover strategy entries
                for sk, sv in v.items():
                    if isinstance(sv, dict) and 'status' in sv and sk not in flat:
                        flat[sk] = sv
                        repaired = True
                        logger.warning(
                            f"position_state: repaired corrupted nested entry: {sk}"
                        )

        if repaired:
            _save(flat)
            logger.warning("position_state: structure was corrupted — repaired and saved")

        return flat
    except Exception as e:
        logger.warning(f"Failed to load position state: {e}")
        return {}


def _save(state: dict):
    """Save state to disk atomically. Validates structure before writing."""
    # Safety check: only write if all values are strategy entry dicts with 'status'
    for k, v in state.items():
        if not isinstance(v, dict) or 'status' not in v:
            logger.error(
                f"position_state: _save() rejected — key '{k}' has invalid structure "
                f"(missing 'status'). This would corrupt the file. Write aborted."
            )
            return
    try:
        os.makedirs(os.path.dirname(STATE_FILE) if os.path.dirname(STATE_FILE) else '.', exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        logger.warning(f"Failed to save position state: {e}")


def _make_key(strategy: str, ibkr_symbol: str, account: str) -> str:
    return f"{strategy}|{ibkr_symbol}|{account}"


def record_open(
    strategy: str,
    ibkr_symbol: str,
    account: str,
    quantity: int,
    entry_price: float,
    order_id: int = None,
    tp_order_id: int = None,
    sl_order_id: int = None,
    perm_id: int = None,
    tp_perm_id: int = None,
    sl_perm_id: int = None,
):
    """Record a new open position."""
    state = _load()
    key = _make_key(strategy, ibkr_symbol, account)
    state[key] = {
        "strategy": strategy,
        "ibkr_symbol": ibkr_symbol,
        "account": account,
        "quantity": quantity,
        "entry_price": entry_price,
        "entry_time": datetime.now(timezone.utc).isoformat(),
        "order_id": order_id,
        "tp_order_id": tp_order_id,
        "sl_order_id": sl_order_id,
        "perm_id": perm_id,
        "tp_perm_id": tp_perm_id,
        "sl_perm_id": sl_perm_id,
        "status": "open",
    }
    _save(state)
    logger.info(f"Position state: OPEN {strategy}/{ibkr_symbol} on {account} qty={quantity} @{entry_price} order={order_id} perm={perm_id}")


def record_close(strategy: str, ibkr_symbol: str, account: str, reason: str = ""):
    """Mark a position as closed."""
    state = _load()
    key = _make_key(strategy, ibkr_symbol, account)
    if key in state:
        state[key]["status"] = "closed"
        state[key]["close_time"] = datetime.now(timezone.utc).isoformat()
        state[key]["close_reason"] = reason
        _save(state)
        logger.info(f"Position state: CLOSED {strategy}/{ibkr_symbol} on {account} reason={reason}")
    else:
        logger.warning(f"Position state: tried to close {key} but no open entry found")


def is_open(strategy: str, ibkr_symbol: str, account: str) -> bool:
    """Check if a position is recorded as open."""
    state = _load()
    key = _make_key(strategy, ibkr_symbol, account)
    entry = state.get(key)
    return entry is not None and entry.get("status") == "open"


def get_open_entry(strategy: str, ibkr_symbol: str, account: str) -> dict:
    """Get the open position entry, or empty dict."""
    state = _load()
    key = _make_key(strategy, ibkr_symbol, account)
    entry = state.get(key, {})
    if entry.get("status") == "open":
        return entry
    return {}


def get_order_ids(strategy: str, ibkr_symbol: str, account: str) -> list:
    """Get all order IDs (parent + TP + SL) for an open position."""
    entry = get_open_entry(strategy, ibkr_symbol, account)
    if not entry:
        return []
    ids = []
    for field in ("order_id", "tp_order_id", "sl_order_id"):
        val = entry.get(field)
        if val is not None:
            ids.append(val)
    return ids


def get_perm_ids(strategy: str, ibkr_symbol: str, account: str) -> list:
    """Get all permanent IDs for an open position."""
    entry = get_open_entry(strategy, ibkr_symbol, account)
    if not entry:
        return []
    ids = []
    for field in ("perm_id", "tp_perm_id", "sl_perm_id"):
        val = entry.get(field)
        if val is not None:
            ids.append(val)
    return ids


def get_all_open() -> dict:
    """Get all open positions."""
    state = _load()
    return {k: v for k, v in state.items() if v.get("status") == "open"}


def are_bracket_orders_live(strategy: str, ibkr_symbol: str, account: str, conn) -> str:
    """Check whether the TP or SL bracket orders for this strategy are still open in IBKR.

    Returns one of three string values:

    "live"     → at least one bracket leg (TP or SL) is still active in IBKR.
                 Position is still open and managed by the bracket. Proceed with SELL.

    "closed"   → bracket legs are gone AND IBKR position is also gone (pos=0).
                 SL/TP fired and fully settled. Block SELL, clear state.

    "unknown"  → bracket legs are gone BUT IBKR still shows a position for this symbol.
                 Two possible causes:
                 (a) brackets not yet visible in openTrades() (timing lag after placement), or
                 (b) SL/TP fired on the strategy's contract but a separate manual/other-
                     strategy contract remains on the same symbol.
                 Either way: do NOT clear state. Allow SELL to proceed so the strategy
                 can close its own contract. The sell quantity comes from position_state
                 (qty=1) so it will only close one contract regardless of total IBKR pos.

    Callers should check: if "live" or "unknown" → allow SELL.
                          if "closed" → block SELL, clear state.

    Fallback on error: returns "live" (safe default — don't block a valid SELL).
    """
    entry = get_open_entry(strategy, ibkr_symbol, account)
    if not entry:
        return "closed"  # not open per state file — no need to check IBKR

    tp_order_id  = entry.get("tp_order_id")
    sl_order_id  = entry.get("sl_order_id")
    tp_perm_id   = entry.get("tp_perm_id")
    sl_perm_id   = entry.get("sl_perm_id")

    # If no bracket order IDs were recorded (e.g. simple MKT BUY with no TP/SL),
    # we can't check IBKR brackets — return "live" to allow SELL to proceed.
    if not any([tp_order_id, sl_order_id, tp_perm_id, sl_perm_id]):
        return "live"

    bracket_ids   = {id for id in [tp_order_id, sl_order_id] if id is not None}
    bracket_perms = {id for id in [tp_perm_id, sl_perm_id] if id is not None and id != 0}

    try:
        # Force a live refresh from IBKR rather than using ib_insync's cached openTrades().
        # openTrades() returns stale data when a fill notification arrived at IBKR but
        # hasn't been processed by ib_insync yet (it only processes during conn.sleep()).
        # reqAllOpenOrders() + conn.sleep(1) forces ib_insync to pull fresh order state
        # from IBKR, ensuring the Filled status is visible before we decide.
        conn.reqAllOpenOrders()
        import time
        time.sleep(1)
        open_trades = conn.openTrades()

        for t in open_trades:
            if t.contract.symbol != ibkr_symbol:
                continue
            if t.order.account != account:
                continue
            if t.order.orderId in bracket_ids or t.order.permId in bracket_perms:
                status = t.orderStatus.status

                if status == "Filled":
                    # Definitive proof the position was already closed by SL/TP.
                    import logging
                    logging.getLogger('position_state').info(
                        f"are_bracket_orders_live: bracket {t.order.orderId} "
                        f"status='Filled' — position already closed by SL/TP, blocking SELL"
                    )
                    return "closed"

                if status in ("Cancelled", "ApiCancelled", "Inactive"):
                    import logging
                    logging.getLogger('position_state').info(
                        f"are_bracket_orders_live: bracket {t.order.orderId} "
                        f"status='{status}' — skipping, will check position"
                    )
                    continue

                # Active status (Submitted, PreSubmitted, PendingSubmit, etc.)
                return "live"

        # No bracket orders found or all cancelled — check IBKR position.
        import time
        conn.reqPositions()
        time.sleep(1)
        ibkr_pos = 0.0
        for pos in conn.positions():
            if pos.account == account and pos.contract.symbol == ibkr_symbol:
                ibkr_pos = float(pos.position)
                break

        if ibkr_pos <= 0:
            return "closed"
        else:
            import logging
            logging.getLogger('position_state').info(
                f"are_bracket_orders_live: brackets gone for {strategy}/{ibkr_symbol} "
                f"but IBKR still shows pos={ibkr_pos} — returning 'unknown' (allow SELL)"
            )
            return "unknown"

    except Exception as e:
        import logging
        logging.getLogger('position_state').warning(
            f"are_bracket_orders_live: IBKR check failed for {strategy}/{ibkr_symbol}: {e} "
            f"— returning 'live' (safe default)"
        )
        return "live"  # safe default — don't block a SELL if we can't confirm


def close_by_order_id(order_id: int, reason: str = "") -> bool:
    """Close a position that has this order_id (parent, TP, or SL). Returns True if found."""
    state = _load()
    for key, entry in state.items():
        if entry.get("status") != "open":
            continue
        if order_id in (entry.get("order_id"), entry.get("tp_order_id"), entry.get("sl_order_id")):
            entry["status"] = "closed"
            entry["close_time"] = datetime.now(timezone.utc).isoformat()
            entry["close_reason"] = reason
            _save(state)
            logger.info(f"Position state: CLOSED {key} via order_id={order_id} reason={reason}")
            return True
    return False


def close_by_perm_id(perm_id: int, reason: str = "") -> bool:
    """Close a position that has this perm_id (parent, TP, or SL). Returns True if found."""
    state = _load()
    for key, entry in state.items():
        if entry.get("status") != "open":
            continue
        if perm_id in (entry.get("perm_id"), entry.get("tp_perm_id"), entry.get("sl_perm_id")):
            entry["status"] = "closed"
            entry["close_time"] = datetime.now(timezone.utc).isoformat()
            entry["close_reason"] = reason
            _save(state)
            logger.info(f"Position state: CLOSED {key} via perm_id={perm_id} reason={reason}")
            return True
    return False


def reconcile_with_ibkr(conn, enabled_accounts: dict, strategy_order_tracker: dict) -> dict:
    """
    On startup, reconcile state file with live IBKR positions.

    For each state=open entry:
      - IBKR has position AND bracket orders still live → reload into tracker (fully managed)
      - IBKR has position BUT bracket orders are gone → treat as closed (SL/TP fired offline,
        then position may have been re-opened manually). Mark state closed so the BUY gate
        unlocks and fresh entries can be taken. Log a WARNING so you know to check manually.
      - IBKR has no position at all → SL/TP closed it while offline. Mark state closed.

    Returns {order_id/perm_id → tracker_key} for the fill handler's reverse index.
    """
    state = _load()
    open_entries = {k: v for k, v in state.items() if v.get("status") == "open"}

    if not open_entries:
        logger.info("Position state: no open entries to reconcile")
        return {}

    # Fetch live IBKR positions
    try:
        conn.reqPositions()
        import time
        time.sleep(1)
        ibkr_positions = {}
        for pos in conn.positions():
            if pos.account in enabled_accounts:
                key = (pos.contract.symbol, pos.account)
                ibkr_positions[key] = float(pos.position)
    except Exception as e:
        logger.warning(f"Position state: reconciliation failed — could not fetch IBKR positions: {e}")
        return {}

    # Fetch live IBKR open orders (for bracket liveness check)
    # Only include genuinely active orders — ib_insync keeps filled/cancelled orders
    # in openTrades() for minutes after execution, which would give false "live" results.
    ACTIVE_STATUSES = {"PendingSubmit", "PreSubmitted", "Submitted", "PendingCancel", "PartiallyFilled"}
    try:
        open_trades = conn.openTrades()
    except Exception as e:
        logger.warning(f"Position state: could not fetch open orders for bracket check: {e}")
        open_trades = []

    # Build sets of only ACTIVE order IDs and perm IDs
    open_order_ids = {t.order.orderId for t in open_trades if t.orderStatus.status in ACTIVE_STATUSES}
    open_perm_ids  = {t.order.permId  for t in open_trades if t.order.permId and t.orderStatus.status in ACTIVE_STATUSES}

    reconciled   = 0
    stale_closed = 0
    orphaned     = 0
    reverse_index = {}

    for state_key, entry in open_entries.items():
        ibkr_symbol = entry.get("ibkr_symbol", "")
        account     = entry.get("account", "")
        strategy    = entry.get("strategy", "")
        ibkr_key    = (ibkr_symbol, account)
        ibkr_pos    = ibkr_positions.get(ibkr_key, 0)

        if ibkr_pos > 0:
            # IBKR shows a position — now check if our bracket orders are still live.
            tp_order_id  = entry.get("tp_order_id")
            sl_order_id  = entry.get("sl_order_id")
            tp_perm_id   = entry.get("tp_perm_id")
            sl_perm_id   = entry.get("sl_perm_id")

            has_bracket_ids = any([tp_order_id, sl_order_id, tp_perm_id, sl_perm_id])

            if has_bracket_ids:
                bracket_live = (
                    (tp_order_id  and tp_order_id  in open_order_ids) or
                    (sl_order_id  and sl_order_id  in open_order_ids) or
                    (tp_perm_id   and tp_perm_id   in open_perm_ids)  or
                    (sl_perm_id   and sl_perm_id   in open_perm_ids)
                )
            else:
                # No bracket IDs recorded (simple MKT buy, no TP/SL) — assume still managed
                bracket_live = True

            if bracket_live:
                # Fully confirmed — reload into tracker and seed reverse index
                tracker_key = (strategy, ibkr_symbol, account)
                order_ids = []
                for field in ("order_id", "tp_order_id", "sl_order_id"):
                    val = entry.get(field)
                    if val is not None:
                        order_ids.append(val)
                        reverse_index[val] = tracker_key
                for field in ("perm_id", "tp_perm_id", "sl_perm_id"):
                    val = entry.get(field)
                    if val is not None and val != 0:
                        reverse_index[val] = tracker_key
                strategy_order_tracker[tracker_key] = order_ids
                logger.info(
                    f"Position state: RECONCILED {strategy}/{ibkr_symbol} on {account} "
                    f"— position confirmed (pos={ibkr_pos}), brackets live, tracker reloaded"
                )
                reconciled += 1
            else:
                # IBKR has a position but OUR bracket orders are gone.
                # This means the bot's bracket closed the strategy position, then you (or
                # another system) manually opened a new one. The current IBKR position is
                # NOT ours to manage — mark state closed so the BUY gate unlocks.
                entry["status"] = "closed"
                entry["close_time"] = datetime.now(timezone.utc).isoformat()
                entry["close_reason"] = "SL/TP closed position (bracket orders gone at reconciliation)"
                logger.warning(
                    f"Position state: ORPHANED {strategy}/{ibkr_symbol} on {account} "
                    f"— IBKR shows qty={ibkr_pos} but bracket orders (tp={tp_order_id}/sl={sl_order_id}) "
                    f"are no longer in IBKR open orders. SL/TP likely fired while offline. "
                    f"State marked closed — bot will not manage this position. "
                    f"Check IBKR manually: is this a new manual position or a leftover?"
                )
                orphaned += 1
        else:
            # No IBKR position at all — SL/TP fired while offline
            entry["status"] = "closed"
            entry["close_time"] = datetime.now(timezone.utc).isoformat()
            entry["close_reason"] = "SL/TP filled while offline (reconciliation)"
            logger.warning(
                f"Position state: STALE CLOSED {strategy}/{ibkr_symbol} on {account} "
                f"— IBKR has no position, marking closed"
            )
            stale_closed += 1

    _save(state)
    logger.info(
        f"Position state reconciliation: {reconciled} confirmed, "
        f"{stale_closed} stale-closed, {orphaned} orphaned (bracket gone, position may be manual)"
    )
    return reverse_index


def background_sync(conn, enabled_accounts: dict, strategy_order_tracker: dict) -> list:
    """
    Periodic mid-session sync — call every ~60 seconds from the main polling loop.
    Compares every open entry in position_state against live IBKR positions and
    active bracket orders. Closes stale entries (manual closes, missed fill events).

    Returns list of strategy keys that were force-closed so the caller can log/notify.
    """
    state = _load()
    open_entries = {k: v for k, v in state.items() if v.get("status") == "open"}
    if not open_entries:
        return []

    # Fetch live IBKR positions
    try:
        conn.reqPositions()
        import time
        time.sleep(1)
        ibkr_positions = {}
        for pos in conn.positions():
            if pos.account in enabled_accounts:
                ibkr_positions[(pos.contract.symbol, pos.account)] = float(pos.position)
    except Exception as e:
        logger.warning(f"background_sync: could not fetch IBKR positions: {e}")
        return []

    # Fetch active orders (status-filtered)
    ACTIVE_STATUSES = {"PendingSubmit", "PreSubmitted", "Submitted", "PendingCancel", "PartiallyFilled"}
    try:
        conn.reqAllOpenOrders()
        time.sleep(1)
        open_trades = conn.openTrades()
        active_order_ids  = {t.order.orderId for t in open_trades if t.orderStatus.status in ACTIVE_STATUSES}
        active_perm_ids   = {t.order.permId  for t in open_trades if t.orderStatus.status in ACTIVE_STATUSES and t.order.permId}
    except Exception as e:
        logger.warning(f"background_sync: could not fetch open orders: {e}")
        return []

    force_closed = []
    dirty = False

    for state_key, entry in open_entries.items():
        symbol  = entry.get("ibkr_symbol", "")
        account = entry.get("account", "")
        strategy = entry.get("strategy", "")
        ibkr_pos = ibkr_positions.get((symbol, account), 0)

        if ibkr_pos <= 0:
            # Position gone — manually closed or missed fill event
            entry["status"] = "closed"
            entry["close_time"] = __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc).isoformat()
            entry["close_reason"] = "position gone from IBKR (manual close or missed fill event)"
            # Clear in-memory tracker
            tracker_key = (strategy, symbol, account)
            if tracker_key in strategy_order_tracker:
                del strategy_order_tracker[tracker_key]
            force_closed.append(state_key)
            dirty = True
            logger.warning(
                f"[SYNC] Force-closed stale entry: {strategy}/{symbol}/{account} "
                f"— IBKR pos=0, position was manually closed or fill event was missed"
            )
        else:
            # Position exists — check if brackets are still active
            tp_id  = entry.get("tp_order_id")
            sl_id  = entry.get("sl_order_id")
            tp_perm = entry.get("tp_perm_id")
            sl_perm = entry.get("sl_perm_id")
            has_brackets = any([tp_id, sl_id, tp_perm, sl_perm])

            if has_brackets:
                bracket_active = (
                    (tp_id  and tp_id  in active_order_ids) or
                    (sl_id  and sl_id  in active_order_ids) or
                    (tp_perm and tp_perm in active_perm_ids and tp_perm != 0) or
                    (sl_perm and sl_perm in active_perm_ids and sl_perm != 0)
                )
                if not bracket_active:
                    logger.info(
                        f"[SYNC] {strategy}/{symbol}/{account}: position live (pos={ibkr_pos}) "
                        f"but bracket orders inactive — may be orphaned. Leaving open for now."
                    )

    if dirty:
        _save(state)

    return force_closed
    """Remove closed entries older than N days."""
    state = _load()
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    pruned = 0
    keys_to_remove = []
    for key, entry in state.items():
        if entry.get("status") == "closed":
            close_time = entry.get("close_time", "")
            if close_time and close_time < cutoff:
                keys_to_remove.append(key)
                pruned += 1
    for key in keys_to_remove:
        del state[key]
    if pruned:
        _save(state)
        logger.info(f"Position state: pruned {pruned} closed entries older than {days} days")
