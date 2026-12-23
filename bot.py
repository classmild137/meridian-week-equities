"""Meridian Week Equities - live bot for predicted-stocks-week-01.

Scoring is annualized MPPM at gamma=10 over five NYSE daily splits, which
punishes variance roughly 4.5x per unit of daily variance. The strategy is
therefore a steady, ballasted basket rather than a lottery ticket:

  * Base book: SPY 30%, QQQ 13%, AAPL 5%, MSFT 5%, SHY 35%, cash 12%.
    SHY (1-3y Treasuries) accrues yield with ~0.15% daily vol, so it lifts
    the mean return per unit of variance instead of sitting in dead cash.
  * Trend filter each morning: a name above its 20-day average with
    positive 10-day momentum keeps full weight, one signal keeps 60%,
    neither keeps 35%; freed weight moves into SHY.
  * Volatility targeting: the equity sleeve is scaled so estimated daily
    basket vol sits near 0.65%; a vol spike shrinks risk automatically.
  * Drawdown brake: -1.2% from peak equity halves the equity sleeve,
    -2.2% cuts it to a stub. An intraday SPY drop past -1.5% also trims.
  * Entry is staged in two tranches on the first session; later sessions
    rebalance once in the morning and once before the close, only when a
    position drifts more than 0.3% of equity from target (fee control).
  * Everything is sold flat on the last session, well before the close,
    using exact position quantities so no dust position survives.

Every race order is a tagged market order: client_order_id mf1.<commit8>.<n>
with a persisted, monotonically increasing counter, so a restart can never
reuse an id. Prices come from Yahoo's public chart feed (predicted.gg
serves no quotes), falling back to position marks, then last closes.

Environment: CT_API_KEY, COMMIT8, STATE_DIR (default ./state).
"""
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
BASE_WEIGHTS = {"SPY": 0.30, "QQQ": 0.13, "AAPL": 0.05, "MSFT": 0.05, "SHY": 0.35}
EQUITY_NAMES = ("SPY", "QQQ", "AAPL", "MSFT")
# NYSE sessions inside the window, UTC. Dec 24 closes early (13:00 ET).
SESSIONS = {
    "2026-12-23": ("14:30", "21:00"),
    "2026-12-24": ("14:30", "18:00"),
    "2026-12-28": ("14:30", "21:00"),
    "2026-12-29": ("14:30", "21:00"),
    "2026-12-30": ("14:30", "21:00"),
}
LAST_DAY = "2026-12-30"
DEADLINE = datetime(2026, 12, 30, 22, 13, tzinfo=timezone.utc)
VOL_TARGET = 0.0065          # target daily basket volatility
DRIFT_BAND = 0.003           # rebalance only past 0.3% of equity drift
MIN_NOTIONAL = 250.0         # never send dust orders


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


class Venue:
    """Thin predicted.gg client with retry; the key never leaves memory."""

    def __init__(self, key):
        self.key = key

    def call(self, method, path, body=None):
        last = None
        for attempt in range(4):
            req = urllib.request.Request(
                API + path,
                data=json.dumps(body).encode() if body is not None else None,
                method=method,
            )
            req.add_header("Authorization", "Bearer " + self.key)
            req.add_header("Content-Type", "application/json")
            req.add_header("User-Agent", UA)
            try:
                with urllib.request.urlopen(req, timeout=25) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                if exc.code in (400, 403, 404, 409, 422):
                    raise RuntimeError(f"{method} {path} -> {exc.code} {detail}")
                last = RuntimeError(f"{method} {path} -> {exc.code} {detail}")
            except Exception as exc:  # connection reset, incomplete read, ...
                last = exc
            time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"{method} {path} failed after retries: {last}")

    def account(self):
        return self.call("GET", "/v1/account")

    def positions(self):
        doc = self.call("GET", "/v1/positions")
        out = {}
        for item in doc.get("items", []):
            qty = Decimal(str(item.get("qty", "0")))
            if qty != 0:
                out[item["symbol"]] = {
                    "qty": qty,
                    "mark": float(item["mark_price"]) if item.get("mark_price") else None,
                }
        return out

    def order(self, client_id, symbol, side, qty_text, closing=False):
        body = {
            "client_order_id": client_id,
            "symbol": symbol,
            "asset_class": "stock",
            "side": side,
            "type": "market",
            "qty": qty_text,
            "time_in_force": "day",
            "position_effect": "close" if closing else "open",
        }
        return self.call("POST", "/v1/orders", body)


def yahoo_history(symbol):
    """Daily closes plus the latest price from Yahoo's chart endpoint."""
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?interval=1d&range=6mo")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        doc = json.load(resp)
    result = doc["chart"]["result"][0]
    closes = [c for c in result["indicators"]["quote"][0]["close"] if c]
    live = float(result["meta"]["regularMarketPrice"])
    return closes, live


