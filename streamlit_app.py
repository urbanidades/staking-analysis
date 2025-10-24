#!/usr/bin/env python3
import json
from decimal import Decimal
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import altair as alt
import streamlit as st

# ---------------- Paths ----------------
VALIDATORS_PATH  = Path("data/validators.json")
DEPOSITS_PATH    = Path("data/deposits.json")
WITHDRAWALS_PATH = Path("data/withdrawals.json")

st.set_page_config(page_title="Staking Analysis: 0xe3c44d4d25172ef2e0cdb9e09189a8ca4ed878f4", layout="wide")

# --------- Theme toggle ----------
if "theme_dark" not in st.session_state:
    st.session_state["theme_dark"] = False

st.sidebar.markdown("### Appearance")
st.session_state["theme_dark"] = st.sidebar.toggle("Dark mode", value=st.session_state["theme_dark"])

IS_DARK = st.session_state.get("theme_dark", False)

if IS_DARK:
    TEXT_COLOR        = "#EAEFF4"
    AXIS_TEXT_COLOR   = "#EAEFF4"
    LEGEND_TEXT_COLOR = "#EAEFF4"
    BG_COLOR          = "#0E1117"
    CARD_BG           = "#141A22"
    CHART_BG          = "#141A22"
    BORDER_COLOR      = "#2A2F36"
    GRID_COLOR        = "#2A2F36"
    DOMAIN_COLOR      = "#3A4048"
    COLOR_ACCENT      = "#1F77B4"
    PALETTE_CAT       = ["#6BAED6","#FDAE6B","#74C476","#E15759","#9E77B2",
                         "#F1A340","#E377C2","#9CA3AF","#BCBD22","#17BECF"]
else:
    TEXT_COLOR        = "#1A1D21"
    AXIS_TEXT_COLOR   = "#1A1D21"  
    LEGEND_TEXT_COLOR = "#111111"   
    BG_COLOR          = "#FFFFFF"
    CARD_BG           = "#ECEFF3"   
    CHART_BG          = "#ECEFF3"  
    BORDER_COLOR      = "#D0D5DC"
    GRID_COLOR        = "#DEE3EA"
    DOMAIN_COLOR      = "#C5CBD3"
    COLOR_ACCENT      = "#1F77B4"
    PALETTE_CAT       = ["#1F77B4","#FF7F0E","#2CA02C","#D62728","#9467BD",
                         "#8C564B","#E377C2","#7F7F7F","#BCBD22","#17BECF"]


# Global page + sidebar styling
st.markdown(f"""
<style>
html, body, [data-testid="stAppViewContainer"] {{
  background-color: {BG_COLOR} !important;
  color: {TEXT_COLOR} !important;
}}
div[data-testid="stHeader"] {{ background: transparent !important; }}
section[data-testid="stSidebar"] {{ color: {TEXT_COLOR} !important; }}
/* Center Vega-Lite canvases */
div[data-testid="stVegaLiteChart"] {{
  display:flex; justify-content:center;
}}
</style>
""", unsafe_allow_html=True)

def apply_chart_theme(c: alt.Chart) -> alt.Chart:
    """Consistent Altair theming in both modes."""
    return (
        c.configure(background=CHART_BG)    
         .configure_view(stroke=None)             
         .configure_range(category=PALETTE_CAT)   
         .configure_legend(
             labelColor=LEGEND_TEXT_COLOR,
             titleColor=LEGEND_TEXT_COLOR,
             symbolSize=220
         )
         .configure_axis(
             labelColor=AXIS_TEXT_COLOR,
             titleColor=AXIS_TEXT_COLOR,
             gridColor=GRID_COLOR,
             domainColor=DOMAIN_COLOR
         )
         .configure_title(color=AXIS_TEXT_COLOR)
         .configure_header(labelColor=AXIS_TEXT_COLOR, titleColor=AXIS_TEXT_COLOR)  
         .configure_text(color=AXIS_TEXT_COLOR)   
    )

def render_chart(c: alt.Chart):
    st.altair_chart(apply_chart_theme(c), use_container_width=True, theme=None)



st.markdown("""
<style>
div[data-testid="stVegaLiteChart"] {
  display: flex;
  justify-content: center;   /* center the chart canvas */
}
</style>
""", unsafe_allow_html=True)



