#!/usr/bin/env python3
import argparse, json, sys, time
from typing import Dict, List, Tuple, Any, Optional
from datetime import datetime, timedelta, timezone
from decimal import Decimal, getcontext
import requests

# High precision for ETH sums
getcontext().prec = 40

# -------------------- Endpoints --------------------
WC_BASE = "https://beaconcha.in/api/v1/validator/withdrawalCredentials/{addr}"
DEPOSITS_URL_TMPL = "https://beaconcha.in/api/v1/validator/{ids}/deposits"
ETHERSCAN_V2 = "https://api.etherscan.io/v2/api"

# -------------------- Units --------------------
WEI_PER_ETH = Decimal(10) ** 18
GWEI_PER_ETH = Decimal(10) ** 9
EXIT_THRESHOLD_ETH = Decimal("32")

# -------------------- HTTP --------------------
SESSION = requests.Session()
SESSION.headers.update({
    "Accept": "application/json",
    "User-Agent": "staking-analyzer/2.1"
})

def backoff_sleep(i: int): time.sleep(min(2 ** i, 8))
def chunked(seq: List[Any], n: int) -> List[List[Any]]: return [seq[i:i+n] for i in range(0, len(seq), n)]

def to_date_utc_from_seconds(sec_like: Any) -> Optional[str]:
    if sec_like is None: return None
    try:
        ts = int(str(sec_like))
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return None

def parse_amount_eth_from_deposit(item: dict) -> Decimal:
    """
    Beaconcha.in deposits: amount is typically gwei (field name 'amount' or similar).
    Try common keys; default to 0.
    """
    for key in ("amount", "amountgwei", "amount_gwei"):
        if key in item and item[key] is not None:
            try: return Decimal(int(item[key])) / GWEI_PER_ETH
            except Exception: pass
    # Fallbacks: wei or explicit ETH
    for key in ("amount_wei", "amountwei"):
        if key in item and item[key] is not None:
            try: return Decimal(int(item[key])) / WEI_PER_ETH
            except Exception: pass
    for key in ("amount_eth", "amountEth"):
        if key in item and item[key] is not None:
            try: return Decimal(str(item[key]))
            except Exception: pass
    return Decimal(0)

def parse_amount_eth_from_etherscan_withdrawal(item: dict) -> Decimal:
    """
    Etherscan v2 Beacon withdrawals:
      - 'amount' may be a decimal ETH string (most common), OR an integer wei value.
    We detect decimals; integers >= 1e18 are wei, otherwise treat as ETH.
    """
    raw = item.get("amount") or item.get("value") or item.get("amountWei")
    if raw is None: return Decimal(0)
    s = str(raw)
    try:
        if "." in s:
            # decimal ETH string
            return Decimal(s)
        # integer
        val = Decimal(int(s))
        if val >= WEI_PER_ETH:   # likely wei
            return val / WEI_PER_ETH
        # small integers (rare) -> treat as ETH units
        return val
    except Exception:
        return Decimal(0)

# --------------- Step 1: get indices + pubkeys ----------------
def fetch_indices_and_pubkeys(addr: str, limit=200, start_offset=0, beacon_api_key: Optional[str]=None) -> Tuple[List[int], Dict[int,str]]:
    params_common = {}
    if beacon_api_key: params_common["apikey"] = beacon_api_key
    idx_to_pub: Dict[int,str] = {}
    offset, pages, retries = start_offset, 0, 0
    while True:
        params = {**params_common, "limit": limit, "offset": offset}
        url = WC_BASE.format(addr=addr.lower())
        r = SESSION.get(url, params=params, timeout=30)
        if r.status_code in (429,502,503,504): retries += 1; backoff_sleep(retries); continue
        if not r.ok: raise RuntimeError(f"Beacon WC HTTP {r.status_code}: {r.text}")
        retries = 0
        data = (r.json() or {}).get("data", [])
        if not data: break
        for it in data:
            pk = it.get("publickey"); idx = it.get("validatorindex")
            if pk is None or idx is None: continue
            try: idx_to_pub[int(idx)] = pk
            except: continue
        if len(data) < limit: break
        offset += limit; pages += 1
        time.sleep(0.15)
    return sorted(idx_to_pub.keys()), idx_to_pub

