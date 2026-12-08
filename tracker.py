import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
import gspread
import altair as alt
import json
import os
import re
import io
import uuid
from datetime import date, datetime, timedelta, time as dtime
from zoneinfo import ZoneInfo

# Screenshot OCR is optional: the app still runs if Tesseract isn't installed.
try:
    import pytesseract
    from PIL import Image, ImageOps
    OCR_IMPORTS_OK = True
except Exception:
    OCR_IMPORTS_OK = False

# =====================================================================
#  CONSTANTS
# =====================================================================
APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = next((os.path.join(APP_DIR, f) for f in ("logo.png", "logo.jpg", "logo.jpeg")
                  if os.path.exists(os.path.join(APP_DIR, f))), None)

NY = ZoneInfo("America/New_York")
SETTLE_AFTER = dtime(16, 30)      # expirations settle only after the US close (+ buffer)
TAKE_PROFIT = 0.50                # flag open contracts once 50% of max profit is captured
CSP, CC = "Cash-Secured Put", "Covered Call"
STRATEGIES = [CSP, CC]
STATUSES = ["Open", "Closed", "Assigned", "Rolled", "Expired"]
REALIZED = ["Closed", "Expired", "Assigned", "Rolled"]
DATE_COLS = ['Open Date', 'Expiration Date', 'Close Date']
NUM_COLS = ['Strike Price', 'Premium Collected', 'Cost Basis', 'P&L']
BASE_COLS = ['Open Date', 'Ticker', 'Strategy', 'Strike Price', '# Contracts',
             'Premium Collected', 'Cost Basis', 'Expiration Date', 'Status',
             'Close Date', 'P&L', 'Notes', 'Trade ID', 'Rolled From']
MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

# All "today" logic runs on New York time: that's when options trade and expire.
NOW_NY = datetime.now(NY)
TODAY_D = NOW_NY.date()
today = pd.Timestamp(TODAY_D)

st.set_page_config(page_title="Wheel Strategy Log", page_icon=LOGO_PATH or "🛞", layout="wide")
if LOGO_PATH:
    st.logo(LOGO_PATH)

# =====================================================================
#  BRAND STYLING (dark + #A9CDE7)
# =====================================================================
st.markdown("""
<style>
/* ---------- layout ---------- */
.block-container {padding-top: 4.2rem; padding-bottom: 5rem; max-width: 1100px;}
@media (max-width: 640px){ .block-container {padding-left: .8rem; padding-right: .8rem;} }
hr {border-color: rgba(169,205,231,.10) !important;}
footer {visibility: hidden;}
.num, .kpi-value, .tv, .hold-row b, .chip, .cyc-row b, .exp-card {font-variant-numeric: tabular-nums;}

/* ---------- brand header ---------- */
.brand{display:flex; flex-direction:column; line-height:1.15;}
.brand-name{font-size:.72rem; letter-spacing:.14em; text-transform:uppercase; color:#8CA3B8; font-weight:600;}
.brand-title{font-size:1.55rem; font-weight:800; color:#E8EDF2; letter-spacing:-.01em;}
.section-title{font-size:.74rem; letter-spacing:.12em; text-transform:uppercase; color:#8CA3B8;
               font-weight:700; margin:18px 0 8px 0;}

/* ---------- KPI cards ---------- */
.hero-grid{display:grid; grid-template-columns:repeat(auto-fit, minmax(230px, 1fr)); gap:12px; margin:6px 0 12px 0;}
.kpi-hero{background:linear-gradient(180deg,#17202B 0%,#10161E 100%); border:1px solid rgba(169,205,231,.20);
          border-radius:16px; padding:16px 18px;}
.kpi-hero .kpi-value{font-size:2rem;}
.kpi-sub{font-size:.78rem; color:#8CA3B8; margin-top:6px;}
.kpi-grid{display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:10px; margin:4px 0 10px 0;}
.kpi{background:#11171F; border:1px solid rgba(169,205,231,.12); border-radius:14px; padding:11px 14px;}
.kpi-label{font-size:.66rem; letter-spacing:.09em; text-transform:uppercase; color:#8CA3B8; font-weight:600;
           margin-bottom:5px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;}
.kpi-value{font-size:1.3rem; font-weight:700; line-height:1.1;}
.pos, b.pos, span.pos{color:#4ADE80 !important;} .neg, b.neg, span.neg{color:#F87171 !important;}
.accent, b.accent{color:#A9CDE7 !important;} .neutral{color:#E8EDF2;} .warn{color:#FBBF24;}

/* ---------- goal progress ---------- */
.goal-bar{position:relative; height:8px; border-radius:6px; background:rgba(169,205,231,.10); margin-top:10px; overflow:hidden;}
.goal-real{position:absolute; left:0; top:0; bottom:0; background:#A9CDE7; border-radius:6px;}
.goal-pend{position:absolute; top:0; bottom:0; background:rgba(169,205,231,.32);}

/* ---------- expiring-this-week strip ---------- */
.exp-strip{display:grid; grid-template-columns:repeat(auto-fill, minmax(190px, 1fr)); gap:10px; margin-bottom:6px;}
.exp-card{background:#11171F; border:1px solid rgba(169,205,231,.13); border-left:4px solid #8CA3B8;
          border-radius:12px; padding:10px 12px; font-size:.82rem; color:#C7D3DE;}
.exp-card.otm{border-left-color:#4ADE80;} .exp-card.itm{border-left-color:#F87171;}
.exp-card .t{font-weight:800; color:#E8EDF2; font-size:.95rem;}
.exp-card .d{float:right; color:#8CA3B8; font-weight:600;}

/* ---------- alert lines ---------- */
.alert{background:rgba(169,205,231,.06); border:1px solid rgba(169,205,231,.14); border-radius:12px;
       padding:9px 13px; font-size:.86rem; color:#C7D3DE; margin-bottom:8px;}
.alert b{color:#E8EDF2;}
.alert.tp{border-color:rgba(74,222,128,.35); background:rgba(74,222,128,.06);}
.alert.er{border-color:rgba(251,191,36,.35); background:rgba(251,191,36,.06);}

/* ---------- holdings cards ---------- */
.hold-grid{display:grid; grid-template-columns:repeat(auto-fit, minmax(250px, 1fr)); gap:12px; margin-bottom:4px;}
.hold-card{background:#12181F; border:1px solid rgba(169,205,231,.15); border-radius:14px; padding:14px 16px;}
.hold-top{display:flex; justify-content:space-between; align-items:baseline; margin-bottom:8px;}
.hold-ticker{font-size:1.15rem; font-weight:800; color:#A9CDE7; letter-spacing:.02em;}
.hold-shares{font-size:.8rem; color:#8CA3B8;}
.hold-row{display:flex; justify-content:space-between; font-size:.86rem; padding:3px 0; color:#C7D3DE;}
.hold-row b{font-weight:650; color:#E8EDF2;}
.hold-foot{margin-top:8px; padding-top:8px; border-top:1px solid rgba(169,205,231,.10); font-size:.8rem; color:#8CA3B8;}

/* ---------- trade detail grid (inside cards) ---------- */
.tgrid{display:grid; grid-template-columns:repeat(auto-fit, minmax(130px, 1fr)); gap:10px 14px; margin:4px 0 12px 0;}
.tcell .tl{font-size:.64rem; text-transform:uppercase; letter-spacing:.07em; color:#8CA3B8; margin-bottom:2px;}
.tcell .tv{font-size:.93rem; font-weight:650; color:#E8EDF2;}
.tnotes{font-size:.85rem; color:#AFC0CF; background:rgba(169,205,231,.06); border-left:3px solid #A9CDE7;
        padding:8px 12px; border-radius:0 8px 8px 0; margin-bottom:12px;}

/* ---------- trade cards (expanders with a status edge) ---------- */
div[data-testid="stExpander"] details{border:1px solid rgba(169,205,231,.13); border-radius:12px; background:#10161E;}
div[data-testid="stExpander"]{margin-bottom:2px;}
div[data-testid="stExpander"] summary{padding:.5rem .85rem;}
div[data-testid="stExpander"] summary p{font-size:.9rem !important;}
[class*="st-key-tc-otm"] div[data-testid="stExpander"] details{border-left:4px solid #4ADE80;}
[class*="st-key-tc-itm"] div[data-testid="stExpander"] details{border-left:4px solid #F87171;}
[class*="st-key-tc-open"] div[data-testid="stExpander"] details{border-left:4px solid #A9CDE7;}
[class*="st-key-tc-done"] div[data-testid="stExpander"] details{border-left:4px solid #3A4654;}

/* ---------- chips (dialogs) ---------- */
.chips{display:flex; gap:10px; flex-wrap:wrap; margin:8px 0 4px 0;}
.chip{background:rgba(169,205,231,.10); border:1px solid rgba(169,205,231,.28); color:#A9CDE7;
      border-radius:12px; padding:7px 16px; font-size:.95rem; font-weight:700; text-align:center;}
.chip small{display:block; font-size:.60rem; font-weight:600; letter-spacing:.07em;
            color:#8CA3B8; text-transform:uppercase; margin-bottom:2px;}

/* ---------- wheel cycle cards ---------- */
.cyc-grid{display:grid; grid-template-columns:repeat(auto-fit, minmax(280px, 1fr)); gap:12px; margin-bottom:8px;}
.cyc-card{background:#12181F; border:1px solid rgba(169,205,231,.15); border-radius:14px; padding:14px 16px;}
.cyc-top{display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;}
.cyc-tk{font-size:1.1rem; font-weight:800; color:#A9CDE7;}
.cyc-dates{font-size:.76rem; color:#8CA3B8; margin-bottom:8px;}
.cyc-row{display:flex; justify-content:space-between; font-size:.86rem; padding:3px 0; color:#C7D3DE;}
.cyc-row b{font-weight:650; color:#E8EDF2;}
.cyc-total{border-top:1px solid rgba(169,205,231,.10); margin-top:6px; padding-top:6px;}
.badge{font-size:.64rem; font-weight:700; letter-spacing:.07em; text-transform:uppercase; border-radius:999px;
       padding:3px 9px; border:1px solid;}
.badge.done{color:#4ADE80; border-color:rgba(74,222,128,.4);}
.badge.hold{color:#A9CDE7; border-color:rgba(169,205,231,.4);}
.badge.puts{color:#FBBF24; border-color:rgba(251,191,36,.4);}

.empty{color:#8CA3B8; font-size:.9rem; padding:14px 2px;}
</style>
""", unsafe_allow_html=True)


# =====================================================================
#  SMALL HELPERS
# =====================================================================
def f(x, default=0.0):
    try:
        return float(x) if pd.notna(x) else default
    except (TypeError, ValueError):
        return default

def ncon(row):
    return int(row['# Contracts']) if pd.notna(row['# Contracts']) else 1

def new_id():
    return "T" + uuid.uuid4().hex[:9]   # "T" prefix so Sheets never reads it as a number

def event_date(row):
    """The day a trade was realized: its close date, else its expiration."""
    return row['Close Date'] if pd.notna(row['Close Date']) else row['Expiration Date']

def net_value(row):
    """Premium for an open trade, realized P&L for anything already closed."""
    return f(row['Premium Collected']) if row['Status'] == 'Open' else f(row['P&L'])

def money(v):
    """Dollar string for Streamlit markdown (escaped so $...$ isn't parsed as LaTeX)."""
    return f"-\\${abs(v):,.2f}" if v < 0 else f"\\${v:,.2f}"

def hm(v, dec=2):
    """Dollar string for raw HTML blocks."""
    s = f"&#36;{abs(v):,.{dec}f}"
    return f"−{s}" if v < 0 else s

def cls(v):
    return "pos" if v >= 0 else "neg"

def short(strategy):
    return "CSP" if strategy == CSP else "CC"


