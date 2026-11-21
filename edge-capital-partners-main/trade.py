

"""
AutoTrader - trade.py
Lean IBKR order execution. No demo mode, no mock objects.
IBKR positions are the single source of truth.
"""

import asyncio
import os
import logging
import time as time_lib
from datetime import datetime, time
from typing import Optional, Tuple
from dotenv import load_dotenv
from ib_insync import *
import pytz

load_dotenv()

logger = logging.getLogger('trade')

# --- Config ---
IB_API_HOST = os.getenv("IB_API_HOST", "127.0.0.1")
IB_API_PORT = int(os.getenv("IB_API_PORT", "4001"))
IBKR_ACCOUNT = os.getenv("IBKR_ACCOUNT", "")

EDT = pytz.timezone('America/Toronto')

ib: Optional[IB] = None


# =============================================================
# IBKR Connection — fail loudly, no fallback to mock
# =============================================================

def connect_ibkr(max_attempts: int = 5) -> IB:
    global ib
    if ib and ib.isConnected():
        return ib

    ib = IB()
    for cid in range(max_attempts):
        try:
            ib.connect(IB_API_HOST, IB_API_PORT, clientId=cid)
            logger.info(f"Connected to IBKR {IB_API_HOST}:{IB_API_PORT} clientId={cid}")
            _record_api_success()
            return ib
        except (asyncio.TimeoutError, ConnectionRefusedError) as e:
            logger.warning(f"IBKR connect attempt {cid} failed: {e}")
            time_lib.sleep(2)
        except Exception as e:
            logger.error(f"IBKR connect attempt {cid} error: {e}")
            time_lib.sleep(2)

    raise ConnectionError(f"Cannot connect to IBKR after {max_attempts} attempts")


# Track last successful IBKR API response to detect TWS maintenance hangs.
# During TWS maintenance, TCP stays up but requests go unanswered — ib.isConnected()
# returns True but conn.sleep() blocks forever. We treat silence >90s as maintenance.
_last_api_success: float = 0.0
_API_SILENCE_TIMEOUT: int = 90  # seconds before treating IBKR as unresponsive


def _record_api_success():
    """Call after any successful IBKR API response."""
    global _last_api_success
    _last_api_success = time_lib.time()


def _ibkr_is_responsive() -> bool:
    """Return False if IBKR has been silent for too long (maintenance window)."""
    if _last_api_success == 0:
        return True  # haven't tracked yet — assume ok
    return (time_lib.time() - _last_api_success) < _API_SILENCE_TIMEOUT


def safe_sleep(conn: IB, seconds: float):
    """Run ib_insync event loop for `seconds`, but abort if IBKR appears unresponsive.
    Replaces conn.sleep() throughout place_trade to prevent indefinite hangs during
    TWS maintenance windows when TCP stays up but requests go unanswered.
    """
    if not _ibkr_is_responsive():
        logger.warning(f"safe_sleep: IBKR unresponsive for >{_API_SILENCE_TIMEOUT}s — skipping conn.sleep({seconds})")
        return
    conn.sleep(seconds)
    _record_api_success()


def ensure_connected() -> IB:
    global ib
    if ib and ib.isConnected() and _ibkr_is_responsive():
        return ib
    if ib and ib.isConnected() and not _ibkr_is_responsive():
        logger.warning("ensure_connected: IBKR TCP connected but unresponsive — forcing reconnect")
        try:
            ib.disconnect()
        except Exception:
            pass
        ib = None
    return connect_ibkr()


# =============================================================
# Position queries — IBKR is the truth
# =============================================================