# --------------- Step 2: deposits per day ---------------------
def fetch_deposits_per_day(pubkeys: List[str], batch_size=100, beacon_api_key: Optional[str]=None) -> Dict[str, Dict[str, Any]]:
    """
    Returns { day: {"eth": "<decimal string>", "validators": int} }
    """
    per_day: Dict[str, Dict[str, Any]] = {}
    params = {}
    if beacon_api_key: params["apikey"] = beacon_api_key
    for batch in chunked(pubkeys, batch_size):
        joined = ",".join(batch)
        url = DEPOSITS_URL_TMPL.format(ids=joined)
        retries = 0
        while True:
            r = SESSION.get(url, params=params, timeout=45)
            if r.status_code in (429,502,503,504): retries += 1; backoff_sleep(retries); continue
            if not r.ok: raise RuntimeError(f"Beacon deposits HTTP {r.status_code}: {r.text}")
            payload = r.json() or {}
            data = payload.get("data", [])
            # Some responses nest deposits per validator; handle both flat and nested
            if isinstance(data, dict) and "deposits" in data:
                data = data["deposits"]
            for d in data:
                day = to_date_utc_from_seconds(d.get("time") or d.get("timestamp") or d.get("block_ts") or d.get("blocktime"))
                if not day: continue
                eth = parse_amount_eth_from_deposit(d)
                rec = per_day.setdefault(day, {"eth": Decimal(0), "validators": 0})
                rec["eth"] += eth
                rec["validators"] += 1
            break
        time.sleep(0.2)
    # Convert Decimal to string for JSON safety
    return {k: {"eth": str(v["eth"]), "validators": v["validators"]} for k,v in per_day.items()}

# --------------- Step 3: withdrawals per day (Etherscan) ------
def fetch_withdrawals_per_day(address: str, etherscan_api_key: str, page_size=100, startblock=0, endblock=9_999_999_999) -> Dict[str, Dict[str, Any]]:
    """
    Returns { day: {"eth": "<decimal string>", "validators_exited": int} }
    - Sum ETH per-day.
    - Count exits when a single entry >= 32 ETH.
    Robust pagination by page/offset.
    """
    if not etherscan_api_key: raise ValueError("etherscan_api_key required")
    per_day: Dict[str, Dict[str, Any]] = {}
    page, retries = 1, 0
    last_page_size = None

    while True:
        params = {
            "apikey": etherscan_api_key,
            "chainid": 1,
            "module": "account",
            "action": "txsBeaconWithdrawal",
            "address": address,
            "startblock": startblock,
            "endblock": endblock,
            "page": page,
            "offset": page_size,
            "sort": "asc",
        }
        r = SESSION.get(ETHERSCAN_V2, params=params, timeout=45)
        if r.status_code in (429,502,503,504): retries += 1; backoff_sleep(retries); continue
        if not r.ok: raise RuntimeError(f"Etherscan HTTP {r.status_code} page {page}: {r.text}")
        retries = 0

        js = r.json() or {}
        # v2 may use "result" or "data"
        entries = js.get("result") if isinstance(js.get("result"), list) else js.get("data")
        if not entries:
            break

        got = 0
        for it in entries:
            day = to_date_utc_from_seconds(it.get("timeStamp") or it.get("timestamp") or it.get("time") or it.get("blockTime"))
            if not day: continue
            eth = parse_amount_eth_from_etherscan_withdrawal(it)
            rec = per_day.setdefault(day, {"eth": Decimal(0), "validators_exited": 0})
            rec["eth"] += eth
            if eth >= EXIT_THRESHOLD_ETH:
                rec["validators_exited"] += 1
            got += 1

        # Continue while full pages are returned
        if got < page_size:
            break
        page += 1
        time.sleep(0.2)

    # Convert Decimal to string for JSON
    return {k: {"eth": str(v["eth"]), "validators_exited": v["validators_exited"]} for k,v in per_day.items()}