# =====================================================================
#  GOOGLE SHEETS
# =====================================================================
@st.cache_resource
def init_gsheets():
    raw = st.secrets["gcp_service_account"]
    creds_dict = json.loads(raw) if isinstance(raw, str) else dict(raw)
    gc = gspread.service_account_from_dict(creds_dict)
    return gc.open("Wheel Trades Database")  # Ensure your sheet is named exactly this

spreadsheet = init_gsheets()
worksheet = spreadsheet.sheet1


def load_settings():
    """Key/value settings (monthly goal) live in a 'Settings' tab of the same spreadsheet."""
    try:
        ws = spreadsheet.worksheet("Settings")
        return {str(r[0]): r[1] for r in ws.get_all_values()[1:] if r and str(r[0]).strip()}
    except Exception:
        return {}

def save_setting(key, value):
    try:
        try:
            ws = spreadsheet.worksheet("Settings")
        except gspread.exceptions.WorksheetNotFound:
            ws = spreadsheet.add_worksheet(title="Settings", rows=20, cols=2)
            ws.update(values=[["Key", "Value"]], range_name="A1")
        rows = ws.get_all_values()
        for n, r in enumerate(rows[1:], start=2):
            if r and r[0] == key:
                ws.update(values=[[key, str(value)]], range_name=f"A{n}")
                break
        else:
            ws.append_row([key, str(value)])
        st.session_state.settings[key] = str(value)
        return True
    except Exception as e:
        st.error(f"⚠️ Could not save the setting: {e}")
        return False


def enforce_dtypes(df):
    """Forces Pandas to use the correct data types and adds any missing columns."""
    for c in BASE_COLS:
        if c not in df.columns:
            df[c] = np.nan
    for col in DATE_COLS:
        df[col] = pd.to_datetime(df[col], errors='coerce')
    for col in NUM_COLS:
        df[col] = pd.to_numeric(df[col], errors='coerce').astype(float)
    df['# Contracts'] = pd.to_numeric(df['# Contracts'], errors='coerce').fillna(1).astype(int)
    for c in ['Ticker', 'Strategy', 'Status', 'Notes', 'Trade ID', 'Rolled From']:
        df[c] = df[c].astype(object)
    df['Ticker'] = df['Ticker'].map(lambda x: str(x).upper().strip() if pd.notna(x) else x)
    missing = df['Trade ID'].isna() | (df['Trade ID'].astype(str).str.strip() == "")
    if missing.any():
        df.loc[missing, 'Trade ID'] = [new_id() for _ in range(int(missing.sum()))]
    extras = [c for c in df.columns if c not in BASE_COLS]
    return df[BASE_COLS + extras]


def save_to_cloud(df):
    """Write the full trade log to Google Sheets safely: write first, then clear leftover rows,
    so a failed write never leaves the sheet empty. Returns True on success."""
    try:
        df_save = df.copy()
        for col in DATE_COLS:
            df_save[col] = df_save[col].dt.strftime('%Y-%m-%d').replace('NaT', '')
        df_save = df_save.replace([np.inf, -np.inf], "").astype(object)
        df_save = df_save.where(pd.notna(df_save), "")

        clean_data = [df_save.columns.values.tolist()]
        for row in df_save.values.tolist():
            clean_data.append(["" if (not isinstance(x, str) and pd.isna(x)) else x for x in row])

        worksheet.update(values=clean_data, range_name='A1')

        n_rows = len(clean_data)
        try:
            grid_rows = worksheet.row_count
        except Exception:
            grid_rows = n_rows
        if grid_rows > n_rows:
            worksheet.batch_clear([f"A{n_rows + 1}:Z{grid_rows}"])
        return True
    except Exception as e:
        st.error(f"⚠️ Could not save to Google Sheets: {e}\n\n"
                 f"Your changes are still in this session — try again.")
        return False


# =====================================================================
#  MARKET DATA (all cached)
# =====================================================================
@st.cache_data(ttl=300, show_spinner=False)
def get_live_price(ticker: str) -> float:
    try:
        hist = yf.Ticker(ticker).history(period="5d")['Close'].dropna()
        return float(hist.iloc[-1]) if len(hist) > 0 else 0.0
    except Exception:
        return 0.0


@st.cache_data(ttl=1800, show_spinner=False)
def get_price_on_date(ticker: str, iso_date: str):
    """(close, bar_date_iso) for the last daily bar on or before iso_date, or (0.0, None).
    The bar date lets the caller see whether the expiration-day close is published yet."""
    try:
        d = pd.Timestamp(iso_date).normalize()
        hist = yf.Ticker(ticker).history(
            start=(d - pd.Timedelta(days=6)).strftime('%Y-%m-%d'),
            end=(d + pd.Timedelta(days=2)).strftime('%Y-%m-%d'))['Close'].dropna()
        if hist.empty:
            return 0.0, None
        idx = []
        for x in hist.index:
            ts = pd.Timestamp(x)
            ts = ts.tz_localize(None) if ts.tzinfo is not None else ts
            idx.append(ts.normalize())
        hist.index = idx
        on_or_before = hist[hist.index <= d]
        if on_or_before.empty:
            return 0.0, None
        return float(on_or_before.iloc[-1]), on_or_before.index[-1].strftime('%Y-%m-%d')
    except Exception:
        return 0.0, None


@st.cache_data(ttl=21600, show_spinner=False)
def get_next_earnings(ticker: str):
    """Next upcoming earnings date (datetime.date) or None. Yahoo's feed is flaky, so defensive."""
    try:
        t = yf.Ticker(ticker)
        candidates = []
        cal = getattr(t, "calendar", None)
        if isinstance(cal, dict):
            ed = cal.get("Earnings Date")
            if ed:
                candidates.extend(ed if isinstance(ed, (list, tuple)) else [ed])
        if not candidates:
            try:
                edf = t.get_earnings_dates(limit=12)
                if edf is not None and not edf.empty:
                    candidates.extend(list(edf.index))
            except Exception:
                pass
        future = []
        for d in candidates:
            try:
                ts = pd.Timestamp(d)
                if ts.tzinfo is not None:
                    ts = ts.tz_localize(None)
                ts = ts.normalize()
                if ts >= today:
                    future.append(ts)
            except Exception:
                continue
        if future:
            return min(future).date()
    except Exception:
        return None
    return None


@st.cache_data(ttl=300, show_spinner=False)
def get_chain_quotes(ticker: str, exp_iso: str):
    """{(kind, strike): (bid, ask, last)} for one expiration, or None if unavailable."""
    try:
        tk = yf.Ticker(ticker)
        if exp_iso not in (tk.options or ()):
            return None
        ch = tk.option_chain(exp_iso)
        out = {}
        for kind, frame in (("P", ch.puts), ("C", ch.calls)):
            for _, r in frame.iterrows():
                out[(kind, round(float(r['strike']), 2))] = (f(r.get('bid')), f(r.get('ask')), f(r.get('lastPrice')))
        return out
    except Exception:
        return None


def take_profit_info(row):
    """(captured_fraction, cost_to_close) for an open contract, or None if no quote."""
    prem = f(row['Premium Collected'])
    if prem <= 0 or pd.isna(row['Expiration Date']) or pd.isna(row['Strike Price']):
        return None
    q = get_chain_quotes(row['Ticker'], row['Expiration Date'].strftime('%Y-%m-%d'))
    if not q:
        return None
    key = ("P" if row['Strategy'] == CSP else "C", round(float(row['Strike Price']), 2))
    if key not in q:
        return None
    bid, ask, last = q[key]
    mid = (bid + ask) / 2 if (bid > 0 and ask > 0) else (last if last > 0 else (ask if ask > 0 else None))
    if mid is None:
        return None
    cost = mid * 100 * ncon(row)
    return (prem - cost) / prem, cost


def strike_distance(current_price, strike, strategy):
    """(signed_pct, label, css_class): CSP is OTM when spot > strike, CC when spot < strike."""
    if not current_price or current_price <= 0 or not strike or pd.isna(strike) or strike <= 0:
        return None
    pct = (current_price - strike) / strike
    otm = current_price < strike if strategy == CC else current_price > strike
    dist = abs(pct) * 100
    return (pct, f"{dist:.1f}% OTM", "pos") if otm else (pct, f"{dist:.1f}% ITM", "neg")


# =====================================================================
#  SCREENSHOT IMPORT (free, local OCR with Tesseract)
# =====================================================================
def ocr_available():
    if not OCR_IMPORTS_OK:
        return False
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


@st.cache_data(show_spinner=False, max_entries=20)
def ocr_image(img_bytes: bytes) -> str:
    img = Image.open(io.BytesIO(img_bytes)).convert("L")
    if np.asarray(img).mean() < 120:          # dark-mode broker apps: make text dark-on-light
        img = ImageOps.invert(img)
    if img.width < 1800:
        s = 1800 / img.width
        img = img.resize((int(img.width * s), int(img.height * s)), Image.LANCZOS)
    img = ImageOps.autocontrast(img)
    texts = []
    for psm in (6, 4, 11):
        try:
            texts.append(pytesseract.image_to_string(img, config=f"--psm {psm}"))
        except Exception:
            pass
        if texts and parse_trades(texts[-1]):
            return texts[-1]
    return max(texts, key=len) if texts else ""


_MON = {m.upper(): i for i, m in enumerate(MONTHS, start=1)}
_MON_RE = r"(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\.?"
_NUM = r"(\d{1,5}(?:\.\d{1,3})?)"
_TK = r"\b([A-Z]{1,5}(?:\.[A-Z])?)"
_YR = r"(?:(?:,\s*|\s+)'?(\d{4}|\d{2}))?"
_STOP = {"PUT", "CALL", "SELL", "BUY", "SOLD", "OPEN", "CLOSE", "USD", "AVG", "QTY", "LMT", "LIMIT",
         "DAY", "GTC", "FILLED", "FILL", "PRICE", "TOTAL", "ORDER", "STO", "BTC", "BTO", "STC", "THE",
         "AND", "TO", "AT", "OF", "ON", "EST", "ET", "AM", "PM", "NET", "FEE", "FEES", "STOCK",
         "OPTION", "OPTNS", "CREDIT", "DEBIT", "MKT", "EXP", "EXPIRY", "STRIKE", "SHORT", "LONG", "X",
         "P", "C", "TIF", "TYPE", "SIDE", "DATE", "TIME", "STATUS", "QUANTITY", "AMOUNT", "VALUE", "MX", "EUR",
         "JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC", "ORDERS",
         "TRADES", "ACTIVITY", "FILLS", "HISTORY", "COMM", "COMMISSION"}


def _mkdate(y, m, d, ref):
    try:
        if y:
            y = int(y)
            y = y + 2000 if y < 100 else y
            return date(y, int(m), int(d))
        cand = date(ref.year, int(m), int(d))
        return cand if cand >= ref - timedelta(days=7) else date(ref.year + 1, int(m), int(d))
    except ValueError:
        return None


