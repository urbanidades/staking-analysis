#!/usr/bin/env python3
import argparse
import json
import sys
import time
from typing import Dict, List, Tuple
import requests

# API Endpoints
WC_BASE = "https://beaconcha.in/api/v1/validator/withdrawalCredentials/{addr}"
DETAILS_URL = "https://beaconcha.in/api/v1/validator"
CONSENSUS_PERF_URL_TMPL = "https://beaconcha.in/api/v1/validator/{ids}/performance"
EXEC_PERF_URL_TMPL      = "https://beaconcha.in/api/v1/validator/{ids}/execution/performance"

# Unit assumptions
GWEI_PER_ETH = 1_000_000_000
WEI_PER_ETH  = 1_000_000_000_000_000_000

SESSION = requests.Session()
SESSION.headers.update({
    "Accept": "application/json",
    "User-Agent": "validator-scraper/1.4 (+https://beaconcha.in)"
})

# --- Beacon timing ---
BEACON_GENESIS_TS = 1606824023        # 2020-12-01T12:00:23Z
SECONDS_PER_EPOCH = 384               # 32 slots * 12s
SECONDS_PER_DAY   = 86400
EPOCH_INF         = 9_223_372_036_854_776_000  # sentinel "infinite" epoch

def _as_int(x, default=0):
    try:
        return int(x)
    except Exception:
        return default

def compute_active_days(v: dict, now_epoch: int) -> float:
    """
    Active time ≈ from activationepoch to min(exitepoch, now) in days.
    If no valid activation, returns 0.0
    Used to annualize APR calculations.
    """
    act = _as_int(v.get("activationepoch"), -1)
    if act < 0:
        return 0.0
    ex  = _as_int(v.get("exitepoch"), EPOCH_INF)
    end_epoch = min(ex, now_epoch)
    if end_epoch <= act:
        return 0.0
    seconds = (end_epoch - act) * SECONDS_PER_EPOCH
    return seconds / SECONDS_PER_DAY

def backoff_sleep(i: int):
    time.sleep(min(2 ** i, 8))

def chunked(seq: List[int], n: int) -> List[List[int]]:
    return [seq[i:i+n] for i in range(0, len(seq), n)]

def fetch_indices_for_withdrawal_address(
    addr: str,
    limit: int = 200,
    start_offset: int = 0,
    api_key: str = None,
    max_pages: int = 10000
) -> Tuple[List[int], Dict[int, str]]:
    """
    Fetch validator indices for a given withdrawal address.
    Address is parsed at runtime.
    """
    params_common = {}
    if api_key:
        params_common["apikey"] = api_key

    idx_to_pubkey: Dict[int, str] = {}
    offset = start_offset
    pages = 0
    retries = 0

    while pages < max_pages:
        params = {**params_common, "limit": limit, "offset": offset}
        url = WC_BASE.format(addr=addr.lower())
        resp = SESSION.get(url, params=params, timeout=30)

        if resp.status_code in (429, 502, 503, 504):
            retries += 1
            backoff_sleep(retries)
            continue
        if not resp.ok:
            raise RuntimeError(f"HTTP {resp.status_code} from {url} with params {params}: {resp.text}")

        retries = 0
        payload = resp.json()
        data = payload.get("data", [])
        if not data:
            break

        for item in data:
            pubkey = item.get("publickey")
            idx = item.get("validatorindex")
            if pubkey is None or idx is None:
                continue
            try:
                idx = int(idx)
            except Exception:
                continue
            idx_to_pubkey[idx] = pubkey

        got = len(data)
        if got < limit:
            break
        offset += limit
        pages += 1
        time.sleep(0.15)

    return sorted(idx_to_pubkey.keys()), idx_to_pubkey

def fetch_validator_details_for_indices(
    indices: List[int],
    batch_size: int = 200,
    api_key: str = None
) -> Dict[int, dict]:
    """POST /api/v1/validator with body {"indicesOrPubkey": "i1,i2,..."}"""
    details: Dict[int, dict] = {}
    params = {}
    if api_key:
        params["apikey"] = api_key

    for batch in chunked(indices, batch_size):
        body = {"indicesOrPubkey": ",".join(str(x) for x in batch)}
        retries = 0
        while True:
            resp = SESSION.post(DETAILS_URL, params=params, json=body, timeout=45)
            if resp.status_code in (429, 502, 503, 504):
                retries += 1
                backoff_sleep(retries)
                continue
            if not resp.ok:
                raise RuntimeError(f"HTTP {resp.status_code} from {DETAILS_URL} body size {len(batch)}: {resp.text}")
            payload = resp.json()
            data = payload.get("data", [])
            for v in data:
                try:
                    idx = int(v.get("validatorindex"))
                except Exception:
                    continue
                details[idx] = v
            break
        time.sleep(0.2)
    return details