def get_position(ticker: str, account: str = "", retries: int = 1) -> float:
    """Current position size from IBKR for a specific account. Returns 0 if none.
    retries: number of attempts (use 3 for SELL path where SL may have just fired)
    """
    acct = account or IBKR_ACCOUNT
    for attempt in range(retries):
        try:
            conn = ensure_connected()
            # Force a live refresh — conn.positions() uses a stale cache after reconnects
            conn.reqPositions()
            safe_sleep(conn, 2 if retries > 1 else 1)
            for pos in conn.positions():
                # Only check the specific account — skip others to avoid errors from unapproved accounts
                if pos.account != acct:
                    if pos.contract.symbol == ticker:
                        logger.warning(f"Position for {ticker} found on account {pos.account} but querying {acct} — skipping (wrong account or unapproved)")
                    continue
                if pos.contract.symbol == ticker:
                    return float(pos.position)
        except Exception as e:
            logger.error(f"Error fetching position for {ticker} on {acct} (attempt {attempt + 1}/{retries}): {e}")
        if attempt < retries - 1:
            logger.info(f"Position check retry {attempt + 2}/{retries} for {ticker} on {acct}...")
    return 0.0


def get_open_orders_for(ticker: str, account: str = "") -> list:
    """Return genuinely active (non-filled, non-cancelled) orders for this ticker on a specific account.

    ib_insync's openTrades() includes filled and cancelled orders until they are cleared
    from the internal cache — sometimes minutes after execution. Filtering by status
    ensures we only return orders that are actually pending/working in IBKR.
    """
    ACTIVE_STATUSES = {
        "PendingSubmit", "PreSubmitted", "Submitted",
        "PendingCancel", "PartiallyFilled"
    }
    acct = account or IBKR_ACCOUNT
    try:
        conn = ensure_connected()
        return [
            t for t in conn.openTrades()
            if t.contract.symbol == ticker
            and t.order.account == acct
            and t.orderStatus.status in ACTIVE_STATUSES
        ]
    except Exception as e:
        logger.error(f"Error fetching open orders for {ticker} on {acct}: {e}")
        return []


# =============================================================
# Contract builders
# =============================================================

FUTURES_EXCHANGE = {
    "MNQ": "CME", "NQ": "CME",
    "MES": "CME", "ES": "CME",
    "MYM": "CBOT", "YM": "CBOT",
    "M2K": "CME",
    "GC": "COMEX", "MGC": "COMEX",
    "CL": "NYMEX", "MCL": "NYMEX",
}

# Load expiry buffer config (days before expiry to skip to next contract)
import json as _json
_EXPIRY_BUFFER = {}
try:
    with open("config/expiry_buffer.json", "r") as _f:
        _EXPIRY_BUFFER = _json.load(_f)
    logger.info(f"Loaded expiry buffer config: {len(_EXPIRY_BUFFER)} symbols")
except FileNotFoundError:
    logger.warning("config/expiry_buffer.json not found — using 3-day default for all symbols")
except Exception as _e:
    logger.warning(f"Error loading expiry_buffer.json: {_e} — using 3-day default")

# Load tick size config (minimum price increments per symbol)
_TICK_SIZE = {}
try:
    with open("config/tick_size.json", "r") as _f:
        _TICK_SIZE = _json.load(_f)
    logger.info(f"Loaded tick size config: {len(_TICK_SIZE)} symbols")
except FileNotFoundError:
    logger.warning("config/tick_size.json not found — using 0.01 default for all symbols")
except Exception as _e:
    logger.warning(f"Error loading tick_size.json: {_e} — using 0.01 default")


def round_to_tick(price: float, ibkr_symbol: str) -> float:
    """Round price to the nearest valid tick increment for the given symbol."""
    tick = _TICK_SIZE.get(ibkr_symbol, _TICK_SIZE.get("default", 0.01))
    if tick <= 0:
        return round(price, 2)
    import math
    rounded = round(math.floor(price / tick) * tick, 10)  # floor to nearest tick
    # Use number of decimals from tick size for clean formatting
    decimals = len(str(tick).rstrip('0').split('.')[-1]) if '.' in str(tick) else 0
    return round(rounded, decimals)