def _contract_patterns():
    t = r"\s*(PUT|CALL|P|C)\b"
    return [
        # OCC symbol: AAPL261219P00180000
        (_TK + r"\s?(\d{2})(\d{2})(\d{2})([CP])(\d{8})\b",
         lambda g, ref: (g[0], _mkdate(g[1], g[2], g[3], ref), int(g[5]) / 1000, g[4])),
        # short OCC-ish: AAPL 261219P180
        (_TK + r"\s?(\d{2})(\d{2})(\d{2})([CP])\s?" + _NUM + r"\b",
         lambda g, ref: (g[0], _mkdate(g[1], g[2], g[3], ref), float(g[5]), g[4])),
        # AAPL Dec 19 '26 180 Put
        (_TK + r"\s+" + _MON_RE + r"\s*(\d{1,2})" + _YR + r"\s+\$?" + _NUM + t,
         lambda g, ref: (g[0], _mkdate(g[3], _MON[g[1]], g[2], ref), float(g[4]), g[5])),
        # AAPL 19 DEC 26 180 P  /  AAPL 19DEC26 180 P
        (_TK + r"\s+(\d{1,2})\s*" + _MON_RE + r"(?:\s*'?(\d{4}|\d{2}))?\s+\$?" + _NUM + t,
         lambda g, ref: (g[0], _mkdate(g[3], _MON[g[2]], g[1], ref), float(g[4]), g[5])),
        # AAPL $180 Put 12/19(/2026)
        (_TK + r"\s+\$?" + _NUM + r"\s*(PUT|CALL)\b\s*(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?",
         lambda g, ref: (g[0], _mkdate(g[5], g[3], g[4], ref), float(g[1]), g[2])),
        # AAPL $180 Put Dec 19(, 2026)
        (_TK + r"\s+\$?" + _NUM + r"\s*(PUT|CALL|P|C)\s+" + _MON_RE + r"\s*(\d{1,2})" + _YR,
         lambda g, ref: (g[0], _mkdate(g[5], _MON[g[3]], g[4], ref), float(g[1]), g[2])),
        # AAPL 12/19/2026 180 Put
        (_TK + r"\s+(\d{1,2})/(\d{1,2})/(\d{2,4})\s+\$?" + _NUM + t,
         lambda g, ref: (g[0], _mkdate(g[3], g[1], g[2], ref), float(g[4]), g[5])),
        # AAPL 2026-12-19 180 P
        (_TK + r"\s+(\d{4})-(\d{2})-(\d{2})\s+\$?" + _NUM + t,
         lambda g, ref: (g[0], _mkdate(g[1], g[2], g[3], ref), float(g[4]), g[5])),
        # --- no ticker on the line (IBKR app: ticker is on the line above) ---
        # DEC 18 '26 13 Put
        (r"(?<![A-Z])" + _MON_RE + r"\s*(\d{1,2})" + _YR + r"\s+\$?" + _NUM + t,
         lambda g, ref: (None, _mkdate(g[2], _MON[g[0]], g[1], ref), float(g[3]), g[4])),
        # 04DEC26 44 C
        (r"(?<![A-Z0-9])(\d{1,2})\s*" + _MON_RE + r"(?:\s*'?(\d{4}|\d{2}))?\s+\$?" + _NUM + t,
         lambda g, ref: (None, _mkdate(g[2], _MON[g[1]], g[0], ref), float(g[3]), g[4])),
    ]


def _find_dates(s, ref):
    """All full dates (with a year) in a text chunk."""
    out = []
    for m in re.finditer(_MON_RE + r"\s*(\d{1,2}),?\s+(\d{4})", s):
        out.append(_mkdate(m.group(3), _MON[m.group(1)], m.group(2), ref))
    for m in re.finditer(r"\b(\d{1,2})\s+" + _MON_RE + r",?\s+(\d{4})", s):
        out.append(_mkdate(m.group(3), _MON[m.group(2)], m.group(1), ref))
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", s):
        out.append(_mkdate(m.group(1), m.group(2), m.group(3), ref))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", s):
        a, b = int(m.group(1)), int(m.group(2))
        out.append(_mkdate(m.group(3), b, a, ref) if a > 12 else _mkdate(m.group(3), a, b, ref))
    return [d for d in out if d]


def _ticker_above(orig_lines, line_no):
    """Ticker printed on its own line above the contract (IBKR style: 'SOFI MX2', 'ZETAmz2')."""
    for ln in range(line_no - 1, max(-1, line_no - 8), -1):
        line = orig_lines[ln].strip() if ln < len(orig_lines) else ""
        # OCR often reads a bold capital I as 'l', 'lI' or '|'
        line = re.sub(r"(?<=[A-Z])(?:lI|Il|ll)", "I", line)
        line = re.sub(r"(?<=[A-Z])[l|]|[l|](?=[A-Z])", "I", line)
        m = re.match(r"([A-Z]{1,5})(?=[^A-Z]|$)", line)
        if not m:
            continue
        tok = m.group(1)
        nxt = line[m.end():m.end() + 1]
        if (nxt.islower() and len(tok) < 2) or tok in _STOP:   # 'Sold', 'November', 'DEC' ...
            continue
        return tok, ln
    return None, None


def parse_trades(text, ref=None):
    """Find option fills in OCR text. Returns a list of dicts (one per contract found)."""
    ref = ref or TODAY_D
    raw = (text or "").replace("§", "$")
    orig_lines = raw.split("\n")
    U = re.sub(r"[ \t]+", " ", raw.upper().replace("|", " "))   # same line count as raw
    line_offsets = [0]
    for ln in U.split("\n")[:-1]:
        line_offsets.append(line_offsets[-1] + len(ln) + 1)

    hits = []
    for rx, build in _contract_patterns():
        for m in re.finditer(rx, U):
            try:
                tk, exp, strike, kind = build(m.groups(), ref)
            except Exception:
                continue
            if exp is None or not (0 < strike < 10000):
                continue
            block_start = U.rfind("\n", 0, m.start()) + 1
            if tk is None:
                tk, tl = _ticker_above(orig_lines, U.count("\n", 0, m.start()))
                if tk is None:
                    continue
                block_start = line_offsets[tl]
            if tk in _STOP:
                continue
            hits.append((m.start(), m.end(), tk, exp, strike, kind[0], block_start))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    chosen = []
    for h in hits:
        if chosen and h[0] < chosen[-1][1]:
            continue
        if any(c[2:6] == h[2:6] for c in chosen):      # same contract printed twice
            continue
        chosen.append(h)

    trades = []
    for n, (s, e, tk, exp, strike, kind, bstart) in enumerate(chosen):
        nxt = chosen[n + 1][6] if n + 1 < len(chosen) else len(U)
        ctx = U if len(chosen) == 1 else U[bstart:max(nxt, e)]
        notes = []

        # side
        if re.search(r"BUY\s*TO\s*CLOSE|\bBTC\b|BOUGHT\s*TO\s*CLOSE", ctx):
            side = "buy"
        elif re.search(r"SELL\s*TO\s*OPEN|\bSTO\b|SOLD\s*TO\s*OPEN|\bSHORT\b", ctx):
            side = "sell"
        elif re.search(r"\b(SELL|SOLD)\b", ctx) and not re.search(r"\b(BUY|BOUGHT)\b", ctx):
            side = "sell"
        elif re.search(r"\b(BUY|BOUGHT)\b", ctx) and not re.search(r"\b(SELL|SOLD)\b", ctx):
            side = "buy"
        else:
            side = "sell"

        # contracts
        qty = None
        m = (re.search(r"\b(?:SOLD|BOUGHT|SELL|BUY)\s+(-?\d{1,4})\b(?!\s*/)", ctx) or
             re.search(r"(?:QTY|QUANTITY|FILLED|CONTRACTS?|SIZE|POSITION)\s*[:#]?\s*(-?\d{1,4})(?:\s*/\s*\d+)?\b", ctx) or
             re.search(r"\b(-?\d{1,3})\s*(?:CONTRACTS?|CTRS?)\b", ctx) or
             re.search(r"(?:^|\s)(-?\d{1,3})\s*$", U[U.rfind("\n", 0, s) + 1:s]))
        if m:
            qty = int(m.group(1))
            if qty < 0 and side == "buy" and not re.search(r"BUY\s*TO\s*CLOSE|\bBTC\b", ctx):
                side = "sell"
            qty = abs(qty) or None
        if not qty:
            qty = 1
            notes.append("contracts not found → 1")

        # price per share: "0.42 LIMIT" → labelled price → "$0.42" → total ÷ (100 × qty)
        price = None
        pm = re.search(r"(?<![\d.])(\d{1,4}\.\d{1,4})\s*(?:LIMIT|LMT)\b", ctx)
        if pm:
            price = float(pm.group(1))
        if price is None:
            lbl = (r"(AVG\.?\s*(?:FILL\s*)?PRICE|AVERAGE\s*(?:FILL\s*)?PRICE|FILL(?:ED)?\s*PRICE|FILLED\s*AT|"
                   r"LIMIT\s*PRICE|PRICE|LMT|LIMIT|@)\s*:?\s*\$?\s*(\d{1,4}\.\d{1,4})")
            for pm in re.finditer(lbl, ctx):
                if "STRIKE" in ctx[max(0, pm.start() - 9):pm.start()]:
                    continue
                v = float(pm.group(2))
                if abs(v - strike) > 1e-9:
                    price = v
                    break
        if price is None:
            tm = re.search(r"(?:CREDIT|PROCEEDS|NET\s*AMOUNT|TOTAL|AMOUNT)\s*:?\s*[+\-]?\s*\$?\s*([\d,]+\.\d{2})", ctx)
            if tm:
                price = round(float(tm.group(1).replace(",", "")) / (100 * qty), 4)
                notes.append("premium from total")
        if price is None:
            dm = re.search(r"\$\s?(\d{1,3}\.\d{2,4})", ctx)
            if dm and abs(float(dm.group(1)) - strike) > 1e-9:
                price = float(dm.group(1))
                notes.append("premium = first $ amount")
        if price is None:
            price = 0.0
            notes.append("premium not found")

        # fill date: the date header just above this trade (IBKR), else a date inside the block
        prev_end = chosen[n - 1][1] if n > 0 else 0
        before = [d for d in _find_dates(U[prev_end:bstart], ref) if d != exp]
        inside = [d for d in _find_dates(ctx, ref) if d != exp]
        open_d = before[-1] if before else (inside[0] if inside else None)
        if open_d is None:
            open_d = ref
            notes.append("date not found → today")

        trades.append({
            "side": side, "ticker": tk, "strategy": CSP if kind == "P" else CC,
            "strike": float(strike), "contracts": int(qty), "price": float(price),
            "open_date": open_d, "expiration": exp, "notes": ", ".join(notes),
        })
    return trades


# =====================================================================
#  LOAD DATA + SESSION STATE
# =====================================================================
if 'trades' not in st.session_state:
    try:
        records = worksheet.get_all_records()
        if records:
            loaded_df = pd.DataFrame(records)
            loaded_df.replace("", np.nan, inplace=True)
            st.session_state.trades = enforce_dtypes(loaded_df)
        else:
            raise ValueError("Empty Sheet")
    except Exception:
        st.session_state.trades = enforce_dtypes(pd.DataFrame(columns=BASE_COLS))

if 'settings' not in st.session_state:
    st.session_state.settings = load_settings()

for k, v in {'show_form': False, 'edit_idx': None, 'roll_parent_idx': None, 'close_idx': None,
             'show_close': False, 'confirm': None, 'show_confirm': False, 'show_import': False}.items():
    if k not in st.session_state:
        st.session_state[k] = v


# =====================================================================
#  AUTO-SETTLE EXPIRATIONS (only after the US close on expiration day)
# =====================================================================
def is_past_settlement(exp_ts):
    d = exp_ts.date()
    return d < TODAY_D or (d == TODAY_D and NOW_NY.time() >= SETTLE_AFTER)

changed = False
for idx, row in st.session_state.trades.iterrows():
    if row['Status'] != 'Open' or pd.isna(row['Expiration Date']) or not is_past_settlement(row['Expiration Date']):
        continue
    exp_ts = pd.Timestamp(row['Expiration Date']).normalize()
    settle_price, bar_date = get_price_on_date(row['Ticker'], exp_ts.strftime('%Y-%m-%d'))
    days_late = (today - exp_ts).days
    bar_is_exp_day = bar_date is not None and pd.Timestamp(bar_date) >= exp_ts
    if not bar_is_exp_day and days_late < 4:
        continue        # expiration-day close not published yet -> wait, don't settle on an old price
    if settle_price <= 0 and days_late >= 4:
        settle_price = get_live_price(row['Ticker'])
    if settle_price <= 0:
        continue        # no reliable price -> leave Open, don't guess

    strike = f(row['Strike Price'])
    if row['Strategy'] == CSP:
        worthless = settle_price >= strike
    elif row['Strategy'] == CC:
        worthless = settle_price <= strike
    else:
        worthless = False
    st.session_state.trades.loc[idx, 'Status'] = 'Expired' if worthless else 'Assigned'
    st.session_state.trades.loc[idx, 'P&L'] = f(row['Premium Collected'])
    st.session_state.trades.loc[idx, 'Close Date'] = row['Expiration Date']
    changed = True