# Helpers 
def load_json(path: Path):
    with path.open() as f:
        return json.load(f)

def parse_day(s: str):
    return datetime.strptime(s, "%Y-%m-%d").date()

def daterange(start_date, end_date):
    cur = start_date
    while cur <= end_date:
        yield cur
        cur += timedelta(days=1)

def dec(x, default="0"):
    try:
        return Decimal(str(x))
    except Exception:
        return Decimal(default)

def card(title: str, body_html: str | None = None, chart: alt.Chart | None = None, height_px: int = 420):
    with st.container(border=False):
        st.markdown(
            f"<div style='background:{CARD_BG};border:1px solid {BORDER_COLOR};"
            f"border-radius:8px;padding:12px 12px 6px 12px;'>",
            unsafe_allow_html=True,
        )
        st.markdown(
            f"<div style='font-size:30px;font-weight:1000;margin-bottom:10px;"
            f"text-align:center;color:{TEXT_COLOR};'>{title}</div>",
            unsafe_allow_html=True,
        )
        if chart is not None:
            render_chart(chart)  
        else:
            html = (
                f"<div style='height:{height_px - 56}px;display:flex;align-items:center;"
                f"justify-content:center;flex-direction:column;text-align:center;color:{TEXT_COLOR};'>"
                f"{body_html or ''}</div>"
            )
            st.markdown(html, unsafe_allow_html=True)
        st.markdown("</div>", unsafe_allow_html=True)





OUTER_R = 130
INNER_R = 104
CANVAS  = 360  

def donut_chart(df, angle_field, color_field, legend_title, legend_columns=None, center_text: str | None = None):
    if legend_columns is None:
        try:
            legend_columns = int(df[color_field].nunique())
        except Exception:
            legend_columns = 2

    base = (
        alt.Chart(df)
        .mark_arc(outerRadius=OUTER_R, innerRadius=INNER_R, cornerRadius=2, padAngle=0.01)
        .encode(
            theta=alt.Theta(f"{angle_field}:Q", stack=True, title=None),
            color=alt.Color(
                f"{color_field}:N",
                legend=alt.Legend(
                    title=legend_title,
                    orient="bottom",
                    direction="horizontal",
                    columns=legend_columns,
                    labelFontSize=15,
                    titleFontSize=15,
                    symbolSize=220,
                ),
            ),
            tooltip=[
                alt.Tooltip(f"{color_field}:N", title=legend_title.rstrip("s")),
                alt.Tooltip(f"{angle_field}:Q", title="Value", format=",.4f"),
                alt.Tooltip("percent:Q", title="Share", format=".1%"),
            ],
        )
        .properties(width=CANVAS, height=CANVAS) 
        .configure_view(stroke=None)
    )

    if center_text is None:
        return base

    center = (
        alt.Chart(pd.DataFrame({"text": [center_text]}))
        .mark_text(align="center", baseline="middle", fontSize=26, fontWeight="bold")
        .encode(text="text:N", x=alt.value(CANVAS / 2), y=alt.value(CANVAS / 2))
    )

    return base + center





# Load inputs 
missing = [str(p) for p in [VALIDATORS_PATH, DEPOSITS_PATH, WITHDRAWALS_PATH] if not p.exists()]
if missing:
    st.error(f"Missing file(s): {', '.join(missing)}")
    st.stop()

validators = load_json(VALIDATORS_PATH)
deposits   = load_json(DEPOSITS_PATH)
withdraws  = load_json(WITHDRAWALS_PATH)

deposits_by_day = deposits.get("by_day", {})
withdrawals_by_day  = withdraws.get("by_day", {})

# Lifetime metrics (validators.json)
total_validators  = int(validators.get("validator_count", 0))
active_validators = int(validators.get("active_validator_count", 0))
exited_validators = int(validators.get("exited_validator_count", 0))

active_eth  = dec(validators.get("active_balance_eth", 0))
exited_eth  = dec(validators.get("exited_balance_eth", 0))
total_staked_eth = active_eth + exited_eth

cl_rewards_eth = dec(validators.get("sum_consensus_performancetotal_eth", 0))
el_rewards_eth = dec(validators.get("sum_execution_performanceTotal_eth", 0))
total_rewards_eth = cl_rewards_eth + el_rewards_eth

slashed_events = int(validators.get("slashed_validator_count", 0))

