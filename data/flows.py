#!/usr/bin/env python3
"""
Daily deposits (beaconcha.in) and withdrawals (Etherscan) for an ETH withdrawal address.

Adds:
- **Totals**: total ETH deposited and total ETH withdrawn (top-level in each file).
- Deposits: sums ETH and counts validators per day from beaconcha.in (by pubkey), filtered by start timestamp.
- Withdrawals: sums ETH per day from Etherscan v2 beacon withdrawals, counts exits (>= 32 ETH),
  splits daily ETH into <32 and >=32 buckets, and computes daily + global avg/min/max/median for withdrawals < 32 ETH.
- Cursor-style pagination for Etherscan using (blockNumber, withdrawalIndex) to avoid page*offset limits.
- Outputs:
    deposits.json         -> {
                               "total_eth_deposited": "...",
                               "by_day": { "YYYY-MM-DD": {"eth": "...", "validators": N}, ... }
                             } (zero-filled)
    withdrawals.json      -> {
                               "total_eth_withdrawn": "...",
                               "avg_eth_excl_32": "...",
                               "withdrawals_excl_32": N,
                               "eth_excl_32": "...",
                               "min_eth_excl_32": "...",
                               "max_eth_excl_32": "...",
                               "median_eth_excl_32": "...",
                               "by_day": {
                                   "YYYY-MM-DD": {
                                       "eth": "...",                 # total
                                       "eth_below_32": "...",        # NEW
                                       "eth_above_32": "...",        # NEW (>= 32)
                                       "validators_exited": N,
                                       "avg_eth_excl_32": "...",
                                       "withdrawals_excl_32": N,
                                       "min_eth_excl_32": "...",
                                       "max_eth_excl_32": "...",
                                       "median_eth_excl_32": "..."
                                   }, ...
                               }
                             }  (zero-filled by_day)
    withdrawals_raw.json  -> { "YYYY-MM-DD": [ raw etherscan entries we included ], ... }
"""

import argparse
import json
import sys
import time
from typing import Dict, List, Tuple, Any, Optional
from datetime import datetime, timedelta, timezone
from decimal import Decimal, getcontext
from statistics import median as _median
import requests

# ---------- Precision for ETH sums ----------
getcontext().prec = 40

# ---------- Endpoints ----------
WC_BASE = "https://beaconcha.in/api/v1/validator/withdrawalCredentials/{addr}"
DEPOSITS_URL_TMPL = "https://beaconcha.in/api/v1/validator/{ids}/deposits"
ETHERSCAN_V2 = "https://api.etherscan.io/v2/api"

# ---------- Units / thresholds ----------
WEI_PER_ETH = Decimal(10) ** 18
GWEI_PER_ETH = Decimal(10) ** 9
EXIT_THRESHOLD_ETH = Decimal("32")

# ---------- Tuning ----------
SLEEP_SECS = 0.5
START_BLOCK_DEFAULT = 17469263        # EL block for withdrawals start
START_TS_DEFAULT = 1686633731          # fixed start timestamp (UTC seconds) for deposit filtering
PAGE_SIZE_WITHDRAWALS = 10000          # Etherscan max

# ---------- HTTP session ----------
SESSION = requests.Session()
SESSION.headers.update({
    "Accept": "application/json",
    "User-Agent": "staking-analyzer/3.1"
})

# ---------- Helpers ----------
def backoff_sleep(i: int):
    time.sleep(min(2 ** i, 8))

def chunked(seq: List[Any], n: int) -> List[List[Any]]:
    return [seq[i:i+n] for i in range(0, len(seq), n)]