class Bot:
    def __init__(self):
        self.venue = Venue(os.environ["CT_API_KEY"])
        self.commit8 = os.environ["COMMIT8"][:8]
        self.state_dir = os.environ.get("STATE_DIR", "state")
        os.makedirs(self.state_dir, exist_ok=True)
        self.state_path = os.path.join(self.state_dir, "bot-state.json")
        self.state = self._load()
        self.prices = {}
        self.history = {}
        self.trim_factor = 1.0

    def _load(self):
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"seq": 0, "peak_equity": 0.0, "days": {}, "orders_sent": 0}

    def save(self):
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, indent=2)
        os.replace(tmp, self.state_path)

    # ---- market data -------------------------------------------------
    def refresh_prices(self, positions):
        for symbol in BASE_WEIGHTS:
            try:
                closes, live = yahoo_history(symbol)
                self.history[symbol] = closes
                self.prices[symbol] = live
            except Exception as exc:
                log(f"price feed failed for {symbol}: {exc}")
                pos = positions.get(symbol)
                if pos and pos["mark"]:
                    self.prices[symbol] = pos["mark"]
                elif self.history.get(symbol):
                    self.prices[symbol] = self.history[symbol][-1]

    # ---- target book -------------------------------------------------
    def target_weights(self, equity):
        weights = dict(BASE_WEIGHTS)
        freed = 0.0
        for symbol in EQUITY_NAMES:
            closes = self.history.get(symbol) or []
            if len(closes) < 21:
                continue
            above = closes[-1] > sum(closes[-20:]) / 20.0
            momentum = closes[-1] / closes[-11] - 1.0 > 0
            keep = 1.0 if (above and momentum) else 0.6 if (above or momentum) else 0.35
            freed += weights[symbol] * (1.0 - keep)
            weights[symbol] *= keep
        spy_closes = self.history.get("SPY") or []
        if len(spy_closes) >= 21:
            rets = [math.log(spy_closes[i] / spy_closes[i - 1])
                    for i in range(len(spy_closes) - 20, len(spy_closes))]
            spy_vol = statistics.pstdev(rets)
            equity_gross = sum(weights[s] for s in EQUITY_NAMES)
            basket_vol = max(spy_vol * equity_gross * 1.15, 1e-6)
            scale = min(1.15, max(0.45, VOL_TARGET / basket_vol))
            if scale < 1.0:
                for symbol in EQUITY_NAMES:
                    freed += weights[symbol] * (1.0 - scale)
                    weights[symbol] *= scale
            log(f"SPY 20d vol {spy_vol:.4f}, equity gross {equity_gross:.3f}, "
                f"vol scale {scale:.2f}")
        peak = max(self.state["peak_equity"], equity)
        self.state["peak_equity"] = peak
        drawdown = 1.0 - equity / peak if peak > 0 else 0.0
        brake = 0.15 if drawdown > 0.022 else 0.5 if drawdown > 0.012 else 1.0
        if brake < 1.0:
            log(f"drawdown brake {brake} at dd {drawdown:.4f}")
            for symbol in EQUITY_NAMES:
                freed += weights[symbol] * (1.0 - brake)
                weights[symbol] *= brake
        if self.trim_factor < 1.0:
            for symbol in EQUITY_NAMES:
                freed += weights[symbol] * (1.0 - self.trim_factor)
                weights[symbol] *= self.trim_factor
        weights["SHY"] = min(0.55, weights["SHY"] + freed)
        return weights

    # ---- trading -----------------------------------------------------
    def send(self, symbol, side, qty_text, closing=False):
        self.state["seq"] += 1
        self.save()  # persist the counter before the order can be accepted
        client_id = f"mf1.{self.commit8}.{self.state['seq']}"
        accepted = self.venue.order(client_id, symbol, side, qty_text, closing)
        self.state["orders_sent"] += 1
        self.save()
        order = accepted.get("order", {})
        log(f"{side} {qty_text} {symbol} id={client_id} "
            f"status={order.get('status')} filled={order.get('filled_qty')}")
        return order

    def rebalance(self, fraction, reason):
        account = self.venue.account()
        equity = float(account["equity"])
        positions = self.venue.positions()
        self.refresh_prices(positions)
        weights = self.target_weights(equity)
        log(f"rebalance[{reason}] equity={equity:.2f} fraction={fraction} "
            f"targets=" + ",".join(f"{s}:{weights[s]:.3f}" for s in sorted(weights)))
        plan = []
        for symbol, weight in weights.items():
            price = self.prices.get(symbol)
            if not price:
                log(f"skip {symbol}: no price")
                continue
            held = float(positions[symbol]["qty"]) if symbol in positions else 0.0
            delta = weight * fraction * equity - held * price
            if abs(delta) < max(MIN_NOTIONAL, DRIFT_BAND * equity):
                continue
            plan.append((symbol, delta, price, held))
        for symbol, delta, price, held in sorted(plan, key=lambda p: p[1]):
            if delta >= 0:
                continue
            sell_qty = min(held, -delta / price)
            closing = sell_qty >= held * 0.98
            qty_text = (format(positions[symbol]["qty"].normalize(), "f")
                        if closing else f"{sell_qty:.6f}")
            self.send(symbol, "sell", qty_text, closing=closing)
        for symbol, delta, price, held in plan:
            if delta > 0:
                self.send(symbol, "buy", f"{delta / price:.6f}")

    def flatten(self, reason):
        positions = self.venue.positions()
        if not positions:
            log(f"flatten[{reason}]: already flat")
            return
        for symbol in sorted(positions):
            qty = positions[symbol]["qty"]
            side = "sell" if qty > 0 else "buy"
            self.send(symbol, side, format(abs(qty).normalize(), "f"), closing=True)
        time.sleep(5)
        left = self.venue.positions()
        log(f"flatten[{reason}] done; remaining={ {s: str(p['qty']) for s, p in left.items()} }")
        if left:  # one exact-qty retry pass, then report what survives
            for symbol in sorted(left):
                qty = left[symbol]["qty"]
                self.send(symbol, "sell" if qty > 0 else "buy",
                          format(abs(qty).normalize(), "f"), closing=True)


    def intraday_guard(self, day, flags):
        """Trim the equity sleeve once if SPY is down hard on the day."""
        if flags.get("intraday_trim"):
            self.trim_factor = 0.6
            return
        try:
            closes, live = yahoo_history("SPY")
        except Exception:
            return
        if closes and live / closes[-1] - 1.0 < -0.015:
            log(f"intraday guard: SPY {live / closes[-1] - 1.0:.3%} on day, trimming")
            self.trim_factor = 0.6
            flags["intraday_trim"] = True
            self.save()
            self.rebalance(1.0, "intraday trim")

    # ---- schedule ----------------------------------------------------
    def tick(self, now):
        day = now.strftime("%Y-%m-%d")
        if day not in SESSIONS:
            return
        open_hm, close_hm = SESSIONS[day]
        opens = datetime.fromisoformat(f"{day}T{open_hm}:00+00:00")
        closes = datetime.fromisoformat(f"{day}T{close_hm}:00+00:00")
        if now < opens or now >= closes:
            return
        flags = self.state["days"].setdefault(day, {})
        mins_open = (now - opens).total_seconds() / 60.0
        mins_left = (closes - now).total_seconds() / 60.0
        first_day = not any(
            d < day and self.state["days"].get(d, {}).get("tranche_b")
            for d in SESSIONS)
        if day == LAST_DAY and mins_left <= 30 and not flags.get("flattened"):
            self.flatten("deadline")
            flags["flattened"] = True
            self.save()
            return
        if flags.get("flattened"):
            return
        if now.minute % 15 == 0:
            self.intraday_guard(day, flags)
        if first_day and mins_open >= 6 and not flags.get("tranche_a"):
            self.rebalance(0.55, "entry tranche A")
            flags["tranche_a"] = True
            self.save()
        elif first_day and mins_open >= 50 and not flags.get("tranche_b"):
            self.rebalance(1.0, "entry tranche B")
            flags["tranche_b"] = True
            self.save()
        elif not first_day and mins_open >= 20 and not flags.get("morning"):
            if day != LAST_DAY or mins_left > 60:
                self.rebalance(1.0, "morning")
            flags["morning"] = True
            self.save()
        elif mins_left <= 35 and not flags.get("preclose") and day != LAST_DAY:
            self.rebalance(1.0, "preclose")
            flags["preclose"] = True
            self.save()

    def run(self):
        log(f"Meridian bot up, commit8={self.commit8}, seq={self.state['seq']}")
        while True:
            now = datetime.now(timezone.utc)
            if now > DEADLINE:
                log("past deadline; exiting")
                return 0
            if now.minute == 0 and self.state.get("heartbeat_hour") != now.hour:
                self.state["heartbeat_hour"] = now.hour
                self.save()
                log(f"heartbeat seq={self.state['seq']} orders={self.state['orders_sent']}")
            try:
                self.tick(now)
            except Exception as exc:
                log(f"tick error: {exc}")
            time.sleep(45)


if __name__ == "__main__":
    sys.exit(Bot().run())