st.title("Staking Analysis: 0xe3c44d4d25172ef2e0cdb9e09189a8ca4ed878f4")

# Subtitle
st.markdown(
    "<div style='text-align:left; font-size:40px; font-weight:900; "
    "margin-top:50px; margin-bottom:6px; letter-spacing:.2px;'>Lifetime Metrics</div>",
    unsafe_allow_html=True,
)
st.divider()


# Card 1: Validators (pie)
df_validators = pd.DataFrame([
    {"bucket": "Active", "count": active_validators},
    {"bucket": "Exited", "count": exited_validators},
])
total_validators = df_validators["count"].sum()
df_validators["percent"] = (df_validators["count"] / total_validators) if total_validators > 0 else 0.0
chart_validators = donut_chart(df_validators, "count", "bucket", "Validators")
card(f"Validators: {total_validators:,}", chart=chart_validators)


# Card 2: Staked ETH (pie)
df_staked = pd.DataFrame([
    {"bucket": "Active", "eth": float(active_eth)},
    {"bucket": "Exited (not fully withdrawn)", "eth": float(exited_eth)},
])
total_staked_float = df_staked["eth"].sum()
df_staked["percent"] = (df_staked["eth"] / total_staked_float) if total_staked_float > 0 else 0.0
chart_staked = donut_chart(df_staked, "eth", "bucket", "Staked ETH")
card(f"Current Staked ETH: {total_staked_eth:.4f}", chart=chart_staked)

# Card 3: Rewards (pie)
df_rewards = pd.DataFrame([
    {"layer": "Consensus Layer", "eth": float(cl_rewards_eth)},
    {"layer": "Execution Layer", "eth": float(el_rewards_eth)},
])
total_rewards_float = df_rewards["eth"].sum()
df_rewards["percent"] = (df_rewards["eth"] / total_rewards_float) if total_rewards_float > 0 else 0.0
chart_rewards = donut_chart(df_rewards, "eth", "layer", "Lifetime Rewards")
card(f"Rewards: {total_rewards_eth:.4f} ETH", chart=chart_rewards)

# Card: Slashing (left) + APR (right)
col_left, col_right = st.columns(2, gap="large")

with col_left:
    slashed_html = f"<span style='font-size:96px;font-weight:800;line-height:1'>{slashed_events:,}</span>"
    card("Lifetime Slashing Events", body_html=slashed_html)

with col_right:
    apr_frac = float(validators.get("avg_apr_annualized", 0.0))
    apr_html = f"<span style='font-size:96px;font-weight:800;line-height:1'>{apr_frac*100:.2f}%</span>"
    card("APR (Annualized)", body_html=apr_html)


# Subtitle
st.markdown(
    "<div style='text-align:left; font-size:40px; font-weight:900; "
    "margin-top:50px; margin-bottom:6px; letter-spacing:.2px;'>Flow Analysis</div>",
    unsafe_allow_html=True,
)
st.divider()

# Card 5: Staked Balance Progression (cumulative)
# Build daily frames
df_deposits = (
    pd.DataFrame([{"day": parse_day(d), "deposits_eth": float(dec(v.get("eth", "0")))}
                  for d, v in deposits_by_day.items()])
    if deposits_by_day else pd.DataFrame(columns=["day", "deposits_eth"])
)
df_withdrawals = (
    pd.DataFrame([{"day": parse_day(d), "withdrawals_eth": float(dec(v.get("eth", "0")))}
                  for d, v in withdrawals_by_day.items()])
    if withdrawals_by_day else pd.DataFrame(columns=["day", "withdrawals_eth"])
)