def utc_day(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")

def today_utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def to_date_utc_from_seconds(sec_like: Any) -> Optional[str]:
    if sec_like is None:
        return None
    try:
        ts = int(str(sec_like))
        return utc_day(ts)
    except Exception:
        return None

def _median_decimal(vals: List[Decimal]) -> Decimal:
    if not vals:
        return Decimal(0)
    return Decimal(str(_median(vals)))

# ---------- Amount parsers ----------
def parse_amount_eth_from_etherscan_withdrawal(item: dict) -> Decimal:
    """
    Etherscan v2 Beacon withdrawals:
      - 'amount' is in GWEI (primary).
      - Fallbacks 'amountWei' or 'value' are in WEI.
    Return Decimal ETH.
    """
    if "amount" in item and item["amount"] is not None:
        try:
            return Decimal(str(item["amount"])) / GWEI_PER_ETH
        except Exception:
            pass
    for key in ("amountWei", "value"):
        raw = item.get(key)
        if raw is not None:
            try:
                return Decimal(str(raw)) / WEI_PER_ETH
            except Exception:
                continue
    return Decimal(0)

def parse_amount_eth_from_deposit(item: dict) -> Decimal:
    """
    Beaconcha.in deposits:
      - Typically gwei in 'amount'/'amountgwei'
      - Fallback wei
      - Fallback eth
    """
    for key in ("amount", "amountgwei", "amount_gwei"):
        v = item.get(key)
        if v is not None:
            try:
                return Decimal(int(v)) / GWEI_PER_ETH
            except Exception:
                pass
    for key in ("amount_wei", "amountwei"):
        v = item.get(key)
        if v is not None:
            try:
                return Decimal(int(v)) / WEI_PER_ETH
            except Exception:
                pass
    for key in ("amount_eth", "amountEth"):
        v = item.get(key)
        if v is not None:
            try:
                return Decimal(str(v))
            except Exception:
                pass
    return Decimal(0)

# ---------- Beacon: indices+pubkeys for a withdrawal address ----------
def fetch_indices_and_pubkeys(
    addr: str,
    limit: int = 200,
    start_offset: int = 0,
    beacon_api_key: Optional[str] = None
) -> Tuple[List[int], Dict[int, str]]:
    params_common = {}
    if beacon_api_key:
        params_common["apikey"] = beacon_api_key

    idx_to_pub: Dict[int, str] = {}
    offset, retries = start_offset, 0

    while True:
        params = {**params_common, "limit": limit, "offset": offset}
        url = WC_BASE.format(addr=addr.lower())
        r = SESSION.get(url, params=params, timeout=30)

        if r.status_code in (429, 502, 503, 504):
            retries += 1
            backoff_sleep(retries)
            continue
        if not r.ok:
            raise RuntimeError(f"Beacon WC HTTP {r.status_code}: {r.text}")

        retries = 0
        data = (r.json() or {}).get("data", [])
        if not data:
            break

        for it in data:
            pk = it.get("publickey")
            idx = it.get("validatorindex")
            if pk is None or idx is None:
                continue
            try:
                idx_to_pub[int(idx)] = pk
            except Exception:
                continue

        if len(data) < limit:
            break
        offset += limit
        time.sleep(SLEEP_SECS)

    return sorted(idx_to_pub.keys()), idx_to_pub

# ---------- Beacon: deposits per day ----------
def fetch_deposits_per_day(
    pubkeys: List[str],
    start_ts: int,
    batch_size: int = 100,
    beacon_api_key: Optional[str] = None
) -> Dict[str, Dict[str, Any]]:
    """
    Returns { day: {"eth": "<decimal>", "validators": int} }, filtered by ts >= start_ts.
    """
    per_day: Dict[str, Dict[str, Any]] = {}
    params = {}
    if beacon_api_key:
        params["apikey"] = beacon_api_key

    for batch in chunked(pubkeys, batch_size):
        joined = ",".join(batch)
        url = DEPOSITS_URL_TMPL.format(ids=joined)
        retries = 0
        while True:
            r = SESSION.get(url, params=params, timeout=45)
            if r.status_code in (429, 502, 503, 504):
                retries += 1
                backoff_sleep(retries)
                continue
            if not r.ok:
                raise RuntimeError(f"Beacon deposits HTTP {r.status_code}: {r.text}")

            payload = r.json() or {}
            data = payload.get("data", [])
            if isinstance(data, dict) and "deposits" in data:
                data = data["deposits"]

            for d in data:
                ts = d.get("time") or d.get("timestamp") or d.get("block_ts") or d.get("blocktime")
                if ts is None:
                    continue
                try:
                    ts = int(str(ts))
                except Exception:
                    continue
                if ts < start_ts:
                    continue
                day = utc_day(ts)
                eth = parse_amount_eth_from_deposit(d)
                rec = per_day.setdefault(day, {"eth": Decimal(0), "validators": 0})
                rec["eth"] += eth
                rec["validators"] += 1
            break

        time.sleep(SLEEP_SECS)

    # Convert Decimal to string for JSON
    return {k: {"eth": str(v["eth"]), "validators": v["validators"]} for k, v in per_day.items()}

# ---------- Etherscan: withdrawals per day (cursor pagination) ----------
def fetch_withdrawals_per_day_cursor(
    address: str,
    etherscan_api_key: str,
    startblock: int,
    page_size: int = PAGE_SIZE_WITHDRAWALS,
    debug: bool = False,
    max_windows: int = 1_000_000
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, List[dict]], Dict[str, str]]:
    if not etherscan_api_key:
        raise ValueError("etherscan_api_key required")

    agg_by_day: Dict[str, Dict[str, Any]] = {}
    raw_by_day: Dict[str, List[dict]] = {}
    global_sub32_vals: List[Decimal] = []
    global_sub32_sum = Decimal(0)
    global_sub32_cnt = 0

    cursor_block = int(startblock)
    cursor_widx = -1
    window = 0

    while window < max_windows:
        params = {
            "apikey": etherscan_api_key,
            "chainid": 1,
            "module": "account",
            "action": "txsBeaconWithdrawal",
            "address": address,
            "startblock": cursor_block,
            "endblock": 9999999999,
            "page": 1,
            "offset": page_size,
            "sort": "asc",
        }
        r = SESSION.get(ETHERSCAN_V2, params=params, timeout=60)
        status = r.status_code
        if status in (429, 502, 503, 504):
            if debug:
                print(f"[Etherscan][retry] start={cursor_block} widx>{cursor_widx} status={status}")
            backoff_sleep(1)
            continue
        if not r.ok:
            raise RuntimeError(f"Etherscan HTTP {status} start {cursor_block}: {r.text}")

        js = r.json() or {}
        entries = js.get("result") if isinstance(js.get("result"), list) else js.get("data")
        got = len(entries or [])
        if debug:
            msg = js.get("message") or js.get("status")
            print(f"[Etherscan] start={cursor_block} widx>{cursor_widx} status={status} got={got} msg={msg}")

        if not entries:
            if debug:
                print("[Etherscan] empty result; done")
            break

        filtered: List[dict] = []
        last_block_in_batch = cursor_block
        last_widx_in_batch = cursor_widx

        for it in entries:
            try:
                bn = int(str(it.get("blockNumber") or it.get("blocknumber") or it.get("block")))
            except Exception:
                continue
            try:
                widx = int(str(it.get("withdrawalIndex") or it.get("withdrawalindex") or "-1"))
            except Exception:
                widx = -1

            if (bn > cursor_block) or (bn == cursor_block and widx > cursor_widx):
                filtered.append(it)
                if (bn > last_block_in_batch) or (bn == last_block_in_batch and widx > last_widx_in_batch):
                    last_block_in_batch = bn
                    last_widx_in_batch = widx

        if debug:
            if filtered:
                fd = to_date_utc_from_seconds(filtered[0].get("timeStamp") or filtered[0].get("timestamp"))
                ld = to_date_utc_from_seconds(filtered[-1].get("timeStamp") or filtered[-1].get("timestamp"))
                print(f"[Etherscan] filtered={len(filtered)} first_day={fd} last_day={ld} "
                      f"last_block={last_block_in_batch} last_widx={last_widx_in_batch}")
            else:
                print("[Etherscan] filtered=0; advance block")

        if not filtered:
            cursor_block += 1
            cursor_widx = -1
            if debug:
                print(f"[Etherscan] -> block={cursor_block}, widx={cursor_widx}")
            time.sleep(SLEEP_SECS)
            window += 1
            continue

        # Aggregate + raw
        for it in filtered:
            day = to_date_utc_from_seconds(it.get("timeStamp") or it.get("timestamp") or it.get("time") or it.get("blockTime"))
            if not day:
                continue
            raw_by_day.setdefault(day, []).append(it)

            eth = parse_amount_eth_from_etherscan_withdrawal(it)
            rec = agg_by_day.setdefault(day, {
                "eth": Decimal(0),
                "eth_below_32": Decimal(0),   # NEW
                "eth_above_32": Decimal(0),   # NEW (>= 32)
                "validators_exited": 0,
                "_sub32_vals": [],
            })
            rec["eth"] += eth
            if eth >= EXIT_THRESHOLD_ETH:
                rec["validators_exited"] += 1
                rec["eth_above_32"] += eth     # NEW
            else:
                rec["_sub32_vals"].append(eth)
                rec["eth_below_32"] += eth     # NEW
                global_sub32_vals.append(eth)
                global_sub32_sum += eth
                global_sub32_cnt += 1

        cursor_block = last_block_in_batch
        cursor_widx = last_widx_in_batch
        if debug:
            print(f"[Etherscan] advance cursor -> block={cursor_block}, widx={cursor_widx}")

        time.sleep(SLEEP_SECS)
        window += 1

    # Finalize per-day stats (avg/min/max/median on <32 ETH)
    by_day_out: Dict[str, Dict[str, Any]] = {}
    for day, rec in agg_by_day.items():
        vals: List[Decimal] = rec.pop("_sub32_vals", [])
        cnt = len(vals)
        s = sum(vals, Decimal(0))
        avg = (s / cnt) if cnt else Decimal(0)
        mn = min(vals) if cnt else Decimal(0)
        mx = max(vals) if cnt else Decimal(0)
        med = _median_decimal(vals)
        by_day_out[day] = {
            "eth": str(rec["eth"]),
            "eth_below_32": str(rec["eth_below_32"]),   # NEW
            "eth_above_32": str(rec["eth_above_32"]),   # NEW
            "validators_exited": rec["validators_exited"],
            "avg_eth_excl_32": str(avg),
            "withdrawals_excl_32": cnt,
            "min_eth_excl_32": str(mn),
            "max_eth_excl_32": str(mx),
            "median_eth_excl_32": str(med)
        }

    # Global stats
    g_cnt = global_sub32_cnt
    g_sum = global_sub32_sum
    g_avg = (g_sum / g_cnt) if g_cnt else Decimal(0)
    g_min = min(global_sub32_vals) if g_cnt else Decimal(0)
    g_max = max(global_sub32_vals) if g_cnt else Decimal(0)
    g_med = _median_decimal(global_sub32_vals)

    global_metrics = {
        "avg_eth_excl_32": str(g_avg),
        "withdrawals_excl_32": g_cnt,
        "eth_excl_32": str(g_sum),
        "min_eth_excl_32": str(g_min),
        "max_eth_excl_32": str(g_max),
        "median_eth_excl_32": str(g_med)
    }

    return by_day_out, raw_by_day, global_metrics

