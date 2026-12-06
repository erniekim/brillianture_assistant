"""
order_planner.py
================
Stock order quantity planner + fail-closed guard for Brillianture Assistant.

Problem this fixes
------------------
Before this patch the LLM decided the order quantity itself and passed it
straight to ``order_domestic_stock_cash`` (``kis_real_client.order_cash``).
Nothing in the workflow checked that quantity against the account:

* Stage 1 (``execute_full_stock_valuation``) was called without
  ``account_no``, so the balance lookup was skipped and the Nimble state
  always saw ``held_quantity = 0``.
* The Stage 2 prompt only said "call order_domestic_stock_cash when
  action_required is YES" -- it never required a balance /
  possible-order lookup first, and it never gave the LLM the cash,
  price or per-stock limit it would need to compute a quantity.
* ``tool_validator._validate_trading`` only checked
  ``qty > 0`` / ``price >= 0`` / 6-digit code.
* ``KISTradingDirectClient.order_cash`` posted whatever ``qty`` it got.

Design (minimal change to the current structure)
-----------------------------------------------
* The LLM no longer decides a quantity at all. It only decides
  ``buy_sell`` + ``action_stage`` (+ price / order type) and calls
  ``execute_planned_stock_order``.
* This module computes the quantity deterministically, in code, from
  live account data, in this order -- and refuses to order if any
  step fails (fail closed, never fail open):
      1. current price (from the argument, or re-fetched)
      2. holdings via ``inquire_stock_balance`` (sell side)
      3. buyable/sellable quantity + cash via ``inquire_psbl_order``
         (KIS inquire-psbl-order, TTTC8908R / VTTC8908R)
      4. stage allocation: 1st 25% / 2nd 35% / 3rd 40% of the
         per-stock limit (mission: buffet mode)
      5. qty = min(allocation // price, psbl_qty,
                   psbl_cash // price)   [buy]
         qty = held_qty, capped by sellable psbl_qty   [sell]
* ``execute_planned_stock_order`` deliberately has NO ``qty`` argument.
  If the LLM passes one, ``validated_execute_tool`` drops it (not in
  the function signature) and the validator rejects the call outright
  (see the ``tool_validator.py`` patch).
* ``env_dv`` must be ``"real"`` explicitly. The tool map binds this to
  ``kis_real_client`` (live account); a ``"demo"`` value used to be
  silently dropped, which made a live order look like a paper order.

Configuration -- change these two numbers to match the mission file
in use (agent_stock_mission_buffet.md). The defaults are the
conservative end of the mission range (per-stock 700,000 KRW,
total 5,000,000 KRW is enforced only as a documented cap here;
per-stock is the binding one in the planner).
"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

# --- Mission parameters (edit here, not in a prompt) -----------------------
PER_STOCK_LIMIT_AMT = 700_000  # 종목당 최대 한도 (미션: 70만~100만 원 -> 보수적 하한)
STAGE_ALLOC_RATIO = {
    "BUY_STAGE_1": 0.25,  # 1차 매수: 한도금의 25%
    "BUY_STAGE_2": 0.35,  # 2차 매수: 한도금의 35%
    "BUY_STAGE_3": 0.40,  # 3차 매수: 한도금의 40%
}
SELL_STAGES = ("SELL_BUBBLE",)
BUY_STAGES = tuple(STAGE_ALLOC_RATIO.keys())


# --- Small parsing helpers (KIS returns numbers as strings) ----------------
def _to_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return None


def _resp_error(resp: Any) -> Optional[str]:
    """Return an error string if a KIS response is an error, else None."""
    if not isinstance(resp, dict):
        return f"unexpected response type: {type(resp).__name__}"
    if resp.get("error"):
        return str(resp["error"])
    rt_cd = resp.get("rt_cd")
    if rt_cd is not None and str(rt_cd) != "0":
        return f"KIS rt_cd={rt_cd} msg={resp.get('msg1', '')}"
    return None


def _output(resp: Dict[str, Any]) -> Dict[str, Any]:
    out = resp.get("output")
    return out if isinstance(out, dict) else {}


# --- Live account reads ------------------------------------------------------
def get_current_price(client: Any, stock_code: str) -> int:
    resp = client.inquire_stock_price(str(stock_code).zfill(6))
    err = _resp_error(resp)
    if err:
        raise ValueError(f"price lookup failed: {err}")
    price = _to_int(_output(resp).get("stck_prpr"))
    if not price or price <= 0:
        raise ValueError(f"price lookup returned no usable price: {resp!r:.200}")
    return price


def get_held_qty(client: Any, stock_code: str) -> Tuple[int, float]:
    """Return (held_quantity, avg_buy_price) for one stock from the balance."""
    code = str(stock_code).zfill(6)
    resp = client.inquire_stock_balance()
    err = _resp_error(resp)
    if err:
        raise ValueError(f"balance lookup failed: {err}")
    holdings = resp.get("output1") or []
    for item in holdings:
        if not isinstance(item, dict):
            continue
        item_code = str(item.get("pdno") or item.get("pd_code") or "").zfill(6)
        if item_code == code:
            qty = _to_int(item.get("hldg_qty")) or 0
            avg = item.get("pamt", 0) or item.get("pavg_prc", 0) or 0
            try:
                avg_price = float(avg)
            except (TypeError, ValueError):
                avg_price = 0.0
            return qty, avg_price
    return 0, 0.0


def get_psbl_order(client: Any, stock_code: str, price: int,
                   buy_sell: str, ord_dvsn: str = "00") -> Tuple[int, int]:
    """
    Return (psbl_qty, psbl_cash) from inquire-psbl-order.

    buy_sell_dvsn: "02" = buyable, "01" = sellable (KIS spec).
    Field names follow the KIS inquire-psbl-order output
    (ord_psbl_qty / ord_psbl_cash). If the response has neither field,
    fail closed -- the caller must not order.
    """
    code = str(stock_code).zfill(6)
    dvsn = "02" if buy_sell == "BUY" else "01"
    resp = client.inquire_psbl_order(code, price, ord_dvsn=ord_dvsn,
                                     buy_sell_dvsn=dvsn)
    err = _resp_error(resp)
    if err:
        raise ValueError(f"psbl-order lookup failed: {err}")
    out = _output(resp)
    qty = _to_int(out.get("ord_psbl_qty"))
    cash = _to_int(out.get("ord_psbl_cash"))
    if qty is None:
        raise ValueError(
            "psbl-order response has no ord_psbl_qty "
            f"(keys: {sorted(out.keys())}) -- refusing to order"
        )
    return qty, (cash if cash is not None else 0)


# --- Quantity planning (pure decision, no order is sent here) ---------------
def plan_order(client: Any, stock_code: str, buy_sell: str,
               action_stage: str, price: int = 0,
               ord_dvsn: str = "00") -> Dict[str, Any]:
    """
    Compute the order quantity from live account data.

    Returns a dict with at least {"ok": bool, "qty": int, "price": int,
    "reason": str}. When ok is False, qty is 0 and no order may be sent.
    """
    code = str(stock_code).zfill(6)
    side = str(buy_sell or "").upper()
    stage = str(action_stage or "").upper()

    if side not in ("BUY", "SELL"):
        return {"ok": False, "qty": 0, "price": 0,
                "reason": f"buy_sell must be BUY or SELL, got {buy_sell!r}"}
    if side == "BUY" and stage not in BUY_STAGES:
        return {"ok": False, "qty": 0, "price": 0,
                "reason": f"BUY needs BUY_STAGE_1/2/3, got stage={stage!r}"}
    if side == "SELL" and stage not in SELL_STAGES:
        return {"ok": False, "qty": 0, "price": 0,
                "reason": f"SELL needs SELL_BUBBLE, got stage={stage!r}"}

    # Price: use the given limit price; for a market order (or price 0)
    # re-fetch the live price -- psbl-order needs a price to answer.
    try:
        exec_price = int(price) if price else 0
        if exec_price <= 0:
            exec_price = get_current_price(client, code)
    except Exception as exc:  # noqa: BLE001 -- fail closed on any lookup error
        return {"ok": False, "qty": 0, "price": 0,
                "reason": f"cannot determine price, no order: {exc}"}

    try:
        if side == "BUY":
            ratio = STAGE_ALLOC_RATIO[stage]
            alloc_amt = int(PER_STOCK_LIMIT_AMT * ratio)
            psbl_qty, psbl_cash = get_psbl_order(
                client, code, exec_price, "BUY", ord_dvsn=ord_dvsn)
            qty_by_alloc = alloc_amt // exec_price
            qty = min(qty_by_alloc, psbl_qty)
            if psbl_cash > 0:
                qty = min(qty, psbl_cash // exec_price)
            checks = {"stage_alloc_amt": alloc_amt,
                      "qty_by_alloc": qty_by_alloc,
                      "psbl_qty": psbl_qty, "psbl_cash": psbl_cash}
            if qty <= 0:
                return {"ok": False, "qty": 0, "price": exec_price,
                        "reason": "computed qty is 0 "
                        f"(alloc {alloc_amt} / price {exec_price} = "
                        f"{qty_by_alloc}, psbl_qty={psbl_qty}, "
                        f"psbl_cash={psbl_cash}) -- no order",
                        "checks": checks}
            return {"ok": True, "qty": qty, "price": exec_price,
                    "reason": f"{stage}: alloc {alloc_amt} KRW "
                    f"({ratio:.0%}) at {exec_price} KRW, "
                    f"capped by psbl_qty={psbl_qty}",
                    "checks": checks}
        else:  # SELL -- SELL_BUBBLE: sell the full holding
            held_qty, avg_price = get_held_qty(client, code)
            if held_qty <= 0:
                return {"ok": False, "qty": 0, "price": exec_price,
                        "reason": f"SELL but held_qty is 0 for {code} -- no order"}
            psbl_qty, _psbl_cash = get_psbl_order(
                client, code, exec_price, "SELL", ord_dvsn=ord_dvsn)
            qty = min(held_qty, psbl_qty) if psbl_qty > 0 else held_qty
            checks = {"held_qty": held_qty, "avg_price": avg_price,
                      "psbl_qty": psbl_qty}
            if qty <= 0:
                return {"ok": False, "qty": 0, "price": exec_price,
                        "reason": "computed sell qty is 0 "
                        f"(held={held_qty}, psbl={psbl_qty}) -- no order",
                        "checks": checks}
            return {"ok": True, "qty": qty, "price": exec_price,
                    "reason": f"SELL_BUBBLE: sell held {held_qty} "
                    f"(avg {avg_price}), capped by psbl_qty={psbl_qty}",
                    "checks": checks}
    except Exception as exc:  # noqa: BLE001 -- any lookup failure = no order
        return {"ok": False, "qty": 0, "price": exec_price,
                "reason": f"account lookup failed, no order: {exc}"}


# --- Execution (the only place that calls order_cash) ------------------------
def execute_planned_order(stock_code: str, buy_sell: str, action_stage: str,
                          price: int = 0, ord_dvsn: str = "00",
                          env_dv: str = "real", dry_run: bool = False,
                          client: Any = None) -> Dict[str, Any]:
    """
    Plan the quantity from live account data, then order -- or refuse.

    This is the function exposed to the LLM as
    ``execute_planned_stock_order``. It intentionally has NO ``qty``
    parameter: quantity is computed here, never taken from the LLM.

    ``env_dv`` must be "real": the tool map binds this to
    kis_real_client (live account). Passing "demo" is refused instead
    of silently ordering on the live account.
    """
    if str(env_dv or "").lower() != "real":
        return {"ok": False, "ordered": False, "qty": 0, "price": 0,
                "reason": "refused: env_dv must be 'real' -- this tool "
                f"orders on the live account (got env_dv={env_dv!r})"}
    if client is None:
        # Lazy import: avoids a circular import at module load time
        # (shared_env imports this package's KIS client, not this file).
        from shared_env import kis_real_client
        client = kis_real_client

    plan = plan_order(client, stock_code, buy_sell, action_stage,
                      price=price, ord_dvsn=ord_dvsn)
    if not plan.get("ok"):
        return {"ok": False, "ordered": False, "qty": 0,
                "price": plan.get("price", 0), "reason": plan["reason"],
                "checks": plan.get("checks", {})}
    if dry_run:
        return {"ok": True, "ordered": False, "qty": plan["qty"],
                "price": plan["price"],
                "reason": "[DRY RUN] " + plan["reason"],
                "checks": plan.get("checks", {})}

    order_price = 0 if str(ord_dvsn) == "01" else plan["price"]
    resp = client.order_cash(str(stock_code).zfill(6), plan["qty"],
                             price=order_price,
                             buy_sell=str(buy_sell).upper(),
                             ord_dvsn=str(ord_dvsn))
    err = _resp_error(resp)
    if err:
        return {"ok": False, "ordered": False, "qty": plan["qty"],
                "price": plan["price"],
                "reason": f"order API rejected the order: {err}",
                "checks": plan.get("checks", {}),
                "api_response": resp}
    return {"ok": True, "ordered": True, "qty": plan["qty"],
            "price": plan["price"],
            "reason": plan["reason"] + " -- order submitted",
            "checks": plan.get("checks", {}),
            "api_response": resp}


if __name__ == "__main__":
    print(json.dumps(
        {"module": "order_planner",
         "per_stock_limit_amt": PER_STOCK_LIMIT_AMT,
         "stage_alloc_ratio": STAGE_ALLOC_RATIO,
         "note": "Run test_order_planner_mock.py for behaviour tests; "
                 "this module never orders on import."},
        ensure_ascii=False, indent=2))