if not (df_deposits.empty and df_withdrawals.empty):
    # date range
    mins, maxs = [], []
    if not df_deposits.empty:
        mins.append(df_deposits["day"].min()); maxs.append(df_deposits["day"].max())
    if not df_withdrawals.empty:
        mins.append(df_withdrawals["day"].min());  maxs.append(df_withdrawals["day"].max())
    min_day = min(mins); max_day = max(maxs)

    # zero-fill
    full = pd.DataFrame({"day": list(daterange(min_day, max_day))})
    df_deposits = full.merge(df_deposits, on="day", how="left").fillna({"deposits_eth": 0.0})
    df_withdrawals  = full.merge(df_withdrawals,  on="day", how="left").fillna({"withdrawals_eth": 0.0})

    # merge & compute cumulative staked balance
    df = df_deposits.merge(df_withdrawals, on="day", how="left")
    df["day_ts"] = pd.to_datetime(df["day"])
    df = df.sort_values("day_ts")
    df["net_daily_eth"] = df["deposits_eth"] - df["withdrawals_eth"]
    df["staked_cumulative_eth"] = df["net_daily_eth"].cumsum()

    # line chart (funding state history)
    staked_line = (
        alt.Chart(df)
        .mark_line(point=False, size=6, color=COLOR_ACCENT)
        .encode(
            x=alt.X("day_ts:T", title="Date"),
            y=alt.Y("staked_cumulative_eth:Q", title="Staked Balance (ETH)"),
            tooltip=[
                alt.Tooltip("day_ts:T", title="Date"),
                alt.Tooltip("staked_cumulative_eth:Q", title="Staked", format=",.4f"),
            ],
        )
        .properties(width=1000, height=360)
    )

    card("Staked Balance Progression (Deposits − Withdrawals, cumulative)", chart=staked_line)
else:
    st.info("No daily deposits/withdrawals data available.")


# Card 6: Daily Deposits (select year; full-year daily bars)
# Build deposits-only DF from deposits.json
df_deposits_only = (
    pd.DataFrame(
        [{"day": parse_day(d), "deposits_eth": float(dec(v.get("eth", "0")))}
         for d, v in deposits_by_day.items()]
    )
    if deposits_by_day else pd.DataFrame(columns=["day", "deposits_eth"])
)

if df_deposits_only.empty:
    st.info("No deposits data available.")
else:
    # Add helpers
    df_deposits_only["day_ts"] = pd.to_datetime(df_deposits_only["day"])
    df_deposits_only["year"] = df_deposits_only["day_ts"].dt.year

    # Year options: most recent first
    years_desc = sorted(df_deposits_only["year"].unique(), reverse=True)
    sel_year = st.selectbox("Deposits — select year:", years_desc, index=0, key="dep_year_select")

    # Build full list of days in selected year (zero-fill)
    start_date = datetime(sel_year, 1, 1).date()
    end_date   = datetime(sel_year + 1, 1, 1).date() - timedelta(days=1)
    all_days = pd.DataFrame({"day": list(daterange(start_date, end_date))})

    # Filter deposits for selected year and merge to full day list
    year_data = df_deposits_only[df_deposits_only["year"] == sel_year][["day", "deposits_eth"]]
    df_year = all_days.merge(year_data, on="day", how="left").fillna({"deposits_eth": 0.0})
    df_year["day_ts"] = pd.to_datetime(df_year["day"])

    # Estimated new validators from ETH/32
    df_year["new_validators_est"] = df_year["deposits_eth"] / 32.0

    # Daily bars across the year
    dep_bars_year_daily = (
        alt.Chart(df_year)
        .mark_bar()
        .encode(
            x=alt.X("day_ts:T", title="Date", axis=alt.Axis(format="%b", tickCount="month")),
            y=alt.Y("deposits_eth:Q", title="Deposits (ETH/day)"),
            tooltip=[
                alt.Tooltip("day_ts:T", title="Date"),
                alt.Tooltip("deposits_eth:Q", title="Deposits (ETH)", format=",.4f"),
                alt.Tooltip("new_validators_est:Q", title="New validators (ETH/32)", format=",.2f"),
            ],
        )
        .properties(width=1000, height=320)
    )

    card(f"Daily Deposits — {sel_year}", chart=dep_bars_year_daily)


# Card 7: Daily Withdrawals < 32 ETH (select year)
df_withdrawals_below32 = (
    pd.DataFrame(
        [{"day": parse_day(d), "withdrawals_eth_below_32": float(dec(v.get("eth_below_32", "0")))}
         for d, v in withdrawals_by_day.items()]
    )
    if withdrawals_by_day else pd.DataFrame(columns=["day", "withdrawals_eth_below_32"])
)

if df_withdrawals_below32.empty:
    st.info("No withdrawals data available.")