if changed:
    save_to_cloud(st.session_state.trades)

df = st.session_state.trades


# =====================================================================
#  WHEEL CYCLES  (CSP -> assigned -> covered calls -> called away)
# =====================================================================
def roll_parent_of(frame, idx):
    """Index of the trade this one was rolled from, or None.
    Uses the 'Rolled From' link; for older rows falls back to a Rolled trade of the same
    ticker/strategy that was closed on the day this one was opened."""
    row = frame.loc[idx]
    rf = row.get('Rolled From')
    if pd.notna(rf) and str(rf).strip():
        hit = frame.index[frame['Trade ID'] == rf]
        return hit[0] if len(hit) else None
    if pd.isna(row['Open Date']):
        return None
    cand = frame[(frame['Ticker'] == row['Ticker']) & (frame['Strategy'] == row['Strategy']) &
                 (frame['Status'] == 'Rolled') & (frame['Close Date'] == row['Open Date'])]
    cand = cand[cand.index != idx]
    return cand.index[0] if len(cand) else None


def roll_ancestors(frame, idx):
    out, seen, cur = [], {idx}, roll_parent_of(frame, idx)
    while cur is not None and cur not in seen:
        out.append(cur)
        seen.add(cur)
        cur = roll_parent_of(frame, cur)
    return out


def build_cycles(frame):
    cycles = []
    if frame.empty:
        return cycles
    for tk in sorted(frame['Ticker'].dropna().unique()):
        t = frame[frame['Ticker'] == tk]

        # 1) find where each cycle ends: the day shares get called away down to zero
        events = []
        for _, r in t[t['Status'] == 'Assigned'].iterrows():
            d = event_date(r)
            if pd.isna(d):
                continue
            if r['Strategy'] == CSP:
                events.append((d, 0, ncon(r) * 100))
            elif r['Strategy'] == CC:
                events.append((d, 1, -ncon(r) * 100))
        events.sort(key=lambda x: (x[0], x[1]))
        ends, shares = [], 0
        for d, _, q in events:
            prev = shares
            shares = max(shares + q, 0)
            if q < 0 and prev > 0 and shares == 0:
                ends.append(d)

        # 2) put every trade into its cycle by open date
        def cycle_no(r):
            od = r['Open Date'] if pd.notna(r['Open Date']) else event_date(r)
            if pd.isna(od):
                return len(ends)
            k = 0
            for e in ends:
                if (r['Strategy'] == CC and od <= e) or (r['Strategy'] != CC and od < e):
                    break
                k += 1
            return k
        nums = t.apply(cycle_no, axis=1) if not t.empty else pd.Series(dtype=int)

        for k in range(len(ends) + 1):
            rows = t[nums == k]
            if rows.empty:
                continue
            csp_a = rows[(rows['Strategy'] == CSP) & (rows['Status'] == 'Assigned')]
            cc_a = rows[(rows['Strategy'] == CC) & (rows['Status'] == 'Assigned')]
            ccs = rows[rows['Strategy'] == CC]

            bought = int(csp_a['# Contracts'].sum() * 100)
            cost = float((csp_a['Strike Price'] * csp_a['# Contracts'] * 100).sum())
            sold = int(cc_a['# Contracts'].sum() * 100)
            proceeds = float((cc_a['Strike Price'] * cc_a['# Contracts'] * 100).sum())
            avg = cost / bought if bought > 0 else 0.0
            cur = max(bought - sold, 0)
            stock_realized = proceeds - min(sold, bought) * avg if (sold > 0 and bought > 0) else 0.0

            # credits that lower the cost of the shares: assigned put(s) + the puts they were
            # rolled from + every covered call of this cycle
            credit_idx = set(csp_a.index)
            for i in csp_a.index:
                credit_idx.update(roll_ancestors(frame, i))
            credit_idx.update(ccs.index)
            credits = sum(net_value(frame.loc[i]) for i in credit_idx)
            breakeven = (bought * avg - proceeds - credits) / cur if cur > 0 else None

            put_collateral = float((rows[rows['Strategy'] == CSP]['Strike Price'] *
                                    rows[rows['Strategy'] == CSP]['# Contracts'] * 100).max() or 0.0) \
                if (rows['Strategy'] == CSP).any() else 0.0
            capital = max(cost, put_collateral)
            premium = float(sum(net_value(r) for _, r in rows.iterrows()))
            start = rows['Open Date'].min()
            end = ends[k] if k < len(ends) else None
            status = "Completed" if end is not None else ("Holding shares" if cur > 0 else "Selling puts")

            cycles.append({
                'ticker': tk, 'n': k + 1, 'status': status, 'start': start, 'end': end,
                'rows': rows.index.tolist(), 'premium': premium,
                'premium_puts': float(sum(net_value(r) for _, r in rows[rows['Strategy'] == CSP].iterrows())),
                'premium_calls': float(sum(net_value(r) for _, r in ccs.iterrows())),
                'shares_bought': bought, 'avg_cost': avg, 'shares_now': cur,
                'stock_realized': stock_realized, 'credits': credits, 'breakeven': breakeven,
                'capital': capital, 'n_open': int((rows['Status'] == 'Open').sum()),
            })
    return cycles


cycles = build_cycles(df)
current_cycle = {}     # ticker -> its latest cycle
for c in cycles:
    current_cycle[c['ticker']] = c
realized_stock_pl = sum(c['stock_realized'] for c in cycles)


# =====================================================================
#  PORTFOLIO METRICS
# =====================================================================
total_premium = options_pl = win_rate = 0.0
closed_trades = pd.DataFrame()
if not df.empty:
    open_prem = df[df['Status'] == 'Open']['Premium Collected'].sum()
    closed_pl = df[df['Status'] != 'Open']['P&L'].sum()
    total_premium = float(open_prem + closed_pl)
    options_pl = float(closed_pl)
    closed_trades = df[df['Status'].isin(REALIZED)]
    if len(closed_trades) > 0:
        win_rate = (1 - len(closed_trades[closed_trades['P&L'] < 0]) / len(closed_trades)) * 100
grand_total_pl = options_pl + realized_stock_pl
open_df = df[df['Status'] == 'Open'] if not df.empty else df
open_positions = len(open_df)


def trade_roc_metrics(row):
    """(roc, annual_roc, days_held) for a single trade, or None."""
    cost_basis = row['Cost Basis']
    if pd.isna(cost_basis) or cost_basis <= 0:
        return None
    start_date = pd.to_datetime(row['Open Date'])
    if pd.isna(start_date):
        return None
    if row['Status'] == 'Open':
        end_date, net_profit = today, row['Premium Collected']
    else:
        end_date, net_profit = event_date(row), row['P&L']
    if pd.isna(end_date) or pd.isna(net_profit):
        return None
    days_held = max((end_date - start_date).days, 1)
    roc = net_profit / cost_basis
    return roc, roc * (365 / days_held), days_held


# capital committed on open contracts, split into cash (puts) and shares (calls)
cash_puts = shares_calls = open_capital_at_risk = open_premium_at_risk = 0.0
wdte_num = wdte_den = cw_num = cw_den = 0.0
for _, row in df.iterrows():
    if row['Status'] == 'Open':
        n_c, strike = ncon(row), f(row['Strike Price'])
        cap = strike * 100 * n_c
        open_capital_at_risk += cap
        open_premium_at_risk += f(row['Premium Collected'])
        if row['Strategy'] == CSP:
            cash_puts += cap
        else:
            px = get_live_price(row['Ticker'])
            shares_calls += (px if px > 0 else strike) * 100 * n_c
        if pd.notna(row['Expiration Date']) and cap > 0:
            dte = max((row['Expiration Date'] - today).days, 1)
            wdte_num += dte * cap
            wdte_den += cap
    elif row['Status'] in REALIZED:
        m = trade_roc_metrics(row)
        cb = f(row['Cost Basis'])
        if m is not None and cb > 0:
            cw_num += m[1] * cb
            cw_den += cb

cap_wtd_annual_roc = cw_num / cw_den if cw_den > 0 else 0.0
avg_open_dte = wdte_num / wdte_den if wdte_den > 0 else 0.0
roc_period_open = open_premium_at_risk / open_capital_at_risk if open_capital_at_risk > 0 else 0.0
return_on_capital_ann = roc_period_open * (365 / avg_open_dte) if avg_open_dte > 0 else 0.0

# this month vs goal (realized by close date, plus open premium expiring this month)
month_start = today.replace(day=1)
month_end = month_start + pd.offsets.MonthEnd(0)
month_realized = month_pending = 0.0
for _, row in df.iterrows():
    if row['Status'] in REALIZED:
        d = event_date(row)
        if pd.notna(d) and month_start <= d <= month_end:
            month_realized += f(row['P&L'])
    elif row['Status'] == 'Open' and pd.notna(row['Expiration Date']) and row['Expiration Date'] <= month_end:
        month_pending += f(row['Premium Collected'])
monthly_goal = f(st.session_state.settings.get('monthly_goal'), 0.0)


# =====================================================================
#  DIALOGS
# =====================================================================
def holdings_for(ticker):
    c = current_cycle.get(str(ticker).upper())
    return (c['shares_now'], c['breakeven']) if c and c['shares_now'] > 0 else (0, None)