# ---------- Zero-fill helpers ----------
def date_range_days(start_day: str, end_day: str) -> List[str]:
    s = datetime.strptime(start_day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    e = datetime.strptime(end_day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    out = []
    cur = s
    while cur <= e:
        out.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)
    return out

def fill_zeros(
    series: Dict[str, Dict[str, Any]],
    start_day: str,
    end_day: str,
    zero_record: Dict[str, Any]
) -> Dict[str, Dict[str, Any]]:
    filled = {}
    for d in date_range_days(start_day, end_day):
        if d in series:
            filled[d] = series[d]
        else:
            zr = {}
            for k, v in zero_record.items():
                # treat numeric-string fields as strings
                if k in ("eth", "eth_below_32", "eth_above_32", "avg_eth_excl_32",
                         "min_eth_excl_32", "max_eth_excl_32", "median_eth_excl_32"):
                    zr[k] = "0"
                elif isinstance(v, int):
                    zr[k] = 0
                else:
                    zr[k] = v
            filled[d] = zr
    return filled

# ---------- Main ----------
def main():
    ap = argparse.ArgumentParser(description="Daily deposits (beaconcha.in) and withdrawals (Etherscan) with cursor pagination, raw dump, daily/global stats, and totals.")
    ap.add_argument("withdrawal_address", help="0x withdrawal/recipient address")
    ap.add_argument("--etherscan-api-key", required=True)
    ap.add_argument("--beacon-api-key", default=None)
    ap.add_argument("--wc-limit", type=int, default=200)
    ap.add_argument("--wc-offset", type=int, default=0)
    ap.add_argument("--deposit-batch-size", type=int, default=100)
    ap.add_argument("--start-block", type=int, default=START_BLOCK_DEFAULT, help="EL block for withdrawals start (Etherscan)")
    ap.add_argument("--start-timestamp", type=int, default=START_TS_DEFAULT, help="UTC seconds for deposit cutoff")
    ap.add_argument("--out-deposits", default="deposits.json")
    ap.add_argument("--out-withdrawals", default="withdrawals.json")
    ap.add_argument("--out-withdrawals-raw", default="withdrawals_raw.json")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    addr = args.withdrawal_address.strip().lower()
    if not (addr.startswith("0x") and len(addr) == 42):
        print("Error: invalid 0x address", file=sys.stderr)
        sys.exit(1)

    start_ts = int(args.start_timestamp)
    start_day = utc_day(start_ts)
    end_day = today_utc_day()

    # 1) Validators for this withdrawal address
    indices, idx_to_pub = fetch_indices_and_pubkeys(
        addr,
        limit=args.wc_limit,
        start_offset=args.wc_offset,
        beacon_api_key=args.beacon_api_key
    )
    pubkeys = [idx_to_pub[i] for i in indices if i in idx_to_pub]

    # 2) Deposits per day (>= start timestamp)
    deposits_map = fetch_deposits_per_day(
        pubkeys=pubkeys,
        start_ts=start_ts,
        batch_size=args.deposit_batch_size,
        beacon_api_key=args.beacon_api_key
    )

    # 3) Withdrawals per day + raw + global metrics via cursor pagination
    withdrawals_by_day, withdrawals_raw, withdrawals_global = fetch_withdrawals_per_day_cursor(
        address=addr,
        etherscan_api_key=args.etherscan_api_key,
        startblock=args.start_block,
        page_size=PAGE_SIZE_WITHDRAWALS,
        debug=args.debug
    )

    # 4) Zero-fill (same [start_day, today])
    deposits_filled = fill_zeros(
        deposits_map,
        start_day,
        end_day,
        {"eth": "0", "validators": 0}
    )
    withdrawals_filled = fill_zeros(
        withdrawals_by_day,
        start_day,
        end_day,
        {
            "eth": "0",
            "eth_below_32": "0",    # NEW
            "eth_above_32": "0",    # NEW
            "validators_exited": 0,
            "avg_eth_excl_32": "0",
            "withdrawals_excl_32": 0,
            "min_eth_excl_32": "0",
            "max_eth_excl_32": "0",
            "median_eth_excl_32": "0"
        }
    )

    # 5) Totals (Decimal-safe) and save outputs (sorted by day)
    deposits_sorted = {d: deposits_filled[d] for d in sorted(deposits_filled.keys())}
    withdrawals_sorted = {d: withdrawals_filled[d] for d in sorted(withdrawals_filled.keys())}
    withdrawals_raw_sorted = {d: withdrawals_raw[d] for d in sorted(withdrawals_raw.keys())}

    total_eth_deposited = str(sum(Decimal(v["eth"]) for v in deposits_sorted.values()))
    total_eth_withdrawn = str(sum(Decimal(v["eth"]) for v in withdrawals_sorted.values()))

    # deposits.json (now includes top-level total)
    deposits_out = {
        "total_eth_deposited": total_eth_deposited,
        "by_day": deposits_sorted
    }
    with open(args.out_deposits, "w") as f:
        json.dump(deposits_out, f, indent=2)

    # withdrawals.json (flattened global + total + daily)
    withdrawals_out = {
        "total_eth_withdrawn": total_eth_withdrawn,
        "avg_eth_excl_32": withdrawals_global["avg_eth_excl_32"],
        "withdrawals_excl_32": withdrawals_global["withdrawals_excl_32"],
        "eth_excl_32": withdrawals_global["eth_excl_32"],
        "min_eth_excl_32": withdrawals_global["min_eth_excl_32"],
        "max_eth_excl_32": withdrawals_global["max_eth_excl_32"],
        "median_eth_excl_32": withdrawals_global["median_eth_excl_32"],
        "by_day": withdrawals_sorted
    }
    with open(args.out_withdrawals, "w") as f:
        json.dump(withdrawals_out, f, indent=2)

    with open(args.out_withdrawals_raw, "w") as f:
        json.dump(withdrawals_raw_sorted, f, indent=2)

    if args.debug:
        print(f"[Done] Deposits days={len(deposits_sorted)} | Withdrawals days={len(withdrawals_sorted)} | Raw days={len(withdrawals_raw_sorted)}")
        print(f"Range {start_day} → {end_day}")
        print(f"Total deposited ETH:  {total_eth_deposited}")
        print(f"Total withdrawn ETH:  {total_eth_withdrawn}")
        print(f"Global (<32 ETH) avg={withdrawals_global['avg_eth_excl_32']} "
              f"min={withdrawals_global['min_eth_excl_32']} "
              f"median={withdrawals_global['median_eth_excl_32']} "
              f"max={withdrawals_global['max_eth_excl_32']} "
              f"count={withdrawals_global['withdrawals_excl_32']}")

if __name__ == "__main__":
    main()