else:
    # Helpers
    df_withdrawals_below32["day_ts"] = pd.to_datetime(df_withdrawals_below32["day"])
    df_withdrawals_below32["year"] = df_withdrawals_below32["day_ts"].dt.year

    # Year options
    years_desc_wd = sorted(df_withdrawals_below32["year"].unique(), reverse=True)
    sel_year_withdrawals = st.selectbox("Withdrawals < 32 ETH — select year:", years_desc_wd, index=0, key="wd_year_select")

    # Full list of days in selected year (zero-fill)
    start_date_withdrawals = datetime(sel_year_withdrawals, 1, 1).date()
    end_date_withdrawals   = datetime(sel_year_withdrawals + 1, 1, 1).date() - timedelta(days=1)
    all_days_wd = pd.DataFrame({"day": list(daterange(start_date_withdrawals, end_date_withdrawals))})

    # Merge selected year's withdrawals <32 with full day list
    year_data_withdrawals = df_withdrawals_below32[df_withdrawals_below32["year"] == sel_year_withdrawals][["day", "withdrawals_eth_below_32"]]
    df_withdrawals_year = all_days_wd.merge(year_data_withdrawals, on="day", how="left").fillna({"withdrawals_eth_below_32": 0.0})
    df_withdrawals_year["day_ts"] = pd.to_datetime(df_withdrawals_year["day"])

    # Daily bars across the year
    withdrawals_bars_year_daily = (
        alt.Chart(df_withdrawals_year)
        .mark_bar()
        .encode(
            x=alt.X("day_ts:T", title="Date", axis=alt.Axis(format="%b", tickCount="month")),
            y=alt.Y("withdrawals_eth_below_32:Q", title="Withdrawals < 32 ETH (per day)"),
            tooltip=[
                alt.Tooltip("day_ts:T", title="Date"),
                alt.Tooltip("withdrawals_eth_below_32:Q", title="< 32 ETH", format=",.4f"),
            ],
        )
        .properties(width=1000, height=320)
    )

    card(f"Daily Withdrawals < 32 ETH — {sel_year_withdrawals}", chart=withdrawals_bars_year_daily)

# Card 8: Daily Withdrawls - Validator Exits (≥ 32 ETH; select year; full-year daily bars)
df_withdrawals_above32 = (
    pd.DataFrame(
        [{
            "day": parse_day(d),
            "withdrawals_eth_above_32": float(dec(v.get("eth_above_32", "0"))),
            "validators_exited": int(v.get("validators_exited", 0))
        } for d, v in withdrawals_by_day.items()]
    )
    if withdrawals_by_day else pd.DataFrame(columns=["day", "withdrawals_eth_above_32", "validators_exited"])
)

if df_withdrawals_above32.empty:
    st.info("No ≥ 32 ETH withdrawals data available.")
else:
    # Helpers
    df_withdrawals_above32["day_ts"] = pd.to_datetime(df_withdrawals_above32["day"])
    df_withdrawals_above32["year"] = df_withdrawals_above32["day_ts"].dt.year

    # Year options
    years_desc_exits = sorted(df_withdrawals_above32["year"].unique(), reverse=True)
    sel_year_exits = st.selectbox(
        "Validator Exits (≥ 32 ETH) — select year:",
        years_desc_exits,
        index=0,
        key="wd_exits_year_select"
    )

    # Full list of days in selected year (zero-fill)
    start_date_exits = datetime(sel_year_exits, 1, 1).date()
    end_date_exits   = datetime(sel_year_exits + 1, 1, 1).date() - timedelta(days=1)
    all_days_exits = pd.DataFrame({"day": list(daterange(start_date_exits, end_date_exits))})

    # Merge selected year's ≥32 ETH withdrawals with full day list
    year_data_exits = df_withdrawals_above32[df_withdrawals_above32["year"] == sel_year_exits][["day", "withdrawals_eth_above_32", "validators_exited"]]
    df_year_exits = (
        all_days_exits
        .merge(year_data_exits, on="day", how="left")
        .fillna({"withdrawals_eth_above_32": 0.0, "validators_exited": 0})
    )
    df_year_exits["day_ts"] = pd.to_datetime(df_year_exits["day"])

    # Daily bars across the year (≥32 ETH only)
    withdrawals_exits_bars_year_daily = (
        alt.Chart(df_year_exits)
        .mark_bar()
        .encode(
            x=alt.X("day_ts:T", title="Date", axis=alt.Axis(format="%b", tickCount="month")),
            y=alt.Y("withdrawals_eth_above_32:Q", title="Withdrawals ≥ 32 ETH (per day)"),
            tooltip=[
                alt.Tooltip("day_ts:T", title="Date"),
                alt.Tooltip("withdrawals_eth_above_32:Q", title="≥ 32 ETH", format=",.4f"),
                alt.Tooltip("validators_exited:Q", title="Validator exits"),
            ],
        )
        .properties(width=1000, height=320)
    )

    card(f"Daily Withdrawls - Validator Exits — {sel_year_exits}", chart=withdrawals_exits_bars_year_daily)

