#!/usr/bin/env python3
import json
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import altair as alt
import streamlit as st

# ---------------- Config ----------------
DEPOSITS_PATH = Path("data/deposits.json")
WITHDRAWALS_PATH = Path("data/withdrawals.json")

st.set_page_config(page_title="ETH Staking Dashboard", layout="wide")

# ---------------- Utils ----------------
def parse_day(s):
    # 'YYYY-MM-DD' -> datetime.date
    return datetime.strptime(s, "%Y-%m-%d").date()

def daterange(start_date, end_date):
    cur = start_date
    while cur <= end_date:
        yield cur
        cur += timedelta(days=1)

def load_json(path: Path):
    with path.open() as f:
        return json.load(f)

def decimal_sum(series):
    total = Decimal(0)
    for x in series:
        try:
            total += Decimal(str(x))
        except Exception:
            continue
    return total

# ---------------- Load data ----------------
if not DEPOSITS_PATH.exists() or not WITHDRAWALS_PATH.exists():
    st.error("Missing deposits.json and/or withdrawals.json in project root. Run your data scripts first.")
    st.stop()

deposits = load_json(DEPOSITS_PATH)
withdrawals = load_json(WITHDRAWALS_PATH)

dep_by_day = deposits.get("by_day", {})
wd_by_day  = withdrawals.get("by_day", {})

if not dep_by_day and not wd_by_day:
    st.warning("No daily data found in the JSON files.")
    st.stop()

# Build daily frames
df_dep = (
    pd.DataFrame([
        {"day": parse_day(d), "eth": Decimal(v.get("eth", "0")), "validators": int(v.get("validators", 0))}
        for d, v in dep_by_day.items()
    ])
    if dep_by_day else pd.DataFrame(columns=["day", "eth", "validators"])
)

df_wd = (
    pd.DataFrame([
        {"day": parse_day(d), "eth": Decimal(v.get("eth", "0")), "validators_exited": int(v.get("validators_exited", 0))}
        for d, v in wd_by_day.items()
    ])
    if wd_by_day else pd.DataFrame(columns=["day", "eth", "validators_exited"])
)

# Determine full date range (use min/max from either file)
min_day = min(
    [df_dep["day"].min()] if not df_dep.empty else [None] +
    [df_wd["day"].min()] if not df_wd.empty else [None]
)
max_day = max(
    [df_dep["day"].max()] if not df_dep.empty else [None] +
    [df_wd["day"].max()] if not df_wd.empty else [None]
)

if min_day is None or max_day is None:
    st.warning("Could not determine a valid date range from the inputs.")
    st.stop()

# Zero-fill daily series across the full range
full_days = pd.DataFrame({"day": list(daterange(min_day, max_day))})

df_dep = full_days.merge(df_dep, on="day", how="left").fillna({"eth": Decimal(0), "validators": 0})
df_wd  = full_days.merge(df_wd,  on="day", how="left").fillna({"eth": Decimal(0), "validators_exited": 0})

# Compute active validators per day (cumulative)
df = df_dep.merge(df_wd, on="day", how="left")
df["validators"] = df["validators"].astype(int)
df["validators_exited"] = df["validators_exited"].astype(int)
df["net_validators"] = df["validators"] - df["validators_exited"]
df["active_validators"] = df["net_validators"].cumsum()

# Totals (from files if present; else compute)
try:
    total_eth_deposited = Decimal(str(deposits.get("total_eth_deposited", "0")))
except Exception:
    total_eth_deposited = decimal_sum(df_dep["eth"])

try:
    total_eth_withdrawn = Decimal(str(withdrawals.get("total_eth_withdrawn", "0")))
except Exception:
    total_eth_withdrawn = decimal_sum(df_wd["eth"])

total_staked_eth = total_eth_deposited - total_eth_withdrawn
current_active_validators = int(df["active_validators"].iloc[-1])

# ---------------- UI ----------------
st.title("ETH Staking Dashboard - 0xe3c44d4d25172ef2e0cdb9e09189a8ca4ed878f4")

top = st.container()
with top:
    col1, col2 = st.columns([1.1, 2.4])

    # Left: KPI with hover tooltip for active validators
    kpi_df = pd.DataFrame([{
        "label": f"{total_staked_eth:.4f} ETH",
        "total_staked_eth": float(total_staked_eth),
        "active_validators": current_active_validators
    }])

    kpi_chart = (
        alt.Chart(kpi_df)
        .mark_text(size=42, fontWeight="bold", color="white")  # <-- make it white
        .encode(
            text="label:N",
            tooltip=[
                alt.Tooltip("total_staked_eth:Q", title="Total Staked (ETH)", format=",.4f"),
                alt.Tooltip("active_validators:Q", title="Active Validators", format=",d"),
            ],
        )
        .properties(height=80)
    )

    with col1:
        st.caption("Total Staked (hover for active validators)")
        st.altair_chart(kpi_chart, use_container_width=True)

    # Right: Historical active validators per day
    vis_df = df.copy()
    vis_df["day_ts"] = pd.to_datetime(vis_df["day"])

    line_chart = (
        alt.Chart(vis_df)
        .mark_line()
        .encode(
            x=alt.X("day_ts:T", title="Date"),
            y=alt.Y("active_validators:Q", title="Active Validators"),
            tooltip=[
                alt.Tooltip("day_ts:T", title="Date"),
                alt.Tooltip("active_validators:Q", title="Active Validators", format=",d"),
                alt.Tooltip("validators:Q", title="New Validators (Deposits)", format=",d"),
                alt.Tooltip("validators_exited:Q", title="Exited Validators (Withdrawals)", format=",d"),
            ],
        )
        .properties(height=320)
        .interactive()
    )

    with col2:
        st.caption("Active (Deployed) Validators Over Time")
        st.altair_chart(line_chart, use_container_width=True)

# Footer note (range clarity)
start_str = min_day.strftime("%Y-%m-%d")
end_str = max_day.strftime("%Y-%m-%d")
st.caption(f"Data window: {start_str} → {end_str}. Totals computed from the loaded JSONs.")

# Optional: show raw tables (expanders)
with st.expander("Inspect daily source tables"):
    st.write("Deposits (per day)")
    st.dataframe(df_dep.assign(day=df_dep["day"].astype(str)))
    st.write("Withdrawals (per day)")
    st.dataframe(df_wd.assign(day=df_wd["day"].astype(str)))
    st.write("Derived (active validators per day)")
    st.dataframe(df.assign(day=df["day"].astype(str))[["day", "validators", "validators_exited", "net_validators", "active_validators"]])
