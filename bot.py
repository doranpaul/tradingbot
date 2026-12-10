"""Coinbase spot trading bot (rewrite).

Each cycle it:
  1. Pulls recent candles for every product over REST (no stale WebSocket ticks).
  2. Scores each product with the shared strategy in strategy.py.
  3. Exits held positions on stop-loss, take-profit or a bearish signal.
  4. Buys products with a bullish signal, within the position and trade caps.

It defaults to DRY_RUN=true, which logs what it would do without placing orders.
"""
import json
import logging
import os
import signal
import threading
import time
import uuid
from decimal import Decimal
from typing import Optional

import pandas as pd
from coinbase.rest import RESTClient

from config import GRANULARITY_SECONDS, Config, load_config
from strategy import (
    SCORERS,
    buy_amount,
    exit_reason,
    floor_to,
    wants_buy,
)

log = logging.getLogger("bot")


def setup_logging(log_file: str) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_file)],
    )


def load_state(path: str) -> dict:
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {"entries": {}}  # product_id -> entry price for open positions


def save_state(path: str, state: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)  # atomic, so a crash can't leave a half-written file


class Exchange:
    """Thin wrapper over the Coinbase REST client."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.client = RESTClient(api_key=cfg.api_key or None, api_secret=cfg.api_secret or None)
        self._products: dict = {}

    def balances(self) -> dict:
        accounts = self.client.get_accounts(limit=250)
        out = {}
        for acct in accounts["accounts"]:
            out[acct["currency"]] = float(acct["available_balance"]["value"])
        return out

    def product(self, product_id: str):
        if product_id not in self._products:
            self._products[product_id] = self.client.get_product(product_id=product_id)
        return self._products[product_id]

    def closes(self, product_id: str) -> pd.Series:
        now = int(time.time())
        seconds = GRANULARITY_SECONDS[self.cfg.granularity]
        start = now - seconds * self.cfg.candle_count
        resp = self.client.get_candles(
            product_id=product_id,
            start=str(start),
            end=str(now),
            granularity=self.cfg.granularity,
        )
        rows = [(int(c["start"]), float(c["close"])) for c in (resp["candles"] or [])]
        if not rows:
            return pd.Series(dtype=float)
        df = pd.DataFrame(rows, columns=["start", "close"]).drop_duplicates("start").sort_values("start")
        return df["close"].reset_index(drop=True)

    def _fill_price(self, order_id: str, fallback: float) -> float:
        try:
            order = self.client.get_order(order_id=order_id)["order"]
            price = float(order["average_filled_price"] or 0)
            return price or fallback
        except Exception as e:  # the order itself succeeded; only the price lookup failed
            log.warning("Could not read fill price for %s (%s); using last price %.8f", order_id, e, fallback)
            return fallback

    def market_order(self, side: str, product_id: str, size: str, last_price: float) -> Optional[dict]:
        client_order_id = str(uuid.uuid4())
        if side == "buy":
            resp = self.client.market_order_buy(client_order_id=client_order_id, product_id=product_id, quote_size=size)
        else:
            resp = self.client.market_order_sell(client_order_id=client_order_id, product_id=product_id, base_size=size)

        if not resp["success"]:
            log.error("%s %s rejected: %s", side.upper(), product_id, resp["failure_reason"] or resp["error_response"])
            return None

        order_id = resp["success_response"]["order_id"]
        fill = self._fill_price(order_id, fallback=last_price)
        log.info("%s %s filled: order %s size %s at ~%.8f", side.upper(), product_id, order_id, size, fill)
        return {"order_id": order_id, "fill_price": fill}


class Bot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.ex = Exchange(cfg)
        self.score = SCORERS[cfg.strategy]
        self.state = load_state(cfg.state_file)
        self.stop = threading.Event()

    # ----- lifecycle -------------------------------------------------------

    def run(self) -> None:
        signal.signal(signal.SIGINT, self._on_signal)
        signal.signal(signal.SIGTERM, self._on_signal)

        mode = "DRY RUN (no orders will be placed)" if self.cfg.dry_run else "LIVE TRADING"
        log.warning("Starting bot. Mode: %s. Products: %d", mode, len(self.cfg.products))

        while not self.stop.is_set():
            try:
                self.cycle()
            except Exception:
                log.exception("Cycle failed; will retry next cycle")
            self.stop.wait(self.cfg.cycle_seconds)  # wakes early on shutdown
        log.info("Bot stopped.")

    def _on_signal(self, signum, frame) -> None:
        log.info("Shutdown requested (signal %s).", signum)
        self.stop.set()

    # ----- one cycle -------------------------------------------------------

    def cycle(self) -> None:
        params = self.cfg.params
        balances = self.ex.balances()
        gbp = balances.get("GBP", 0.0)

        # Snapshot prices and scores for every product first, so portfolio value is consistent.
        snapshots = []
        for pid in self.cfg.products:
            base = pid.split("-")[0]
            closes = self.ex.closes(pid)
            if closes.empty:
                log.warning("No candles for %s", pid)
                continue
            price = float(closes.iloc[-1])
            snapshots.append({
                "pid": pid,
                "base": base,
                "price": price,
                "score": self.score(closes),
                "qty": balances.get(base, 0.0),
                "min_base": Decimal(self.ex.product(pid)["base_min_size"]),
            })

        portfolio_value = gbp + sum(s["qty"] * s["price"] for s in snapshots)
        log.info("Portfolio value ~GBP %.2f (cash GBP %.2f)", portfolio_value, gbp)

        # Pass 1: manage exits on everything we hold.
        for s in snapshots:
            held = Decimal(str(s["qty"])) >= s["min_base"]
            if not held:
                self.state["entries"].pop(s["pid"], None)  # position closed outside the bot
                continue
            if s["pid"] not in self.state["entries"]:
                # Bought before the bot tracked entries (or manually): start tracking from now.
                self.state["entries"][s["pid"]] = s["price"]
                log.warning("No recorded entry for %s; using current price %.8f", s["pid"], s["price"])
                save_state(self.cfg.state_file, self.state)

            entry = self.state["entries"][s["pid"]]
            reason = exit_reason(s["price"], entry, s["score"] if s["score"] is not None else 0, params)
            if reason:
                self._sell_all(s, reason)

        # Pass 2: buys, using cash that remains after any sells.
        balances = self.ex.balances()  # refresh cash after sells
        gbp = balances.get("GBP", 0.0)
        for s in snapshots:
            if s["score"] is None or not wants_buy(s["score"], params):
                continue
            # Uses the pre-sell snapshot on purpose: a coin we just exited this cycle is
            # still "held" here, so it isn't immediately bought back.
            if Decimal(str(s["qty"])) >= s["min_base"]:
                continue  # never add to an open position; keeps one entry price per coin
            held_value = s["qty"] * s["price"]
            amount = buy_amount(gbp, portfolio_value, held_value, params)
            self._buy(s, amount)
            gbp = max(0.0, gbp - amount)

    # ----- order helpers ---------------------------------------------------

    def _buy(self, s: dict, amount: float) -> None:
        product = self.ex.product(s["pid"])
        quote_min = Decimal(product["quote_min_size"])
        size = floor_to(amount, product["quote_increment"])
        if Decimal(size) < quote_min:
            log.info("Skip buy %s: GBP %s is below the minimum order %s", s["pid"], size, quote_min)
            return

        if self.cfg.dry_run:
            log.info("[DRY RUN] would BUY GBP %s of %s (score %s, price %.8f)", size, s["pid"], s["score"], s["price"])
            return

        result = self.ex.market_order("buy", s["pid"], size, last_price=s["price"])
        if result:
            self.state["entries"][s["pid"]] = result["fill_price"]
            save_state(self.cfg.state_file, self.state)

    def _sell_all(self, s: dict, reason: str) -> None:
        product = self.ex.product(s["pid"])
        size = floor_to(s["qty"], product["base_increment"])
        if Decimal(size) < s["min_base"]:
            log.info("Skip sell %s: %s is below the minimum order size", s["pid"], size)
            return

        if self.cfg.dry_run:
            log.info("[DRY RUN] would SELL %s %s (%s, price %.8f)", size, s["base"], reason, s["price"])
            return

        log.warning("Closing %s %s (%s)", size, s["base"], reason)
        result = self.ex.market_order("sell", s["pid"], size, last_price=s["price"])
        if result:
            self.state["entries"].pop(s["pid"], None)
            save_state(self.cfg.state_file, self.state)


def main() -> None:
    cfg = load_config()
    setup_logging(cfg.log_file)
    Bot(cfg).run()


if __name__ == "__main__":
    main()