# Source tables (collapsed)
st.markdown(
    "<div style='text-align:center; font-size:40px; font-weight:600; "
    "margin-top: 50px; margin-bottom:6px; letter-spacing:.2px;'>Source Tables</div>",
    unsafe_allow_html=True,
)
st.divider()

# ---------- Validators table ----------
with st.expander("Validators — source table", expanded=False):
    vmap = validators.get("validators", {})
    if not vmap:
        st.info("No validators in validators.json")
    else:
        df_validator = pd.DataFrame.from_dict(vmap, orient="index")
        df_validator.index.name = "_validator_index_key"
        df_validator.reset_index(inplace=True)

        # Keep exactly one 'validatorindex'
        if "validatorindex" in df_validator.columns:
            df_validator.drop(columns=["_validator_index_key"], inplace=True)
        else:
            df_validator.rename(columns={"_validator_index_key": "validatorindex"}, inplace=True)

        # Safe int for validatorindex
        df_validator["validatorindex"] = pd.to_numeric(df_validator["validatorindex"], errors="coerce").fillna(0).astype(int)

        # ---- Guard against Arrow int64 overflow ----
        INT64_MAX = 9223372036854775807  # 2^63 - 1
        SENTINEL_MIN = 9223372036854775800  # beaconcha.in "infinite"

        def safe_stringify_bigints(series: pd.Series, threshold: int = INT64_MAX) -> pd.Series:
            def _one(x):
                try:
                    xi = int(str(x))
                except Exception:
                    return x
                return "∞" if xi >= threshold else str(xi)
            return series.map(_one)

        # 1) Force known epoch fields to strings
        epoch_cols = [
            "activationeligibilityepoch",
            "activationepoch",
            "exitepoch",
            "withdrawableepoch",
        ]
        for col in epoch_cols:
            if col in df_validator.columns:
                # use sentinel threshold so anything >= sentinel displays as ∞
                df_validator[col] = safe_stringify_bigints(df_validator[col], threshold=SENTINEL_MIN)

        # 2) Inspect other numeric columns for int64 overflow, convert to string if needed
        for col in df_validator.columns:
            if col in ("validatorindex",): 
                continue
            s = df_validator[col]
            if s.dtype == "object" or pd.api.types.is_integer_dtype(s) or pd.api.types.is_float_dtype(s):
                try:
                    vals = pd.to_numeric(s, errors="coerce")
                    if (vals.dropna() >= INT64_MAX).any():
                        df_validator[col] = safe_stringify_bigints(s, threshold=INT64_MAX)
                except Exception:
                    pass

        # Helpers
        def to_num(series, div=1.0):
            return pd.to_numeric(series, errors="coerce").fillna(0.0) / div

        if "balance" in df_validator.columns:
            df_validator["balance_eth"] = to_num(df_validator["balance"], 1e9)
        if "total_withdrawals" in df_validator.columns:
            df_validator["total_withdrawals_eth"] = to_num(df_validator["total_withdrawals"], 1e9)
        if "consensus_performancetotal_gwei" in df_validator.columns:
            df_validator["consensus_rewards_eth"] = to_num(df_validator["consensus_performancetotal_gwei"], 1e9)
        if "execution_performanceTotal_wei" in df_validator.columns:
            df_validator["execution_rewards_eth"] = to_num(df_validator["execution_performanceTotal_wei"], 1e18)

        if "rewards_eth_total" not in df_validator.columns:
            if {"consensus_rewards_eth", "execution_rewards_eth"} <= set(df_validator.columns):
                df_validator["rewards_eth_total"] = df_validator["consensus_rewards_eth"] + df_validator["execution_rewards_eth"]

        if "apr_annualized" in df_validator.columns:
            df_validator["apr_annualized_pct"] = (
                pd.to_numeric(df_validator["apr_annualized"], errors="coerce").fillna(0.0) * 100.0
            )

        # Column order
        wanted = [
            "validatorindex", "status", "slashed",
            "balance_eth", "active_days", "rewards_eth_total", "apr_annualized_pct",
            "total_withdrawals_eth",
            "pubkey", "withdrawalcredentials",
            "activationeligibilityepoch", "activationepoch", "exitepoch", "withdrawableepoch",
        ]
        cols = [c for c in wanted if c in df_validator.columns] + [c for c in df_validator.columns if c not in wanted]
        df_validator = df_validator[cols].sort_values("validatorindex", ascending=True)

        st.dataframe(df_validator, use_container_width=True)