def fetch_performance_batch(
    indices: List[int],
    api_key: str = None,
    batch_size: int = 100
) -> Tuple[Dict[int, dict], Dict[int, dict]]:
    """
    GET consensus & execution performance for up to 100 indices per call.
    Returns:
      consensus[idx] = {balance, performance1d, performance7d, performance31d, performance365d,
                        performancetoday, performancetotal, rank7d}
      execution[idx] = {performance1d, performance7d, performance31d, performance365d,
                        performanceTotal}
    """
    params = {}
    if api_key:
        params["apikey"] = api_key

    consensus: Dict[int, dict] = {}
    execution: Dict[int, dict] = {}

    for batch in chunked(indices, batch_size):
        joined = ",".join(str(x) for x in batch)

        # Consensus performance
        retries = 0
        while True:
            url = CONSENSUS_PERF_URL_TMPL.format(ids=joined)
            resp = SESSION.get(url, params=params, timeout=45)
            if resp.status_code in (429, 502, 503, 504):
                retries += 1
                backoff_sleep(retries)
                continue
            if not resp.ok:
                raise RuntimeError(f"HTTP {resp.status_code} from {url}: {resp.text}")
            payload = resp.json()
            for item in payload.get("data", []):
                try:
                    idx = int(item.get("validatorindex"))
                except Exception:
                    continue
                consensus[idx] = {
                    "balance":            int(item.get("balance", 0) or 0),
                    "performance1d":      int(item.get("performance1d", 0) or 0),
                    "performance7d":      int(item.get("performance7d", 0) or 0),
                    "performance31d":     int(item.get("performance31d", 0) or 0),
                    "performance365d":    int(item.get("performance365d", 0) or 0),
                    "performancetoday":   int(item.get("performancetoday", 0) or 0),
                    "performancetotal":   int(item.get("performancetotal", 0) or 0),
                    "rank7d":             int(item.get("rank7d", 0) or 0),
                }
            break

        # Execution performance
        retries = 0
        while True:
            url = EXEC_PERF_URL_TMPL.format(ids=joined)
            resp = SESSION.get(url, params=params, timeout=45)
            if resp.status_code in (429, 502, 503, 504):
                retries += 1
                backoff_sleep(retries)
                continue
            if not resp.ok:
                raise RuntimeError(f"HTTP {resp.status_code} from {url}: {resp.text}")
            payload = resp.json()
            for item in payload.get("data", []):
                try:
                    idx = int(item.get("validatorindex"))
                except Exception:
                    continue
                execution[idx] = {
                    "performance1d":      int(item.get("performance1d", 0) or 0),
                    "performance7d":      int(item.get("performance7d", 0) or 0),
                    "performance31d":     int(item.get("performance31d", 0) or 0),
                    "performance365d":    int(item.get("performance365d", 0) or 0),
                    "performanceTotal":   int(item.get("performanceTotal", 0) or 0),
                }
            break

        time.sleep(0.25)

    return consensus, execution

def classify_counts(details: Dict[int, dict]) -> Tuple[int, int, Dict[str, int]]:
    active = 0
    exited = 0
    status_counts: Dict[str, int] = {}
    for v in details.values():
        status = str(v.get("status", "")).strip().lower() or "unknown"
        status_counts[status] = status_counts.get(status, 0) + 1
        if status.startswith("active"):
            active += 1
        elif status.startswith("exited"):
            exited += 1
    # sort by count desc, then name
    status_counts = dict(sorted(status_counts.items(), key=lambda kv: (-kv[1], kv[0])))
    return active, exited, status_counts

def sum_balances(details: Dict[int, dict]) -> Tuple[int, float]:
    total_gwei = 0
    for v in details.values():
        try:
            total_gwei += int(v.get("balance", 0))
        except Exception:
            continue
    return total_gwei, total_gwei / GWEI_PER_ETH

def count_slashings(details: Dict[int, dict]) -> int:
    return sum(1 for v in details.values() if str(v.get("slashed", "")).lower() == "true" or v.get("slashed") is True)