def build_contract(ibkr_symbol: str, instrument_type: str) -> Contract:
    if instrument_type == "FUT":
        exchange = FUTURES_EXCHANGE.get(ibkr_symbol, "CME")
        buffer_days = _EXPIRY_BUFFER.get(ibkr_symbol, _EXPIRY_BUFFER.get("default", 3))

        # Retry up to 3 times — IBKR connectivity can flap
        for attempt in range(3):
            try:
                conn = ensure_connected()
                seed = Future(symbol=ibkr_symbol, exchange=exchange, currency="USD")
                details = conn.reqContractDetails(seed)

                if details:
                    from datetime import datetime as _dt, timedelta as _td

                    now = _dt.utcnow()
                    min_expiry_date = now + _td(days=buffer_days)

                    candidates = []
                    for d in details:
                        ltd = d.contract.lastTradeDateOrContractMonth
                        try:
                            if len(ltd) >= 8:
                                exp_date = _dt.strptime(ltd[:8], "%Y%m%d")
                            else:
                                exp_date = _dt.strptime(ltd[:6], "%Y%m")
                        except ValueError:
                            continue

                        if exp_date >= min_expiry_date:
                            candidates.append((ltd, exp_date, d.contract))

                    if candidates:
                        candidates.sort(key=lambda x: x[1])
                        front = candidates[0][2]
                        conn.qualifyContracts(front)
                        logger.info(
                            f"Futures front-month: {front.localSymbol} exp={front.lastTradeDateOrContractMonth} conId={front.conId} (buffer={buffer_days}d, skipped before {min_expiry_date.strftime('%Y-%m-%d')})")
                        return front
                    else:
                        logger.warning(f"No contracts with >{buffer_days} days to expiry for {ibkr_symbol}")
                        return None

                logger.warning(f"reqContractDetails empty for {ibkr_symbol} (attempt {attempt + 1}/3)")
            except Exception as e:
                logger.warning(f"reqContractDetails failed for {ibkr_symbol} (attempt {attempt + 1}/3): {e}")

            if attempt < 2:
                time_lib.sleep(3)

        logger.error(f"Failed to resolve futures contract for {ibkr_symbol} after 3 attempts — skipping trade")
        return None
    else:
        return Stock(ibkr_symbol, exchange="SMART", currency="USD")


# =============================================================
# SL/TP price math
# =============================================================

def calc_sl_tp_prices(
        price: float,
        sl_val: Optional[float],
        tp_val: Optional[float],
        sl_tp_mode: str,  # "pct" or "pts"
        ibkr_symbol: str = "",
) -> Tuple[Optional[float], Optional[float]]:
    """
    pct: sl_val=3 → 3% below, tp_val=5 → 5% above
    pts: sl_val=2 → $2 below,  tp_val=4 → $4 above
    Rounds to valid tick size for the symbol.
    """
    sl_price, tp_price = None, None

    if sl_val and sl_val > 0:
        if sl_tp_mode == "pts":
            sl_price = round(price - sl_val, 2)
        else:
            sl_price = round(price * (1 - sl_val / 100), 2)
        if ibkr_symbol:
            sl_price = round_to_tick(sl_price, ibkr_symbol)

    if tp_val and tp_val > 0:
        if sl_tp_mode == "pts":
            tp_price = round(price + tp_val, 2)
        else:
            tp_price = round(price * (1 + tp_val / 100), 2)
        if ibkr_symbol:
            tp_price = round_to_tick(tp_price, ibkr_symbol)

    return sl_price, tp_price


# =============================================================
# Order type by instrument + time
# =============================================================