@st.dialog("Trade", width="large")
def trade_dialog():
    idx = st.session_state.edit_idx
    roll_parent = st.session_state.roll_parent_idx
    is_roll = roll_parent is not None and idx is None
    is_edit = idx is not None
    token = "roll" if is_roll else ("new" if not is_edit else f"e{idx}")
    T = st.session_state.trades

    d = dict(ticker="", strategy=CSP, strike=0.0, contracts=1, prem_ps=0.0, open=TODAY_D, exp=TODAY_D,
             cost=None, status="Open", pnl=0.0, close=None, notes="")
    roll_old_premium = 0.0

    if is_roll:
        p = T.loc[roll_parent]
        d.update(ticker=p['Ticker'], strategy=p['Strategy'] if p['Strategy'] in STRATEGIES else CSP,
                 contracts=ncon(p), strike=f(p['Strike Price']))
        roll_old_premium = f(p['Premium Collected'])
        st.info(f"🔄 Rolling **{d['ticker']} · {short(d['strategy'])} ${d['strike']:,.2f}** — enter the NEW contract. "
                f"The old one is marked **Rolled** when you save.")
    if is_edit:
        r = T.loc[idx]
        n = ncon(r)
        d.update(ticker=r['Ticker'], strategy=r['Strategy'] if r['Strategy'] in STRATEGIES else CSP,
                 strike=f(r['Strike Price']), contracts=n, prem_ps=f(r['Premium Collected']) / (100 * n),
                 open=r['Open Date'].date() if pd.notna(r['Open Date']) else TODAY_D,
                 exp=r['Expiration Date'].date() if pd.notna(r['Expiration Date']) else TODAY_D,
                 cost=f(r['Cost Basis']) if pd.notna(r['Cost Basis']) else None,
                 status=r['Status'] if r['Status'] in STATUSES else "Open", pnl=f(r['P&L']),
                 close=r['Close Date'].date() if pd.notna(r['Close Date']) else None,
                 notes=str(r['Notes']) if pd.notna(r['Notes']) else "")

    c1, c2 = st.columns(2)
    with c1:
        ticker = st.text_input("Ticker", value=d['ticker'], placeholder="e.g. AAPL", key=f"f_ticker_{token}")
        strike = st.number_input("Strike", min_value=0.0, format="%.2f", value=d['strike'], key=f"f_strike_{token}")
        prem_ps = st.number_input("Premium / share", min_value=0.0, format="%.2f", value=d['prem_ps'],
                                  key=f"f_prem_{token}", help="Per-share price. Stored as × 100 × contracts.")
        open_date = st.date_input("Open date", value=d['open'], key=f"f_open_{token}")
    with c2:
        strategy = st.selectbox("Strategy", STRATEGIES, index=STRATEGIES.index(d['strategy']), key=f"f_strat_{token}")
        contracts = st.number_input("Contracts", min_value=1, step=1, value=d['contracts'], key=f"f_con_{token}")
        exp_date = st.date_input("Expiration", value=d['exp'], key=f"f_exp_{token}")

    contracts = int(contracts)
    auto_cost = strike * 100 * contracts
    eff_premium = prem_ps * 100 * contracts
    custom_default = d['cost'] is not None and abs(d['cost'] - (d['strike'] * 100 * d['contracts'])) > 0.005
    with c2:
        custom_cost = st.toggle("Custom cost basis", value=custom_default, key=f"f_cc_{token}",
                                help=f"Default is strike × 100 × contracts (${auto_cost:,.0f}).")
        cost_basis = st.number_input("Cost basis ($)", min_value=0.0, format="%.2f",
                                     value=d['cost'] if custom_default else auto_cost,
                                     key=f"f_cost_{token}") if custom_cost else auto_cost
        if not custom_cost:
            st.caption(f"Cost basis: **${auto_cost:,.2f}** (strike × 100 × contracts)")

    # outcome fields: shown when editing; tucked away when logging a new trade
    status, close_date, pnl = "Open", None, 0.0
    if is_edit:
        o1, o2, o3 = st.columns(3)
        status = o1.selectbox("Status", STATUSES, index=STATUSES.index(d['status']), key=f"f_status_{token}")
        close_date = o2.date_input("Close date", value=d['close'], key=f"f_close_{token}")
        pnl = o3.number_input("P&L ($)", format="%.2f", value=d['pnl'], key=f"f_pnl_{token}")
    elif not is_roll:
        with st.expander("Logging a trade that's already finished?"):
            o1, o2, o3 = st.columns(3)
            status = o1.selectbox("Status", STATUSES, index=0, key=f"f_status_{token}")
            close_date = o2.date_input("Close date", value=None, key=f"f_close_{token}")
            pnl = o3.number_input("P&L ($)", format="%.2f", value=0.0, key=f"f_pnl_{token}")

    buyback_cost = 0.0
    if is_roll:
        buyback_cost = st.number_input("Cost to close old / share", min_value=0.0, format="%.2f", value=0.0,
                                       key=f"f_buyback_{token}",
                                       help="Per-share debit paid to buy back the old contract.")
    eff_buyback = buyback_cost * 100 * contracts

    # covered-call checks against the shares you hold
    if strategy == CC and ticker.strip():
        held, be = holdings_for(ticker)
        T_ = st.session_state.trades
        others = T_[(T_['Ticker'] == ticker.strip().upper()) & (T_['Strategy'] == CC) & (T_['Status'] == 'Open')]
        others = others[~others.index.isin([i for i in (idx, roll_parent) if i is not None])]
        committed = int(others['# Contracts'].sum() * 100)
        needed = committed + contracts * 100
        if held <= 0:
            st.warning(f"⚠️ You don't hold any {ticker.upper()} shares from an assignment — this call wouldn't be covered.")
        elif needed > held:
            st.warning(f"⚠️ Not fully covered: you hold **{held}** shares, and open calls would cover **{needed}**.")
        if held > 0 and be is not None and strike > 0 and (strike + prem_ps) < be:
            loss = (be - strike - prem_ps) * 100 * contracts
            st.warning(f"⚠️ Strike **${strike:,.2f}** is below your adjusted cost basis **${be:,.2f}**. "
                       f"If called away you'd lock in about **−${loss:,.0f}** on these shares (after this premium).")

    # live preview chips
    days_to_exp = max((exp_date - open_date).days, 1)
    chips = []
    if cost_basis > 0 and eff_premium > 0:
        roc_pct = eff_premium / cost_basis * 100
        chips += [("%ROC", f"{roc_pct:.2f}%"), ("Annualized ROC", f"{roc_pct * 365 / days_to_exp:.1f}%")]
    chips += [("Days to exp", f"{days_to_exp}"), ("Premium total", f"&#36;{eff_premium:,.2f}")]
    live_px = get_live_price(ticker.upper().strip()) if ticker.strip() else 0.0
    if live_px > 0:
        chips.append(("Live price", f"&#36;{live_px:,.2f}"))
    sd = strike_distance(live_px, strike, strategy)
    if sd is not None:
        chips.append(("Price vs strike", sd[1]))
    st.markdown("<div class='chips'>" + "".join(f"<div class='chip'><small>{a}</small>{b}</div>" for a, b in chips)
                + "</div>", unsafe_allow_html=True)

    if is_roll:
        roll_pnl_old = roll_old_premium - eff_buyback
        st.markdown(
            "<div class='chips'>"
            f"<div class='chip'><small>Old premium</small>{hm(roll_old_premium)}</div>"
            f"<div class='chip'><small>− Buyback</small>{hm(eff_buyback)}</div>"
            f"<div class='chip'><small>+ New premium</small>{hm(eff_premium)}</div>"
            f"<div class='chip'><small>Roll chain P&amp;L</small>{hm(roll_pnl_old + eff_premium)}</div>"
            "</div>", unsafe_allow_html=True)

    notes = st.text_area("Notes", value=d['notes'], placeholder="Optional", height=68, key=f"f_notes_{token}")

    b1, b2 = st.columns(2)
    if b1.button("Cancel", use_container_width=True, key=f"f_cancel_{token}"):
        st.session_state.edit_idx = None
        st.session_state.roll_parent_idx = None
        st.rerun()
    if b2.button("Save trade", type="primary", use_container_width=True, key=f"f_save_{token}"):
        if not ticker.strip():
            st.error("Please enter a ticker.")
            return
        T = st.session_state.trades
        vals = {
            'Open Date': pd.to_datetime(open_date), 'Ticker': ticker.strip().upper(), 'Strategy': strategy,
            'Strike Price': float(strike), '# Contracts': contracts, 'Premium Collected': float(eff_premium),
            'Cost Basis': float(cost_basis), 'Expiration Date': pd.to_datetime(exp_date), 'Status': status,
            'Close Date': pd.to_datetime(close_date) if close_date else pd.NaT, 'P&L': float(pnl), 'Notes': notes,
        }
        if is_edit:
            for k, v in vals.items():
                T.loc[idx, k] = v
        else:
            vals['Trade ID'] = new_id()
            if is_roll and roll_parent in T.index:
                T.loc[roll_parent, 'Status'] = 'Rolled'
                T.loc[roll_parent, 'Close Date'] = pd.to_datetime(open_date)
                T.loc[roll_parent, 'P&L'] = f(T.loc[roll_parent, 'Premium Collected']) - eff_buyback
                vals['Rolled From'] = T.loc[roll_parent, 'Trade ID']
            T = pd.concat([T, pd.DataFrame([vals])], ignore_index=True)
        st.session_state.trades = enforce_dtypes(T)
        save_to_cloud(st.session_state.trades)
        st.session_state.edit_idx = None
        st.session_state.roll_parent_idx = None
        st.rerun()


@st.dialog("Buy to close", width="large")
def close_dialog():
    idx = st.session_state.close_idx
    if idx is None or idx not in st.session_state.trades.index:
        return
    row = st.session_state.trades.loc[idx]
    contracts, premium = ncon(row), f(row['Premium Collected'])
    cost_basis = f(row['Cost Basis'])
    exp_str = row['Expiration Date'].strftime('%Y-%m-%d') if pd.notna(row['Expiration Date']) else "—"
    st.info(f"✅ Closing **{row['Ticker']} · {short(row['Strategy'])} ${f(row['Strike Price']):,.2f}** — "
            f"{contracts} contract(s), exp {exp_str}. Realized P&L = premium − buyback.")
    tp = take_profit_info(row)
    default_bb = round(tp[1] / (100 * contracts), 2) if tp else 0.0
    buyback = st.number_input("Buyback price / share", min_value=0.0, format="%.2f", value=default_bb,
                              key=f"close_bb_{idx}", help="Pre-filled with the current mid price when available.")
    close_date = st.date_input("Close date", value=TODAY_D, key=f"close_date_{idx}")
    eff_buyback = buyback * 100 * contracts
    realized = premium - eff_buyback
    chips = (f"<div class='chip'><small>Premium</small>{hm(premium)}</div>"
             f"<div class='chip'><small>− Buyback</small>{hm(eff_buyback)}</div>"
             f"<div class='chip'><small>Realized P&amp;L</small>{hm(realized)}</div>")
    if premium > 0:
        chips += f"<div class='chip'><small>Max profit kept</small>{realized / premium * 100:.0f}%</div>"
    if cost_basis > 0:
        chips += f"<div class='chip'><small>ROC</small>{realized / cost_basis * 100:.2f}%</div>"
    st.markdown(f"<div class='chips'>{chips}</div>", unsafe_allow_html=True)

    b1, b2 = st.columns(2)
    if b1.button("Cancel", use_container_width=True, key=f"close_cancel_{idx}"):
        st.session_state.close_idx = None
        st.rerun()
    if b2.button("Confirm close", type="primary", use_container_width=True, key=f"close_confirm_{idx}"):
        T = st.session_state.trades
        T.loc[idx, 'Status'] = 'Closed'
        T.loc[idx, 'Close Date'] = pd.to_datetime(close_date)
        T.loc[idx, 'P&L'] = realized
        st.session_state.trades = enforce_dtypes(T)
        save_to_cloud(st.session_state.trades)
        st.session_state.close_idx = None
        st.rerun()


@st.dialog("Please confirm")
def confirm_dialog():
    c = st.session_state.confirm
    if not c or c['idx'] not in st.session_state.trades.index:
        return
    idx, kind = c['idx'], c['kind']
    row = st.session_state.trades.loc[idx]
    desc = f"**{row['Ticker']} · {short(row['Strategy'])} ${f(row['Strike Price']):,.2f} ×{ncon(row)}**"
    if pd.notna(row['Expiration Date']):
        desc += f" (exp {row['Expiration Date'].strftime('%Y-%m-%d')})"

    if kind == 'delete':
        st.write(f"Delete {desc}?")
        st.caption("This permanently removes the trade from your Google Sheet.")
    else:
        default_d = min(TODAY_D, row['Expiration Date'].date()) if pd.notna(row['Expiration Date']) else TODAY_D
        st.write(f"Mark {desc} as **assigned**?")
        what = "You'll own the shares at the strike." if row['Strategy'] == CSP else "Your shares get called away at the strike."
        st.caption(f"The full premium ({money(f(row['Premium Collected']))}) is booked as P&L. {what}")
        assign_date = st.date_input("Assignment date", value=default_d, key=f"as_date_{idx}")

    b1, b2 = st.columns(2)
    if b1.button("Cancel", use_container_width=True, key=f"cf_cancel_{idx}"):
        st.session_state.confirm = None
        st.rerun()
    label = "Delete" if kind == 'delete' else "Mark assigned"
    if b2.button(label, type="primary", use_container_width=True, key=f"cf_ok_{idx}"):
        T = st.session_state.trades
        if kind == 'delete':
            T = T.drop(idx)
        else:
            T.loc[idx, 'Status'] = 'Assigned'
            T.loc[idx, 'Close Date'] = pd.to_datetime(assign_date)
            T.loc[idx, 'P&L'] = f(row['Premium Collected'])
        st.session_state.trades = enforce_dtypes(T)
        save_to_cloud(st.session_state.trades)
        st.session_state.confirm = None
        st.rerun()


def find_open_match(T, tr):
    m = T[(T['Status'] == 'Open') & (T['Ticker'] == tr['ticker']) & (T['Strategy'] == tr['strategy']) &
          ((T['Strike Price'] - tr['strike']).abs() < 0.005) &
          (T['Expiration Date'] == pd.Timestamp(tr['expiration']))]
    return m.index[0] if len(m) else None