def sum_total_withdrawals(details: Dict[int, dict]) -> Tuple[int, float]:
    total_withdrawals_gwei = 0
    for v in details.values():
        try:
            total_withdrawals_gwei += int(v.get("total_withdrawals", 0))
        except Exception:
            continue
    return total_withdrawals_gwei, total_withdrawals_gwei / GWEI_PER_ETH

def sum_balances_split(details: Dict[int, dict]) -> Tuple[int, float, int, float]:
    """
    Returns:
      active_balance_gwei, active_balance_eth,
      exited_balance_gwei, exited_balance_eth
    """
    active_gwei = 0
    exited_gwei = 0

    for v in details.values():
        status = str(v.get("status", "")).strip().lower()
        try:
            bal_gwei = int(v.get("balance", 0) or 0)
        except Exception:
            bal_gwei = 0

        # Still in the active set
        if status.startswith("active") or status == "exiting":
            active_gwei += bal_gwei

        # Exited from the active set but funds not fully swept
        elif status.startswith("exited") or status == "withdrawal_possible":
            exited_gwei += bal_gwei

        # We intentionally skip "withdrawal_done" (balance should be 0)

    return (
        active_gwei,
        active_gwei / GWEI_PER_ETH,
        exited_gwei,
        exited_gwei / GWEI_PER_ETH,
    )