def pick_order_type(notification_dt: datetime, instrument_type: str) -> str:
    """
    Selects the best order type based on instrument type and time of day.

    Equities (STK):
      - RTH  (09:30–15:59 ET): MIDPRICE  — IBKR algo posts at bid/ask mid, fills quickly
      - Outside RTH:           LMT       — MIDPRICE not available pre/after market

    Futures (FUT):
      - RTH  (09:30–16:00 ET): MIDPRICE  — liquid hours, mid fills quickly, less slippage than MKT
      - Outside RTH:           MKT       — spreads wider, guaranteed fill matters more than price

    Override via reference_multi.json 'order_type' field to force MKT/LMT/MIDPRICE per ticker.
    """
    try:
        edt_time = notification_dt.astimezone(EDT).time()
        in_rth = time(9, 30) <= edt_time <= time(16, 0)
    except Exception:
        in_rth = False

    if instrument_type == "FUT":
        return "MIDPRICE" if in_rth else "MKT"

    # Equities
    if in_rth:
        return "MIDPRICE"
    return "LMT"


# =============================================================
# Core: place_trade — single function, clear outcomes
# =============================================================

def place_trade(
        ticker: str,
        ibkr_symbol: str,
        instrument_type: str,
        action: str,
        quantity: int,
        price: float,
        notification_dt: datetime,
        sl_val: Optional[float] = None,
        tp_val: Optional[float] = None,
        sl_tp_mode: str = "pct",
        alert_id: str = "",
        alert_name: str = "",
        account: str = "",
        order_type_override: str = "",
        cancel_order_ids: list = None,
) -> dict:
    """
    Place a trade. Returns dict with outcome:
      "executed"  — order placed
      "rejected"  — failed validation (reason logged)
      "error"     — unexpected failure
    cancel_order_ids: if provided for SELL, only cancel these specific order IDs (strategy-specific).
                      If None, cancels ALL open orders for the ticker (legacy behavior).
    """
    trade_account = account or IBKR_ACCOUNT

    result = {
        "outcome": "error",
        "reason": "",
        "order_id": None,
        "alert_id": alert_id,
        "alert_name": alert_name,
        "ticker": ticker,
        "ibkr_symbol": ibkr_symbol,
        "action": action,
        "quantity": quantity,
        "price": price,
        "account": trade_account,
    }

    try:
        conn = ensure_connected()
        price = round(price, 2)

        # --- SELL execution ---
        # Position validation is handled entirely in main.py using position_state and
        # bracket order liveness checks before place_trade() is called. We do NOT
        # re-check total IBKR position here — it would include manual contracts the
        # bot doesn't own, causing incorrect blocks or caps on the sell quantity.
        if action == "SELL":
            # Cancel existing bracket orders before selling
            if cancel_order_ids is not None:
                # Strategy-specific: only cancel orders belonging to this strategy
                existing_orders = [t for t in get_open_orders_for(ibkr_symbol, account=trade_account)
                                   if t.order.orderId in cancel_order_ids]
                if existing_orders:
                    logger.info(f"SELL: Canceling {len(existing_orders)} strategy-specific orders for {ibkr_symbol} (ids={cancel_order_ids})")
                else:
                    logger.info(f"SELL: No matching strategy orders to cancel for {ibkr_symbol} (ids={cancel_order_ids})")
            else:
                # cancel_order_ids=None means caller had no state — cancel ALL as last resort
                existing_orders = get_open_orders_for(ibkr_symbol, account=trade_account)
                if existing_orders:
                    logger.info(f"SELL: Canceling {len(existing_orders)} existing orders for {ibkr_symbol} (all strategies — no cancel IDs provided)")

            if existing_orders:
                logger.info(f"SELL: Canceling {len(existing_orders)} existing orders for {ibkr_symbol} before selling")
                expected_ids = {t.order.orderId for t in existing_orders}
                for t in existing_orders:
                    try:
                        conn.cancelOrder(t.order)
                        logger.info(f"  Canceled order {t.order.orderId} permId={t.order.permId} ({t.order.action} {t.order.orderType})")
                    except Exception as e:
                        logger.warning(f"  Failed to cancel order {t.order.orderId}: {e}")

                # Capture permIds of orders we just cancelled — permIds are stable across
                # IBKR reconnects even when orderIds change to negative values.
                expected_perm_ids = {t.order.permId for t in existing_orders if t.order.permId and t.order.permId != 0}

                # Wait up to 5s for cancels to confirm.
                # An order is considered confirmed-cancelled when it either:
                # (a) disappears from openTrades() entirely, OR
                # (b) has status Cancelled/ApiCancelled/Filled
                # Match by BOTH orderId AND permId — after a mid-session IBKR reconnect,
                # orders are re-reported with new negative orderIds but same permIds.
                # Matching only by orderId caused permanent cancel confirmation failures
                # after reconnects, blocking all subsequent SELLs.
                INACTIVE_STATUSES = {"Cancelled", "ApiCancelled", "Filled", "Inactive"}
                cancel_confirmed = False
                for attempt in range(5):
                    safe_sleep(conn, 1)
                    remaining = set()
                    for t in conn.openTrades():
                        # Match by orderId OR permId
                        matched_by_id   = t.order.orderId in expected_ids
                        matched_by_perm = expected_perm_ids and t.order.permId in expected_perm_ids
                        if matched_by_id or matched_by_perm:
                            if t.orderStatus.status not in INACTIVE_STATUSES:
                                remaining.add(t.order.orderId)
                    if not remaining:
                        cancel_confirmed = True
                        break
                    logger.info(f"  Waiting for cancel confirmation on orders: {remaining} (attempt {attempt+1}/5)")

                if not cancel_confirmed:
                    result["outcome"] = "rejected"
                    result["reason"] = f"Bracket cancel did not confirm for {ibkr_symbol} within 5s — SELL aborted to prevent naked short"
                    logger.warning(f"SELL ABORTED [{alert_id}]: {result['reason']}")
                    return result

        # --- CONTRACT ---
        contract = build_contract(ibkr_symbol, instrument_type)
        if contract is None:
            result['outcome'] = 'error'
            result['reason'] = f'Failed to resolve futures contract for {ibkr_symbol}'
            return result

        # --- ORDER TYPE ---
        if order_type_override and order_type_override.upper() in ("LMT", "MKT", "MIDPRICE"):
            order_type = order_type_override.upper()
        else:
            order_type = pick_order_type(notification_dt, instrument_type)

        # Round limit price to valid tick increment
        limit_price = round_to_tick(price, ibkr_symbol) if instrument_type == "FUT" else price

        # --- SL/TP ---
        sl_price, tp_price = calc_sl_tp_prices(price, sl_val, tp_val, sl_tp_mode, ibkr_symbol=ibkr_symbol)

        # --- BRACKET or SIMPLE ---
        use_bracket = (action == "BUY" and (sl_price is not None or tp_price is not None))

        if use_bracket:
            # outsideRth controls whether orders persist/execute outside RTH.
            # Parent BUY: False for MIDPRICE — IBKR rejects MIDPRICE with outsideRth=True
            #             even during RTH because it interprets it as "extended hours intent".
            #             True for MKT/LMT — allows fills in pre/after market.
            # Child TP/SL: always True for futures so brackets stay active overnight.
            parent_outside_rth = (instrument_type == "FUT") and (order_type != "MIDPRICE")
            child_outside_rth  = (instrument_type == "FUT")

            # Round fallback prices to tick
            fallback_tp = round_to_tick(price * 1.10, ibkr_symbol) if instrument_type == "FUT" else round(price * 1.10, 2)
            fallback_sl = round_to_tick(price * 0.90, ibkr_symbol) if instrument_type == "FUT" else round(price * 0.90, 2)

            # Use bracketOrder() — handles transmit flags and orderId linking correctly
            bracket = conn.bracketOrder(
                "BUY", quantity, limit_price,
                tp_price if tp_price else fallback_tp,
                sl_price if sl_price else fallback_sl,
                account=trade_account,
            )
            for o in bracket:
                o.tif = "GTC"
                o.outsideRth = parent_outside_rth if o.action == "BUY" else child_outside_rth
                o.overridePercentageConstraints = True
                if o.action == "BUY":
                    o.orderType = order_type
                    if order_type == "MKT":
                        o.lmtPrice = 0
                    elif order_type == "MIDPRICE":
                        # lmtPrice on MIDPRICE = price cap (PXCAP field in TWS).
                        # Using the alert price (stale candle close) as a cap prevents
                        # fills when price has already moved past it. Set 0 = no cap.
                        o.lmtPrice = 0
                    elif order_type == "LMT":
                        o.lmtPrice = limit_price

            for o in bracket:
                conn.placeOrder(contract, o)
                logger.info(f"  bracket leg: {o.action} qty={o.totalQuantity} type={o.orderType} transmit={o.transmit}")

            # Check order status after placing
            safe_sleep(conn, 2)
            _record_api_success()
            parent_id = bracket[0].orderId
            for t in conn.openTrades():
                if t.order.orderId == parent_id:
                    logger.info(f"  ORDER STATUS: {t.order.action} {ibkr_symbol} id={parent_id} status={t.orderStatus.status}")
                    break

            result["order_id"]    = parent_id
            result["tp_order_id"] = bracket[1].orderId if len(bracket) > 1 else None
            result["sl_order_id"] = bracket[2].orderId if len(bracket) > 2 else None

            # Capture permIds for persistent tracking.
            # Single-pass: no retry loop to avoid blocking during maintenance.
            # tp/sl perm_ids are captured if legs appear in openTrades() within
            # the initial 2s settle. Parent perm_id is usually null (MKT fills
            # instantly and is gone before the scan).
            result["perm_id"]    = None
            result["tp_perm_id"] = None
            result["sl_perm_id"] = None
            for t in conn.openTrades():
                if t.order.orderId == parent_id:
                    result["perm_id"] = t.order.permId or None
                elif len(bracket) > 1 and t.order.orderId == bracket[1].orderId:
                    result["tp_perm_id"] = t.order.permId or None
                elif len(bracket) > 2 and t.order.orderId == bracket[2].orderId:
                    result["sl_perm_id"] = t.order.permId or None

            logger.info(f"  permIds: parent={result['perm_id']} tp={result['tp_perm_id']} sl={result['sl_perm_id']}")

            result["outcome"] = "executed"
            result["reason"] = (
                f"BRACKET BUY {ibkr_symbol} x{quantity} @${price} "
                f"TP=${tp_price} SL=${sl_price} type={order_type}"
            )

        else:
            order = Order(
                action=action,
                totalQuantity=quantity,
                orderType=order_type,
                lmtPrice=limit_price if order_type == "LMT" else 0,  # MIDPRICE: lmtPrice=0 means no price cap
                tif="GTC",
                account=trade_account,
                overridePercentageConstraints=True,
                transmit=True,
            )
            conn.placeOrder(contract, order)

            # Check order status after placing
            safe_sleep(conn, 2)
            _record_api_success()
            for t in conn.openTrades():
                if t.order.orderId == order.orderId:
                    logger.info(f"  ORDER STATUS: {t.order.action} {ibkr_symbol} id={order.orderId} status={t.orderStatus.status}")
                    break

            result["order_id"] = order.orderId
            result["outcome"] = "executed"
            result["reason"] = f"{action} {ibkr_symbol} x{quantity} @${price} type={order_type}"

        result["fill_time"] = datetime.now(pytz.timezone('America/New_York')).strftime("%Y-%m-%d %H:%M:%S")

        logger.info(f"ORDER {result['outcome'].upper()} [{alert_id}]: {result['reason']} id={result['order_id']}")

    except ConnectionError as e:
        result["outcome"] = "error"
        result["reason"] = f"IBKR not connected: {e}"
        logger.error(f"ORDER ERROR [{alert_id}]: {result['reason']}")
    except Exception as e:
        result["outcome"] = "error"
        result["reason"] = f"Unexpected: {e}"
        logger.exception(f"ORDER ERROR [{alert_id}]: {result['reason']}")

    return result