@st.dialog("Import from screenshot", width="large")
def import_dialog():
    if not ocr_available():
        st.error("The screenshot reader (Tesseract) isn't installed on this server. "
                 "Make sure `packages.txt` with the line `tesseract-ocr` is in your app folder, then reboot the app.")
        return
    st.caption("Upload a screenshot of your broker's order/fill. Everything is read on this server for free — "
               "nothing is saved until you press **Save**.")
    up = st.file_uploader("Broker screenshot", type=["png", "jpg", "jpeg", "webp"], key="imp_file",
                          label_visibility="collapsed")
    if not up:
        return
    data = up.getvalue()
    with st.spinner("Reading screenshot…"):
        text = ocr_image(data)
        found = parse_trades(text)

    if not found:
        st.warning("I couldn't find an option contract in this image. Try a tighter crop of the order details, "
                   "or log it with **New trade**.")
        with st.expander("What the reader saw"):
            st.code(text or "(no text)")
        return

    T = st.session_state.trades
    rows = []
    for tr in found:
        match = find_open_match(T, tr) if tr['side'] == 'buy' else None
        dup = T[(T['Ticker'] == tr['ticker']) & (T['Strategy'] == tr['strategy']) &
                ((T['Strike Price'] - tr['strike']).abs() < 0.005) &
                (T['Expiration Date'] == pd.Timestamp(tr['expiration'])) &
                (T['Open Date'] == pd.Timestamp(tr['open_date']))]
        if tr['side'] == 'sell' and not dup.empty:
            action, info = "Skip", "Already logged"
        elif tr['side'] == 'buy':
            action = "Close match" if match is not None else "Skip"
            info = "Buy to close → closes your open trade" if match is not None else "Buy, no matching open trade"
        if tr['side'] == 'sell' and dup.empty:
            action, info = "Add", "Sell to open"
        if tr['notes']:
            info += f" · check: {tr['notes']}"
        rows.append({"Action": action, "Ticker": tr['ticker'], "Strategy": tr['strategy'],
                     "Strike": tr['strike'], "Contracts": tr['contracts'], "Price / share": tr['price'],
                     "Date": tr['open_date'], "Expiration": tr['expiration'], "Read as": info})
    edited = st.data_editor(
        pd.DataFrame(rows), hide_index=True, use_container_width=True, key=f"imp_editor_{up.file_id}",
        column_config={
            "Action": st.column_config.SelectboxColumn(options=["Add", "Close match", "Skip"], required=True, width="small"),
            "Ticker": st.column_config.TextColumn(width="small"),
            "Strategy": st.column_config.SelectboxColumn(options=STRATEGIES, required=True),
            "Strike": st.column_config.NumberColumn(format="$%.2f", min_value=0.0),
            "Contracts": st.column_config.NumberColumn(min_value=1, step=1, width="small"),
            "Price / share": st.column_config.NumberColumn(format="$%.2f", min_value=0.0),
            "Date": st.column_config.DateColumn(format="YYYY-MM-DD"),
            "Expiration": st.column_config.DateColumn(format="YYYY-MM-DD"),
            "Read as": st.column_config.TextColumn(disabled=True),
        })
    st.caption("Check every value against your screenshot (tap a cell to fix it). "
               "**Add** = new open trade · **Close match** = buy-to-close an open trade at this price.")
    with st.expander("What the reader saw"):
        st.code(text)

    b1, b2 = st.columns(2)
    if b1.button("Cancel", use_container_width=True, key="imp_cancel"):
        st.rerun()
    if b2.button("Save", type="primary", use_container_width=True, key="imp_save"):
        T = st.session_state.trades.copy()
        new_rows, n_closed, problems = [], 0, []
        for _, r in edited.iterrows():
            if r['Action'] == "Skip" or not str(r['Ticker']).strip():
                continue
            n = int(r['Contracts']) if pd.notna(r['Contracts']) else 1
            tr = {'ticker': str(r['Ticker']).strip().upper(), 'strategy': r['Strategy'],
                  'strike': f(r['Strike']), 'expiration': r['Expiration']}
            price = f(r['Price / share'])
            if r['Action'] == "Close match":
                mi = find_open_match(T, tr)
                if mi is None:
                    problems.append(f"{tr['ticker']} ${tr['strike']:,.2f}: no open trade to close")
                    continue
                T.loc[mi, 'Status'] = 'Closed'
                T.loc[mi, 'Close Date'] = pd.Timestamp(r['Date'])
                T.loc[mi, 'P&L'] = f(T.loc[mi, 'Premium Collected']) - price * 100 * n
                n_closed += 1
            else:
                new_rows.append({
                    'Open Date': pd.Timestamp(r['Date']), 'Ticker': tr['ticker'], 'Strategy': tr['strategy'],
                    'Strike Price': tr['strike'], '# Contracts': n, 'Premium Collected': price * 100 * n,
                    'Cost Basis': tr['strike'] * 100 * n, 'Expiration Date': pd.Timestamp(tr['expiration']),
                    'Status': 'Open', 'Close Date': pd.NaT, 'P&L': 0.0, 'Notes': 'Imported from screenshot',
                    'Trade ID': new_id()})
        if problems:
            st.error(" · ".join(problems))
            return
        if new_rows:
            T = pd.concat([T, pd.DataFrame(new_rows)], ignore_index=True)
        if new_rows or n_closed:
            st.session_state.trades = enforce_dtypes(T)
            save_to_cloud(st.session_state.trades)
        st.rerun()


# =====================================================================
#  NAVIGATION + HEADER (shown on every page)
# =====================================================================
def open_new_trade():
    st.session_state.edit_idx = None
    st.session_state.roll_parent_idx = None
    st.session_state.show_form = True


def render_trade_cards(frame, key_prefix, sort_by):
    if frame.empty:
        st.markdown("<div class='empty'>No trades here yet.</div>", unsafe_allow_html=True)
        return
    if sort_by == 'Ticker':
        frame = frame.sort_values(['Ticker', 'Expiration Date'], na_position='last')
    elif sort_by == 'Recent':
        frame = frame.assign(_d=frame.apply(event_date, axis=1)).sort_values('_d', ascending=False, na_position='last')
    else:
        frame = frame.sort_values(['Expiration Date', 'Ticker'], na_position='last')

    for i, row in frame.iterrows():
        ticker, n_con = row['Ticker'], ncon(row)
        is_open = row['Status'] == 'Open'
        strike_str = money(f(row['Strike Price'])) if pd.notna(row['Strike Price']) else "—"
        qty = f" ×{n_con}" if n_con > 1 else ""
        badges, edge = [], "done"
        tp = None
        if is_open:
            val = f(row['Premium Collected'])
            edge = "open"
            if pd.notna(row['Expiration Date']):
                dd = (row['Expiration Date'] - today).days
                color = "red" if dd <= 3 else ("orange" if dd <= 10 else "gray")
                badges.append(f":{color}-badge[{'expired' if dd < 0 else f'{dd}d'}]")
            cp = get_live_price(ticker)
            sd = strike_distance(cp, row['Strike Price'], row['Strategy'])
            if sd is not None:
                edge = "otm" if sd[2] == "pos" else "itm"
                badges.append(f":{'green' if sd[2] == 'pos' else 'red'}-badge[{sd[1]}]")
            tp = take_profit_info(row)
            if tp is not None:
                badges.append(f":{'green' if tp[0] >= TAKE_PROFIT else 'gray'}-badge[TP {tp[0] * 100:.0f}%]")
            if pd.notna(row['Expiration Date']):
                ed = get_next_earnings(ticker)
                if ed is not None and pd.Timestamp(ed) <= row['Expiration Date']:
                    badges.append(f":orange-badge[ER {pd.Timestamp(ed).strftime('%m/%d')}]")
        else:
            val = f(row['P&L'])
            badges.append(f":gray-badge[{row['Status']}]")
        val_str = f":green[+{money(val)}]" if val >= 0 else f":red[{money(val)}]"
        label = f"**{ticker}** · {short(row['Strategy'])} {strike_str}{qty} · {val_str} " + " ".join(badges)

        with st.container(key=f"tc-{edge}-{key_prefix}-{i}"):
            with st.expander(label):
                fmt = lambda x: x.strftime('%Y-%m-%d') if pd.notna(x) else "—"
                pnl_val = f(row['P&L'])
                cells = [("Status", row['Status'], "neutral"), ("Opened", fmt(row['Open Date']), "neutral"),
                         ("Expiration", fmt(row['Expiration Date']), "neutral")]
                if not is_open:
                    cells.append(("Closed", fmt(row['Close Date']), "neutral"))
                cells += [("Strike", hm(f(row['Strike Price'])), "neutral"), ("Contracts", str(n_con), "neutral"),
                          ("Premium", hm(f(row['Premium Collected'])), "accent"),
                          ("Cost basis", hm(f(row['Cost Basis'])) if f(row['Cost Basis']) > 0 else "—", "neutral")]
                if not is_open:
                    cells.append(("P&L", hm(pnl_val), cls(pnl_val)))
                if is_open:
                    cp = get_live_price(ticker)
                    cells.append(("Price now", hm(cp) if cp > 0 else "—", "neutral"))
                    sd = strike_distance(cp, row['Strike Price'], row['Strategy'])
                    if sd is not None:
                        cells.append(("Dist. to strike", sd[1], sd[2]))
                    if tp is not None:
                        cells.append(("Cost to close", hm(tp[1]), "neutral"))
                        cells.append(("Profit captured", f"{tp[0] * 100:.0f}%", "pos" if tp[0] >= TAKE_PROFIT else "neutral"))
                    ed = get_next_earnings(ticker)
                    if ed is not None:
                        before = pd.notna(row['Expiration Date']) and pd.Timestamp(ed) <= row['Expiration Date']
                        cells.append(("Next earnings", pd.Timestamp(ed).strftime('%Y-%m-%d') + (" ⚠️" if before else ""),
                                      "neg" if before else "neutral"))
                m = trade_roc_metrics(row)
                if m is not None:
                    cells.append(("%ROC", f"{m[0] * 100:.2f}%", cls(m[0])))
                    cells.append(("Ann. ROC", f"{m[1] * 100:.1f}%", cls(m[1])))
                st.markdown("<div class='tgrid'>" + "".join(
                    f"<div class='tcell'><div class='tl'>{a}</div><div class='tv {c}'>{b}</div></div>"
                    for a, b, c in cells) + "</div>", unsafe_allow_html=True)

                if pd.notna(row['Notes']) and str(row['Notes']).strip():
                    st.markdown(f"<div class='tnotes'>{row['Notes']}</div>", unsafe_allow_html=True)

                k = f"{key_prefix}_{i}"
                if is_open:
                    a = st.columns(5)
                    if a[0].button("Close", key=f"close_{k}", icon=":material/check:", use_container_width=True):
                        st.session_state.close_idx = i
                        st.session_state.show_close = True
                        st.rerun()
                    if a[1].button("Roll", key=f"roll_{k}", icon=":material/autorenew:", use_container_width=True):
                        st.session_state.roll_parent_idx = i
                        st.session_state.edit_idx = None
                        st.session_state.show_form = True
                        st.rerun()
                    if a[2].button("Assigned", key=f"asg_{k}", icon=":material/assignment_turned_in:", use_container_width=True):
                        st.session_state.confirm = {'kind': 'assign', 'idx': i}
                        st.session_state.show_confirm = True
                        st.rerun()
                    edit_col, del_col = a[3], a[4]
                else:
                    a = st.columns(5)
                    edit_col, del_col = a[0], a[1]
                if edit_col.button("Edit", key=f"edit_{k}", icon=":material/edit:", use_container_width=True):
                    st.session_state.edit_idx = i
                    st.session_state.roll_parent_idx = None
                    st.session_state.show_form = True
                    st.rerun()
                if del_col.button("Delete", key=f"del_{k}", icon=":material/delete:", use_container_width=True):
                    st.session_state.confirm = {'kind': 'delete', 'idx': i}
                    st.session_state.show_confirm = True
                    st.rerun()