def main():
    parser = argparse.ArgumentParser(description="Fetch validators for a withdrawal address; enrich with details and performance.")
    parser.add_argument("address", help="ETH1 withdrawal address (0x...) used in withdrawal credentials")
    parser.add_argument("--limit", type=int, default=200, help="Page size for the withdrawal-credentials listing (max 200).")
    parser.add_argument("--offset", type=int, default=0, help="Starting offset for the withdrawal-credentials listing.")
    parser.add_argument("--batch-size", type=int, default=100, help="POST batch size for /api/v1/validator (max 200).")
    parser.add_argument("--api-key", default=None, help="Optional beaconcha.in API key.")
    parser.add_argument("--out", default=None, help="Optional output JSON file.")
    args = parser.parse_args()

    addr = args.address.strip().lower()
    if not (addr.startswith("0x") and len(addr) == 42):
        print("Error: address must be a 0x-prefixed Ethereum address (length 42).", file=sys.stderr)
        sys.exit(1)

    # 1) Indices + pubkeys
    indices, idx_to_pubkey = fetch_indices_for_withdrawal_address(
        addr=addr,
        limit=args.limit,
        start_offset=args.offset,
        api_key=args.api_key
    )

    if not indices:
        result = {
            "withdrawal_address": addr,
            "validator_count": 0,
            "active_validator_count": 0,
            "exited_validator_count": 0,
            "slashed_validator_count": 0,
            "total_balance_gwei": 0,
            "total_balance_eth": 0.0,
            "total_withdrawals_gwei": 0,
            "total_withdrawals_eth": 0.0,
            "sum_consensus_performancetotal_gwei": 0,
            "sum_consensus_performancetotal_eth": 0.0,
            "sum_execution_performanceTotal_wei": 0,
            "sum_execution_performanceTotal_eth": 0.0,
            "avg_apr_annualized": 0.0,
            "validators": {}
        }
        print(json.dumps(result, indent=2))
        return

    # 2) Full validator details
    details_by_index = fetch_validator_details_for_indices(
        indices=indices,
        batch_size=args.batch_size,
        api_key=args.api_key
    )

    # Ensure pubkey present
    for idx in indices:
        if idx in details_by_index:
            details_by_index[idx].setdefault("pubkey", idx_to_pubkey.get(idx))

    # 3) Performance (consensus + execution)
    consensus_perf, exec_perf = fetch_performance_batch(
        indices=indices,
        api_key=args.api_key,
        batch_size=args.batch_size
    )

    # --- compute now_epoch once for APR calc ---
    now_ts = int(time.time())
    now_epoch = (now_ts - BEACON_GENESIS_TS) // SECONDS_PER_EPOCH

    # Attach per-index performance fields + APR
    for idx in indices:
        c = consensus_perf.get(idx, {})
        e = exec_perf.get(idx, {})

        # Consensus (gwei-based)
        details_by_index.setdefault(idx, {})
        details_by_index[idx]["consensus_balance_gwei"]          = int(c.get("balance", 0) or 0)
        details_by_index[idx]["consensus_performance1d"]         = int(c.get("performance1d", 0) or 0)
        details_by_index[idx]["consensus_performance7d"]         = int(c.get("performance7d", 0) or 0)
        details_by_index[idx]["consensus_performance31d"]        = int(c.get("performance31d", 0) or 0)
        details_by_index[idx]["consensus_performance365d"]       = int(c.get("performance365d", 0) or 0)
        details_by_index[idx]["consensus_performancetoday"]      = int(c.get("performancetoday", 0) or 0)
        details_by_index[idx]["consensus_performancetotal_gwei"] = int(c.get("performancetotal", 0) or 0)
        details_by_index[idx]["consensus_rank7d"]                = int(c.get("rank7d", 0) or 0)

        # Execution (wei-based)
        details_by_index[idx]["execution_performance1d"]         = int(e.get("performance1d", 0) or 0)
        details_by_index[idx]["execution_performance7d"]         = int(e.get("performance7d", 0) or 0)
        details_by_index[idx]["execution_performance31d"]        = int(e.get("performance31d", 0) or 0)
        details_by_index[idx]["execution_performance365d"]       = int(e.get("performance365d", 0) or 0)
        details_by_index[idx]["execution_performanceTotal_wei"]  = int(e.get("performanceTotal", 0) or 0)

        # ---- NEW: Rewards (ETH), active days, annualized APR ----
        cons_gwei = details_by_index[idx]["consensus_performancetotal_gwei"]
        exec_wei  = details_by_index[idx]["execution_performanceTotal_wei"]
        rewards_eth = (cons_gwei / GWEI_PER_ETH) + (exec_wei / WEI_PER_ETH)

        active_days = compute_active_days(details_by_index[idx], now_epoch)
        denom = (active_days / 365.0)
        apr_annualized = (rewards_eth / 32.0) / denom if denom > 0 else 0.0

        details_by_index[idx]["rewards_eth_total"] = round(rewards_eth, 9)
        details_by_index[idx]["active_days"]       = round(active_days, 6)
        details_by_index[idx]["apr_annualized"]    = round(apr_annualized, 9)

    # Aggregates
    total = len(details_by_index)
    active, exited, status_counts = classify_counts(details_by_index)
    total_bal_gwei, total_bal_eth = sum_balances(details_by_index)
    active_bal_gwei, active_bal_eth, exited_bal_gwei, exited_bal_eth = sum_balances_split(details_by_index)
    slashed_count = count_slashings(details_by_index)
    total_wd_gwei, total_wd_eth = sum_total_withdrawals(details_by_index)

    # Performance total sums
    sum_consensus_total_gwei = sum(v.get("consensus_performancetotal_gwei", 0) for v in details_by_index.values())
    sum_exec_total_wei       = sum(v.get("execution_performanceTotal_wei", 0)    for v in details_by_index.values())

    # ---- NEW: APR aggregate (validators with active_days > 0) ----
    apr_vals = [v.get("apr_annualized", 0.0) for v in details_by_index.values() if v.get("active_days", 0) > 0]
    avg_apr_annualized = (sum(apr_vals) / len(apr_vals)) if apr_vals else 0.0

    result = {
        "withdrawal_address": addr,
        "validator_count": total,
        "active_validator_count": active,
        "exited_validator_count": exited,
        "slashed_validator_count": slashed_count,

        "total_balance_gwei": total_bal_gwei,
        "total_balance_eth": round(total_bal_eth, 9),

        # Split balances
        "active_balance_gwei": active_bal_gwei,
        "active_balance_eth": round(active_bal_eth, 9),
        "exited_balance_gwei": exited_bal_gwei,
        "exited_balance_eth": round(exited_bal_eth, 9),

        "total_withdrawals_gwei": total_wd_gwei,
        "total_withdrawals_eth": round(total_wd_eth, 9),

        "sum_consensus_performancetotal_gwei": sum_consensus_total_gwei,
        "sum_consensus_performancetotal_eth": round(sum_consensus_total_gwei / GWEI_PER_ETH, 9),
        "sum_execution_performanceTotal_wei": sum_exec_total_wei,
        "sum_execution_performanceTotal_eth": round(sum_exec_total_wei / WEI_PER_ETH, 9),

        "avg_apr_annualized": round(avg_apr_annualized, 9),

        "status_counts": status_counts,
        "validators": {str(k): v for k, v in sorted(details_by_index.items(), key=lambda kv: kv[0])}
    }

    if args.out:
        with open(args.out, "w") as f:
            json.dump(result, f, indent=2)
        print(f"Wrote {total} validators to {args.out}")
    else:
        print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