#  Daily deposits & withdrawals table 
with st.expander("Daily deposits & withdrawals — source table", expanded=False):
    # Build frames from JSON maps
    df_deposit_src = (
        pd.DataFrame([{"day": d, **v} for d, v in deposits_by_day.items()])
        if deposits_by_day else pd.DataFrame(columns=["day", "eth", "validators"])
    )
    df_withdrawals_src = (
        pd.DataFrame([{"day": d, **v} for d, v in withdrawals_by_day.items()])
        if withdrawals_by_day else pd.DataFrame(columns=["day", "eth", "eth_below_32", "eth_above_32",
                                                "validators_exited", "avg_eth_excl_32",
                                                "withdrawals_excl_32", "min_eth_excl_32",
                                                "max_eth_excl_32", "median_eth_excl_32"])
    )

    if df_deposit_src.empty and df_withdrawals_src.empty:
        st.info("No daily flow data.")
    else:
        def numcol(df, col):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

        # Deposits
        if not df_deposit_src.empty:
            numcol(df_deposit_src, "eth")
            if "validators" in df_deposit_src.columns:
                df_deposit_src["validators"] = pd.to_numeric(df_deposit_src["validators"], errors="coerce").fillna(0).astype(int)
            df_deposit_src = df_deposit_src.rename(columns={"eth": "deposits_eth", "validators": "validators_deposited"})

        # Withdrawals
        if not df_withdrawals_src.empty:
            for c in ["eth", "eth_below_32", "eth_above_32", "avg_eth_excl_32",
                      "min_eth_excl_32", "max_eth_excl_32", "median_eth_excl_32"]:
                numcol(df_withdrawals_src, c)
            if "validators_exited" in df_withdrawals_src.columns:
                df_withdrawals_src["validators_exited"] = pd.to_numeric(df_withdrawals_src["validators_exited"], errors="coerce").fillna(0).astype(int)
            df_withdrawals_src = df_withdrawals_src.rename(columns={"eth": "withdrawals_eth"})

        # Merge on day (string YYYY-MM-DD), compute net + cumulative
        df_daily = None
        if df_deposit_src.empty:
            df_daily = df_withdrawals_src.copy()
        elif df_withdrawals_src.empty:
            df_daily = df_deposit_src.copy()
        else:
            df_daily = pd.merge(df_deposit_src, df_withdrawals_src, on="day", how="outer")

        # Fill missing columns with zeros
        for c in ["deposits_eth", "validators_deposited",
                  "withdrawals_eth", "eth_below_32", "eth_above_32",
                  "validators_exited", "avg_eth_excl_32",
                  "min_eth_excl_32", "max_eth_excl_32", "median_eth_excl_32"]:
            if c not in df_daily.columns:
                df_daily[c] = 0.0

        # Types + ordering
        df_daily["day_ts"] = pd.to_datetime(df_daily["day"])
        df_daily = df_daily.sort_values("day_ts")
        df_daily["net_eth"] = df_daily["deposits_eth"] - df_daily["withdrawals_eth"]
        df_daily["staked_cumulative_eth"] = df_daily["net_eth"].cumsum()

        out_cols = [
            "day", "deposits_eth", "validators_deposited",
            "withdrawals_eth", "eth_below_32", "eth_above_32", "validators_exited",
            "net_eth", "staked_cumulative_eth",
            "avg_eth_excl_32", "min_eth_excl_32", "median_eth_excl_32", "max_eth_excl_32",
        ]
        df_daily = df_daily[out_cols]

        st.dataframe(df_daily, use_container_width=True)