# ---------------------------------------------------------------------
#  PAGE: DASHBOARD
# ---------------------------------------------------------------------
def page_dashboard():
    # hero row
    goal_html = ""
    if monthly_goal > 0:
        real_w = max(min(month_realized / monthly_goal, 1), 0) * 100
        pend_w = max(min(month_pending / monthly_goal, 1 - real_w / 100), 0) * 100
        goal_html = (f"<div class='goal-bar'><div class='goal-real' style='width:{real_w:.1f}%'></div>"
                     f"<div class='goal-pend' style='left:{real_w:.1f}%; width:{pend_w:.1f}%'></div></div>"
                     f"<div class='kpi-sub'>of {hm(monthly_goal, 0)} goal · {month_realized / monthly_goal * 100:.0f}% done"
                     f"{f' · +{hm(month_pending, 0)} expiring this month' if month_pending > 0 else ''}</div>")
    else:
        goal_html = (f"<div class='kpi-sub'>{f'+{hm(month_pending, 0)} open premium expiring this month · ' if month_pending > 0 else ''}"
                     f"set a goal below</div>")
    st.markdown(f"""
    <div class="hero-grid">
      <div class="kpi-hero">
        <div class="kpi-label">Total P&amp;L</div>
        <div class="kpi-value {cls(grand_total_pl)}">{hm(grand_total_pl)}</div>
        <div class="kpi-sub">Options {hm(options_pl)} · Stock {hm(realized_stock_pl)}</div>
      </div>
      <div class="kpi-hero">
        <div class="kpi-label">{NOW_NY.strftime('%B')} income</div>
        <div class="kpi-value {cls(month_realized)}">{hm(month_realized)}</div>
        {goal_html}
      </div>
      <div class="kpi-hero" title="Collateral on open contracts.">
        <div class="kpi-label">Capital committed</div>
        <div class="kpi-value accent">{hm(cash_puts + shares_calls, 0) if (cash_puts + shares_calls) > 0 else '—'}</div>
        <div class="kpi-sub">Cash securing puts {hm(cash_puts, 0)} · Shares under calls {hm(shares_calls, 0)}</div>
      </div>
    </div>""", unsafe_allow_html=True)

    wr = f"{win_rate:.1f}%" if len(closed_trades) > 0 else "—"
    cwr = f"{cap_wtd_annual_roc * 100:.1f}%" if cw_den > 0 else "—"
    rca = f"{return_on_capital_ann * 100:.1f}%" if (open_capital_at_risk > 0 and avg_open_dte > 0) else "—"
    st.markdown(f"""
    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-label">Net premium</div><div class="kpi-value {cls(total_premium)}">{hm(total_premium)}</div></div>
      <div class="kpi" title="Annualized premium yield on open capital — {roc_period_open * 100:.2f}% over an avg {avg_open_dte:.0f} DTE.">
        <div class="kpi-label">Return on capital</div><div class="kpi-value {cls(return_on_capital_ann)}">{rca}</div></div>
      <div class="kpi" title="Realized annualized ROC, weighting each closed trade by its cost basis.">
        <div class="kpi-label">Cap-wtd ROC (ann.)</div><div class="kpi-value {cls(cap_wtd_annual_roc) if cw_den > 0 else 'neutral'}">{cwr}</div></div>
      <div class="kpi"><div class="kpi-label">Win rate</div><div class="kpi-value neutral">{wr}</div></div>
      <div class="kpi"><div class="kpi-label">Open options</div><div class="kpi-value accent">{open_positions}</div></div>
    </div>""", unsafe_allow_html=True)

    with st.popover("Monthly goal", icon=":material/flag:"):
        g = st.number_input("Monthly income goal ($)", min_value=0.0, step=100.0, value=float(monthly_goal), format="%.0f")
        if st.button("Save goal", type="primary"):
            if save_setting('monthly_goal', g):
                st.rerun()

    # expiring this week
    st.markdown("<div class='section-title'>Expiring in the next 7 days</div>", unsafe_allow_html=True)
    soon = open_df[open_df['Expiration Date'].notna() &
                   ((open_df['Expiration Date'] - today).dt.days <= 7)].sort_values('Expiration Date') if not open_df.empty else open_df
    if soon.empty:
        st.markdown("<div class='empty'>Nothing expires this week.</div>", unsafe_allow_html=True)
    else:
        cards = ""
        for _, r in soon.iterrows():
            sd = strike_distance(get_live_price(r['Ticker']), r['Strike Price'], r['Strategy'])
            cls_ = "" if sd is None else ("otm" if sd[2] == "pos" else "itm")
            dist = sd[1] if sd else "price n/a"
            dd = (r['Expiration Date'] - today).days
            cards += (f"<div class='exp-card {cls_}'><span class='d'>{r['Expiration Date'].strftime('%a %d %b')} · {dd}d</span>"
                      f"<div class='t'>{r['Ticker']}</div>{short(r['Strategy'])} {hm(f(r['Strike Price']))} ×{ncon(r)}"
                      f" · <span class='{sd[2] if sd else ''}'>{dist}</span></div>")
        st.markdown(f"<div class='exp-strip'>{cards}</div>", unsafe_allow_html=True)

    # alerts: take profit + earnings
    alerts = ""
    for _, r in open_df.iterrows():
        tp = take_profit_info(r)
        if tp is not None and tp[0] >= TAKE_PROFIT:
            alerts += (f"<div class='alert tp'>🎯 <b>{r['Ticker']} {short(r['Strategy'])} {hm(f(r['Strike Price']))}</b> — "
                       f"{tp[0] * 100:.0f}% of max profit captured. Buying back costs about {hm(tp[1])}.</div>")
    er = {}
    for _, r in open_df.iterrows():
        if pd.notna(r['Expiration Date']):
            ed = get_next_earnings(r['Ticker'])
            if ed is not None and pd.Timestamp(ed) <= r['Expiration Date']:
                er[r['Ticker']] = pd.Timestamp(ed).strftime('%b %d')
    if er:
        alerts += ("<div class='alert er'>📢 Earnings before expiration: " +
                   " · ".join(f"<b>{t}</b> ({d})" for t, d in er.items()) + "</div>")
    if alerts:
        st.markdown("<div class='section-title'>Alerts</div>" + alerts, unsafe_allow_html=True)

    # holdings
    holdings = [c for c in cycles if c['shares_now'] > 0]
    if holdings:
        st.markdown("<div class='section-title'>Stock holdings (assigned)</div>", unsafe_allow_html=True)
        html = "<div class='hold-grid'>"
        for c in holdings:
            p = get_live_price(c['ticker'])
            px = p if p > 0 else c['avg_cost']
            stock_pl = (px - c['avg_cost']) * c['shares_now']
            stock_pct = (px - c['avg_cost']) / c['avg_cost'] if c['avg_cost'] > 0 else 0
            be = c['breakeven']
            vs_be = (px - be) * c['shares_now'] if be is not None else 0.0
            vs_pct = vs_be / (be * c['shares_now']) if be else 0.0
            html += f"""
            <div class="hold-card">
              <div class="hold-top"><span class="hold-ticker">{c['ticker']}</span>
                <span class="hold-shares">{c['shares_now']} sh @ {hm(c['avg_cost'])}</span></div>
              <div class="hold-row"><span>Price now</span><b>{hm(px)}</b></div>
              <div class="hold-row"><span>Stock P&amp;L</span><b class="{cls(stock_pl)}">{hm(stock_pl)} ({stock_pct:.1%})</b></div>
              <div class="hold-row"><span>Premiums (put + calls)</span><b class="accent">{hm(c['credits'])}</b></div>
              <div class="hold-row"><span>Adjusted cost basis</span><b class="accent">{hm(be) if be is not None else '—'}</b></div>
              <div class="hold-row"><span>P&amp;L w/ premiums</span><b class="{cls(vs_be)}">{hm(vs_be)} ({vs_pct:.1%})</b></div>
              <div class="hold-foot">Sell calls at {hm(be) if be is not None else '—'}+ to never lock in a loss.</div>
            </div>"""
        st.markdown(html + "</div>", unsafe_allow_html=True)


# ---------------------------------------------------------------------
#  PAGE: TRADES
# ---------------------------------------------------------------------
def page_trades():
    c1, c2, c3 = st.columns([1.3, 1.3, 1], vertical_alignment="bottom")
    with c1:
        view = st.segmented_control("Show", ["Open", "History", "All"], default="Open", key="tr_view") or "Open"
    with c2:
        default_sort = "Recent" if view == "History" else "Expiry"
        sort_by = st.segmented_control("Sort", ["Expiry", "Ticker", "Recent"], default=default_sort,
                                       key=f"tr_sort_{view}") or default_sort
    with c3:
        tks = ["All tickers"] + (sorted(df['Ticker'].dropna().unique().tolist()) if not df.empty else [])
        tk = st.selectbox("Ticker", tks, key="tr_tk", label_visibility="collapsed")

    frame = df if tk == "All tickers" else df[df['Ticker'] == tk]
    if view == "Open":
        frame = frame[frame['Status'] == 'Open']
    elif view == "History":
        counts = {s: int((frame['Status'] == s).sum()) for s in REALIZED}
        opts = [s for s in ["Assigned", "Expired", "Closed", "Rolled"]]
        picked = st.pills("Status", opts, selection_mode="multi", default=opts, key="tr_hist",
                          format_func=lambda s: f"{s} ({counts[s]})", label_visibility="collapsed")
        frame = frame[frame['Status'].isin(picked or opts)]
    render_trade_cards(frame, view.lower(), sort_by)


# ---------------------------------------------------------------------
#  PAGE: WHEEL CYCLES
# ---------------------------------------------------------------------
def page_cycles():
    if not cycles:
        st.markdown("<div class='empty'>Log a trade to start tracking wheel cycles.</div>", unsafe_allow_html=True)
        return
    st.caption("A cycle runs from the first put you sell on a ticker until your shares get called away. "
               "Puts that expire, get rolled or closed before assignment all count toward the cycle.")
    tks = ["All tickers"] + sorted({c['ticker'] for c in cycles})
    tk = st.selectbox("Ticker", tks, key="cy_tk", label_visibility="collapsed")
    sel = [c for c in cycles if tk == "All tickers" or c['ticker'] == tk]
    order = {"Holding shares": 0, "Selling puts": 1, "Completed": 2}
    sel.sort(key=lambda c: (order[c['status']], -(c['start'].value if pd.notna(c['start']) else 0)))

    html = "<div class='cyc-grid'>"
    for c in sel:
        badge = {"Completed": "done", "Holding shares": "hold", "Selling puts": "puts"}[c['status']]
        end = c['end'] if c['end'] is not None else today
        days = max((end - c['start']).days, 1) if pd.notna(c['start']) else 1
        unreal = 0.0
        if c['shares_now'] > 0:
            p = get_live_price(c['ticker'])
            unreal = ((p if p > 0 else c['avg_cost']) - c['avg_cost']) * c['shares_now']
        total = c['premium'] + c['stock_realized'] + unreal
        ret = total / c['capital'] if c['capital'] > 0 else 0.0
        ann = ret * 365 / days
        dates = (f"{c['start'].strftime('%d %b %Y') if pd.notna(c['start']) else '—'} → "
                 f"{c['end'].strftime('%d %b %Y') if c['end'] is not None else 'now'} · {days} days")
        rows = (f"<div class='cyc-row'><span>Put premium</span><b>{hm(c['premium_puts'])}</b></div>"
                f"<div class='cyc-row'><span>Call premium</span><b>{hm(c['premium_calls'])}</b></div>")
        if c['shares_bought'] > 0:
            rows += f"<div class='cyc-row'><span>Assigned</span><b>{c['shares_bought']} sh @ {hm(c['avg_cost'])}</b></div>"
        if c['stock_realized'] != 0:
            rows += f"<div class='cyc-row'><span>Stock P&amp;L (realized)</span><b class='{cls(c['stock_realized'])}'>{hm(c['stock_realized'])}</b></div>"
        if c['shares_now'] > 0:
            rows += (f"<div class='cyc-row'><span>Stock P&amp;L (open)</span><b class='{cls(unreal)}'>{hm(unreal)}</b></div>"
                     f"<div class='cyc-row'><span>Adjusted cost basis</span><b class='accent'>{hm(c['breakeven']) if c['breakeven'] else '—'}</b></div>")
        rows += (f"<div class='cyc-row cyc-total'><span>Cycle P&amp;L</span><b class='{cls(total)}'>{hm(total)}</b></div>"
                 f"<div class='cyc-row'><span>Return on {hm(c['capital'], 0)}</span><b class='{cls(ret)}'>{ret:.1%} · {ann:.0%} ann.</b></div>")
        html += (f"<div class='cyc-card'><div class='cyc-top'><span class='cyc-tk'>{c['ticker']} · #{c['n']}</span>"
                 f"<span class='badge {badge}'>{c['status']}</span></div><div class='cyc-dates'>{dates}</div>{rows}</div>")
    st.markdown(html + "</div>", unsafe_allow_html=True)

    if tk != "All tickers":
        for c in sorted(sel, key=lambda c: c['n'], reverse=True):
            with st.expander(f"Trades in {c['ticker']} cycle #{c['n']} ({len(c['rows'])})"):
                t = df.loc[c['rows']].sort_values('Open Date')
                show = pd.DataFrame({
                    'Opened': t['Open Date'].dt.strftime('%Y-%m-%d'), 'Type': t['Strategy'].map(short),
                    'Strike': t['Strike Price'], 'Qty': t['# Contracts'],
                    'Expiration': t['Expiration Date'].dt.strftime('%Y-%m-%d'), 'Status': t['Status'],
                    'Premium': t['Premium Collected'], 'P&L': t['P&L']})
                st.dataframe(show, hide_index=True, use_container_width=True, column_config={
                    'Strike': st.column_config.NumberColumn(format="$%.2f"),
                    'Premium': st.column_config.NumberColumn(format="$%.2f"),
                    'P&L': st.column_config.NumberColumn(format="$%.2f")})