# --------------- Helpers: fill zeros over date range ----------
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
            # ensure ETH stays string "0"
            rec = {k: (("0" if k == "eth" else v) if isinstance(v, str) else v) for k,v in zero_record.items()}
            # fix for int fields
            rec = {k: (0 if isinstance(v, int) else v) for k,v in rec.items()}
            if "eth" in zero_record: rec["eth"] = "0"
            filled[d] = rec
    return filled

# --------------- Main ----------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Daily deposits (beaconcha.in) and withdrawals (Etherscan) with zero-filled days.")
    ap.add_argument("withdrawal_address", help="0x withdrawal/recipient address")
    ap.add_argument("--etherscan-api-key", required=True)
    ap.add_argument("--beacon-api-key", default=None)
    ap.add_argument("--wc-limit", type=int, default=200)
    ap.add_argument("--wc-offset", type=int, default=0)
    ap.add_argument("--deposit-batch-size", type=int, default=100)
    ap.add_argument("--etherscan-page-size", type=int, default=100)
    ap.add_argument("--start-date", default=None, help="YYYY-MM-DD (optional)")
    ap.add_argument("--end-date", default=None, help="YYYY-MM-DD (optional)")
    ap.add_argument("--out-deposits", default="deposits.json")
    ap.add_argument("--out-withdrawals", default="withdrawals.json")
    args = ap.parse_args()

    addr = args.withdrawal_address.strip().lower()
    if not (addr.startswith("0x") and len(addr) == 42):
        print("Error: invalid 0x address", file=sys.stderr); sys.exit(1)

    # 1) Get validators for this withdrawal address (indices + pubkeys)
    indices, idx_to_pub = fetch_indices_and_pubkeys(addr, limit=args.wc_limit, start_offset=args.wc_offset, beacon_api_key=args.beacon_api_key)
    pubkeys = [idx_to_pub[i] for i in indices if i in idx_to_pub]

    # 2) Fetch and aggregate deposits per day
    deposits_map = fetch_deposits_per_day(pubkeys, batch_size=args.deposit_batch_size, beacon_api_key=args.beacon_api_key)

    # 3) Fetch and aggregate withdrawals per day
    withdrawals_map = fetch_withdrawals_per_day(addr, etherscan_api_key=args.etherscan_api_key, page_size=args.etherscan_page_size)

    # 4) Determine date range to fill zeros
    all_days = []
    if deposits_map: all_days += list(deposits_map.keys())
    if withdrawals_map: all_days += list(withdrawals_map.keys())
    if not all_days:
        # still write zero-length files
        with open(args.out_deposits, "w") as f: json.dump({}, f, indent=2)
        with open(args.out_withdrawals, "w") as f: json.dump({}, f, indent=2)
        print("No deposit/withdrawal activity found; wrote empty files.")
        return

    min_day_observed = min(all_days)
    max_day_observed = max(all_days)

    start_day = args.start_date or min_day_observed
    end_day   = args.end_date   or max_day_observed

    # 5) Zero-fill independently (same range for both so charts align)
    deposits_filled = fill_zeros(deposits_map, start_day, end_day, {"eth": "0", "validators": 0})
    withdrawals_filled = fill_zeros(withdrawals_map, start_day, end_day, {"eth": "0", "validators_exited": 0})

    # 6) Write outputs (sorted by day)
    deposits_sorted = {d: deposits_filled[d] for d in sorted(deposits_filled.keys())}
    withdrawals_sorted = {d: withdrawals_filled[d] for d in sorted(withdrawals_filled.keys())}

    with open(args.out_deposits, "w") as f: json.dump(deposits_sorted, f, indent=2)
    with open(args.out_withdrawals, "w") as f: json.dump(withdrawals_sorted, f, indent=2)

    print(f"Wrote deposits to {args.out_deposits} and withdrawals to {args.out_withdrawals}")
    print(f"Date range: {start_day} → {end_day}")

if __name__ == "__main__":
    main()