# ---------------------------------------------------------------------
#  PAGE: ANALYTICS
# ---------------------------------------------------------------------
def ticker_summary(tk):
    t_df = df[df['Ticker'] == tk]
    open_p = t_df[t_df['Status'] == 'Open']['Premium Collected'].sum()
    closed_p = t_df[t_df['Status'] != 'Open']['P&L'].sum()
    stock_realized = sum(c['stock_realized'] for c in cycles if c['ticker'] == tk)
    realized = t_df[t_df['Status'].isin(REALIZED)]
    wr = (1 - len(realized[realized['P&L'] < 0]) / len(realized)) * 100 if len(realized) else None
    cur = current_cycle.get(tk)
    return {'net_prem': float(open_p + closed_p), 'realized_opt': float(closed_p), 'stock_realized': stock_realized,
            'total_pl': float(closed_p) + stock_realized, 'wr': wr,
            'n_open': int((t_df['Status'] == 'Open').sum()), 'n_trades': len(t_df),
            'n_cycles': sum(1 for c in cycles if c['ticker'] == tk and c['status'] == 'Completed'),
            'current_shares': cur['shares_now'] if cur else 0, 'avg_cost': cur['avg_cost'] if cur else 0.0,
            'breakeven': cur['breakeven'] if cur else None}


def page_analytics():
    st.markdown("<div class='section-title'>Ticker performance</div>", unsafe_allow_html=True)
    if not df.empty and len(df['Ticker'].dropna().unique()) > 0:
        sel_tk = st.selectbox("Ticker", sorted(df['Ticker'].dropna().unique().tolist()), key="perf_tk",
                              label_visibility="collapsed")
        s = ticker_summary(sel_tk)
        card = lambda l, v, c="neutral": f"<div class='kpi'><div class='kpi-label'>{l}</div><div class='kpi-value {c}'>{v}</div></div>"
        h = "<div class='kpi-grid'>"
        h += card("Net premium", hm(s['net_prem']), cls(s['net_prem']))
        h += card("Realized options P&amp;L", hm(s['realized_opt']), cls(s['realized_opt']))
        if s['stock_realized'] != 0:
            h += card("Realized stock P&amp;L", hm(s['stock_realized']), cls(s['stock_realized']))
        h += card("Total realized P&amp;L", hm(s['total_pl']), cls(s['total_pl']))
        h += card("Win rate", f"{s['wr']:.1f}%" if s['wr'] is not None else "—")
        h += card("Trades (open / total)", f"{s['n_open']} / {s['n_trades']}", "accent")
        h += card("Completed cycles", str(s['n_cycles']), "accent")
        if s['current_shares'] > 0:
            h += card("Shares held", f"{s['current_shares']} @ {hm(s['avg_cost'])}")
            if s['breakeven'] is not None:
                h += card("Adjusted cost basis", hm(s['breakeven']), "accent")
        st.markdown(h + "</div>", unsafe_allow_html=True)
    else:
        st.markdown("<div class='empty'>Add trades to see per-ticker performance.</div>", unsafe_allow_html=True)

    # ---- monthly gains, by the date P&L was realized ----
    st.markdown("<div class='section-title'>Monthly gains</div>", unsafe_allow_html=True)
    realized_df = df[df['Status'].isin(REALIZED)].copy() if not df.empty else pd.DataFrame()
    if not realized_df.empty:
        realized_df['Realized Date'] = realized_df.apply(event_date, axis=1)
        realized_df = realized_df.dropna(subset=['Realized Date'])
    years = {TODAY_D.year}
    if not realized_df.empty:
        years |= set(realized_df['Realized Date'].dt.year.astype(int).tolist())
    years = sorted(years)
    gains = pd.DataFrame(0.0, index=years, columns=MONTHS)
    for _, r in realized_df.iterrows():
        gains.at[int(r['Realized Date'].year), r['Realized Date'].strftime('%b')] += f(r['P&L'])
    gains['Yearly Total'] = gains.sum(axis=1)

    y1, y2 = st.columns([1, 2], vertical_alignment="bottom")
    with y1:
        year = st.selectbox("Year", years, index=len(years) - 1, key="mg_year")
    with y2:
        yt = gains.loc[year, 'Yearly Total']
        st.markdown(f"<span style='color:#8CA3B8; font-size:.78rem; text-transform:uppercase; letter-spacing:.08em;'>"
                    f"{year} total&nbsp;&nbsp;</span><span class='{cls(yt)} num' style='font-size:1.3rem; font-weight:700;'>"
                    f"{hm(yt)}</span>", unsafe_allow_html=True)

    series = gains.loc[year].drop('Yearly Total')
    chart_df = pd.DataFrame({'Month': series.index, 'Gain': series.values.astype(float)})
    base = alt.Chart(chart_df).encode(
        x=alt.X('Month:N', sort=MONTHS, axis=alt.Axis(title=None, labelAngle=0, labelColor='#8CA3B8', labelFontSize=11)),
        y=alt.Y('Gain:Q', axis=alt.Axis(title=None, format='$,.0f', labelColor='#8CA3B8',
                                        gridColor='rgba(169,205,231,0.08)', labelFontSize=11)),
        tooltip=[alt.Tooltip('Month:N'), alt.Tooltip('Gain:Q', format='$,.2f', title='Gain')])
    bars = base.mark_bar(cornerRadiusEnd=5).encode(
        color=alt.condition('datum.Gain >= 0', alt.value('#A9CDE7'), alt.value('#F87171')))
    lp = base.transform_filter('datum.Gain > 0').mark_text(dy=-9, color='#E8EDF2', fontSize=10.5, fontWeight='bold'
                                                          ).encode(text=alt.Text('Gain:Q', format='$,.0f'))
    ln = base.transform_filter('datum.Gain < 0').mark_text(dy=12, color='#F87171', fontSize=10.5, fontWeight='bold'
                                                          ).encode(text=alt.Text('Gain:Q', format='$,.0f'))
    layers = [bars, lp, ln]
    if monthly_goal > 0:
        layers.append(alt.Chart(pd.DataFrame({'g': [monthly_goal]})).mark_rule(
            color='#FBBF24', strokeDash=[4, 4], opacity=.7).encode(y='g:Q'))
    st.altair_chart(alt.layer(*layers).properties(height=320).configure_view(strokeWidth=0)
                    .configure_axis(domainOpacity=0, tickOpacity=0), use_container_width=True)
    if monthly_goal > 0:
        st.caption(f"Dashed line: your {hm(monthly_goal, 0).replace('&#36;', '$')}/month goal.")
    with st.expander("Monthly table (all years)"):
        st.dataframe(gains.style.format("${:,.2f}"), use_container_width=True)

    # ---- cumulative equity curve ----
    st.markdown("<div class='section-title'>Cumulative equity curve</div>", unsafe_allow_html=True)
    if realized_df.empty:
        st.markdown("<div class='empty'>Your equity curve appears once trades close.</div>", unsafe_allow_html=True)
        return
    eq = realized_df.sort_values('Realized Date').copy()
    eq['P&L'] = pd.to_numeric(eq['P&L'], errors='coerce').fillna(0.0)
    eq['Cumulative'] = eq['P&L'].cumsum()
    curve = eq.groupby('Realized Date', as_index=False)['Cumulative'].last()
    eb = alt.Chart(curve).encode(
        x=alt.X('Realized Date:T', axis=alt.Axis(title=None, labelColor='#8CA3B8', format='%b %d', labelFontSize=11, gridOpacity=0)),
        y=alt.Y('Cumulative:Q', axis=alt.Axis(title=None, format='$,.0f', labelColor='#8CA3B8',
                                              gridColor='rgba(169,205,231,0.08)', labelFontSize=11)),
        tooltip=[alt.Tooltip('Realized Date:T', title='Date'), alt.Tooltip('Cumulative:Q', format='$,.2f', title='Cumulative P&L')])
    area = eb.mark_area(line={'color': '#A9CDE7'}, color=alt.Gradient(
        gradient='linear', stops=[alt.GradientStop(color='rgba(169,205,231,0.28)', offset=0),
                                  alt.GradientStop(color='rgba(169,205,231,0.02)', offset=1)], x1=1, x2=1, y1=1, y2=0))
    chart = (area + eb.mark_line(color='#A9CDE7', strokeWidth=2) + eb.mark_point(color='#A9CDE7', filled=True, size=30))
    st.altair_chart(chart.properties(height=300).configure_view(strokeWidth=0)
                    .configure_axis(domainOpacity=0, tickOpacity=0), use_container_width=True)


# =====================================================================
#  RUN
# =====================================================================
pg = st.navigation([
    st.Page(page_dashboard, title="Dashboard", icon=":material/space_dashboard:", default=True),
    st.Page(page_trades, title=f"Trades ({open_positions} open)", icon=":material/receipt_long:", url_path="trades"),
    st.Page(page_cycles, title="Wheel cycles", icon=":material/autorenew:", url_path="cycles"),
    st.Page(page_analytics, title="Analytics", icon=":material/insights:", url_path="analytics"),
], position="top")

h1, h2, h3 = st.columns([2.6, 1, 1], vertical_alignment="center")
with h1:
    st.markdown("<div class='brand'><span class='brand-name'>Luke Bruni Invests</span>"
                "<span class='brand-title'>Wheel Strategy Log</span></div>", unsafe_allow_html=True)
with h2:
    if st.button("New trade", type="primary", icon=":material/add:", use_container_width=True):
        open_new_trade()
        st.rerun()
with h3:
    if st.button("From screenshot", icon=":material/photo_camera:", use_container_width=True):
        st.session_state.show_import = True
        st.rerun()

# open at most one dialog per run; reset the flag so closing with X doesn't reopen it
if st.session_state.show_form:
    st.session_state.show_form = False
    trade_dialog()
elif st.session_state.show_close:
    st.session_state.show_close = False
    close_dialog()
elif st.session_state.show_confirm:
    st.session_state.show_confirm = False
    confirm_dialog()
elif st.session_state.show_import:
    st.session_state.show_import = False
    import_dialog()

pg.run()
