import streamlit as st
import pandas as pd
import numpy as np
import requests
import sqlite3
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from streamlit_autorefresh import st_autorefresh

st.set_page_config(page_title="Demo V2 Spot", page_icon="🟢", layout="wide")

API = "https://api.binance.com"
DB = "demo_v2.db"
START_BALANCE = 1000.0
FEE = 0.001
STOP_PERCENT = 0.03

st.title("🟢 DEMO V2 - BINANCE SPOT")
st.caption("Sanal otomatik al-sat sistemi | Kaldıraçsız")

# Sayfa açıkken 30 saniyede bir yenile
st_autorefresh(interval=30000, key="refresh")

def connect():
    con = sqlite3.connect(DB, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with connect() as con:
        con.execute("""
        CREATE TABLE IF NOT EXISTS account(
            id INTEGER PRIMARY KEY,
            cash REAL,
            bot INTEGER
        )""")
        con.execute("""
        CREATE TABLE IF NOT EXISTS positions(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT UNIQUE,
            qty REAL,
            entry REAL,
            cost REAL,
            stop REAL,
            opened TEXT
        )""")
        con.execute("""
        CREATE TABLE IF NOT EXISTS trades(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT,
            entry REAL,
            exit REAL,
            qty REAL,
            pnl REAL,
            reason TEXT,
            opened TEXT,
            closed TEXT
        )""")
        con.execute("""
        CREATE TABLE IF NOT EXISTS cooldown(
            symbol TEXT PRIMARY KEY,
            last_entry REAL
        )""")
        con.execute(
            "INSERT OR IGNORE INTO account VALUES(1, ?, 0)",
            (START_BALANCE,)
        )

init_db()

def get_account():
    with connect() as con:
        return dict(con.execute(
            "SELECT * FROM account WHERE id=1"
        ).fetchone())

def set_bot(value):
    with connect() as con:
        con.execute(
            "UPDATE account SET bot=? WHERE id=1",
            (int(value),)
        )

def get_positions():
    with connect() as con:
        return [dict(x) for x in con.execute(
            "SELECT * FROM positions ORDER BY id"
        ).fetchall()]

def get_history():
    with connect() as con:
        return [dict(x) for x in con.execute(
            "SELECT * FROM trades ORDER BY id DESC LIMIT 200"
        ).fetchall()]

@st.cache_data(ttl=10)
def get_prices():
    r = requests.get(
        API + "/api/v3/ticker/price",
        timeout=20
    )
    r.raise_for_status()
    return {
        x["symbol"]: float(x["price"])
        for x in r.json()
    }

@st.cache_data(ttl=900)
def get_top_coins():
    info = requests.get(
        API + "/api/v3/exchangeInfo",
        timeout=25
    ).json()

    allowed = {
        x["symbol"] for x in info["symbols"]
        if x["status"] == "TRADING"
        and x["quoteAsset"] == "USDT"
        and x.get("isSpotTradingAllowed", True)
    }

    excluded = {
        "USDT", "USDC", "FDUSD", "TUSD",
        "DAI", "BUSD", "EUR", "TRY",
        "BRL", "GBP", "AUD", "USDP"
    }

    tickers = requests.get(
        API + "/api/v3/ticker/24hr",
        timeout=25
    ).json()

    rows = []

    for t in tickers:
        symbol = t["symbol"]

        if symbol not in allowed:
            continue

        if not symbol.endswith("USDT"):
            continue

        if symbol[:-4] in excluded:
            continue

        try:
            volume = float(t["quoteVolume"])
            change = float(t["priceChangePercent"])
            rows.append((symbol, volume, change))
        except (ValueError, KeyError):
            pass

    rows.sort(key=lambda x: x[1], reverse=True)
    return rows[:150]

@st.cache_data(ttl=900)
def get_candles(symbol, interval):
    r = requests.get(
        API + "/api/v3/klines",
        params={
            "symbol": symbol,
            "interval": interval,
            "limit": 230
        },
        timeout=20
    )
    r.raise_for_status()

    columns = [
        "time", "open", "high", "low", "close",
        "volume", "close_time", "qv", "trades",
        "tb", "tq", "ignore"
    ]

    df = pd.DataFrame(r.json(), columns=columns)

    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col])

    return df

def indicators(df):
    if len(df) < 205:
        return None

    x = df.copy()

    c = x["close"]
    h = x["high"]
    l = x["low"]

    x["ema20"] = c.ewm(span=20, adjust=False).mean()
    x["ema50"] = c.ewm(span=50, adjust=False).mean()
    x["ema200"] = c.ewm(span=200, adjust=False).mean()

    delta = c.diff()

    gain = delta.clip(lower=0).ewm(
        alpha=1/14, adjust=False
    ).mean()

    loss = (-delta.clip(upper=0)).ewm(
        alpha=1/14, adjust=False
    ).mean()

    rs = gain / loss.replace(0, np.nan)
    x["rsi"] = 100 - (100 / (1 + rs))

    prev = c.shift(1)

    tr = pd.concat([
        h-l,
        (h-prev).abs(),
        (l-prev).abs()
    ], axis=1).max(axis=1)

    atr = tr.ewm(
        alpha=1/14, adjust=False
    ).mean()

    up = h.diff()
    down = -l.diff()

    plus = up.where(
        (up > down) & (up > 0), 0
    )

    minus = down.where(
        (down > up) & (down > 0), 0
    )

    pdi = 100 * plus.ewm(
        alpha=1/14, adjust=False
    ).mean() / atr.replace(0, np.nan)

    mdi = 100 * minus.ewm(
        alpha=1/14, adjust=False
    ).mean() / atr.replace(0, np.nan)

    dx = 100 * (pdi-mdi).abs() / (
        pdi+mdi
    ).replace(0, np.nan)

    x["adx"] = dx.ewm(
        alpha=1/14, adjust=False
    ).mean()

    x["pdi"] = pdi
    x["mdi"] = mdi

    x["vol_avg"] = x["volume"].rolling(20).mean()
    x["vol_ratio"] = x["volume"] / x["vol_avg"].replace(0, np.nan)

    return x

def analyze(symbol):
    try:
        daily = indicators(get_candles(symbol, "1d"))
        four = indicators(get_candles(symbol, "4h"))
        hourly = indicators(get_candles(symbol, "1h"))

        if daily is None or four is None or hourly is None:
            return None

        # Son tamamlanmış mum
        d = daily.iloc[-2]
        h4 = four.iloc[-2]
        h1 = hourly.iloc[-2]

        daily_ok = (
            d.close > d.ema200
            and d.ema20 > d.ema50
        )

        four_ok = (
            h4.close > h4.ema50
            and h4.ema20 > h4.ema50
        )

        hourly_ok = (
            h1.close > h1.ema20
            and h1.ema20 > h1.ema50
            and 50 <= h1.rsi <= 68
            and h1.adx >= 18
            and h1.pdi > h1.mdi
            and h1.vol_ratio >= 0.8
        )

        if daily_ok and four_ok and hourly_ok:
            signal = "ALIM ADAYI"
        elif not daily_ok:
            signal = "RİSKLİ"
        else:
            signal = "BEKLE / TEYİT"

        return {
            "Coin": symbol,
            "Sinyal": signal,
            "Analiz fiyatı": float(h1.close),
            "RSI": float(h1.rsi),
            "ADX": float(h1.adx),
            "Hacim oranı": float(h1.vol_ratio)
        }

    except Exception:
        return None

def open_demo(symbol, price, allocation, max_positions):
    account = get_account()
    positions = get_positions()

    if any(p["symbol"] == symbol for p in positions):
        return False

    if len(positions) >= max_positions:
        return False

    if account["cash"] < 10:
        return False

    with connect() as con:
        old = con.execute(
            "SELECT last_entry FROM cooldown WHERE symbol=?",
            (symbol,)
        ).fetchone()

    if old and time.time() - old["last_entry"] < 4 * 3600:
        return False

    budget = min(
        account["cash"],
        account["cash"] * allocation / 100
    )

    qty = budget / (price * (1 + FEE))
    cost = qty * price * (1 + FEE)

    if cost > account["cash"] or qty <= 0:
        return False

    stop = price * (1 - STOP_PERCENT)
    now = datetime.now().isoformat()

    with connect() as con:
        con.execute(
            "UPDATE account SET cash=cash-? WHERE id=1",
            (cost,)
        )

        con.execute("""
            INSERT INTO positions
            (symbol, qty, entry, cost, stop, opened)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (symbol, qty, price, cost, stop, now))

        con.execute("""
            INSERT INTO cooldown(symbol,last_entry)
            VALUES (?,?)
            ON CONFLICT(symbol)
            DO UPDATE SET last_entry=excluded.last_entry
        """, (symbol, time.time()))

    return True

def close_demo(position, price, reason):
    qty = position["qty"]
    proceeds = qty * price * (1 - FEE)
    cost = position["cost"]
    pnl = proceeds - cost
    now = datetime.now().isoformat()

    with connect() as con:
        con.execute(
            "UPDATE account SET cash=cash+? WHERE id=1",
            (proceeds,)
        )

        con.execute("""
            INSERT INTO trades
            (symbol, entry, exit, qty, pnl, reason, opened, closed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            position["symbol"],
            position["entry"],
            price,
            qty,
            pnl,
            reason,
            position["opened"],
            now
        ))

        con.execute(
            "DELETE FROM positions WHERE id=?",
            (position["id"],)
        )

def check_stops(prices):
    for p in get_positions():
        price = prices.get(p["symbol"])

        if price is not None and price <= p["stop"]:
            close_demo(p, price, "STOP -3%")

# -------------------- AYARLAR --------------------

st.sidebar.header("Demo ayarları")

allocation = st.sidebar.slider(
    "Her işlemde kullanılacak nakit %",
    5, 30, 10, 5
)

max_positions = st.sidebar.slider(
    "Maksimum açık pozisyon",
    1, 20, 8
)

st.sidebar.write("Stop-loss: -%3")
st.sidebar.write("Komisyon: alış %0,10 + satış %0,10")
st.sidebar.write("Coin sayısı: İlk 150")

# -------------------- VERİ --------------------

try:
    prices = get_prices()
    universe = get_top_coins()
except Exception as e:
    st.error(f"Binance verisi alınamadı: {e}")
    st.stop()

check_stops(prices)

# -------------------- TARAMA --------------------

@st.cache_data(ttl=900)
def scan_market(universe):
    results = []

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {
            pool.submit(analyze, row[0]): row
            for row in universe
        }

        for future in as_completed(futures):
            result = future.result()

            if result:
                symbol, volume, change = futures[future]
                result["24s değişim %"] = change
                result["24s hacim USDT"] = volume
                results.append(result)

    return pd.DataFrame(results)

with st.spinner("İlk 150 coin taranıyor..."):
    scan = scan_market(tuple(universe))

# -------------------- ROBOT --------------------

account = get_account()
positions = get_positions()

c1, c2, c3 = st.columns(3)
c1.metric("Sanal bakiye", f"{account['cash']:.2f} USDT")
c2.metric("Açık pozisyon", len(positions))
c3.metric(
    "Robot",
    "AÇIK" if account["bot"] else "KAPALI"
)

if account["bot"]:
    if st.button("Robotu durdur"):
        set_bot(False)
        st.rerun()
else:
    if st.button("Otomatik al-satı başlat"):
        set_bot(True)
        st.rerun()

# Otomatik sanal alım
if account["bot"] and not scan.empty:
    bought = []

    for _, row in scan.iterrows():
        if row["Sinyal"] != "ALIM ADAYI":
            continue

        live_price = prices.get(row["Coin"])

        if live_price and open_demo(
            row["Coin"],
            live_price,
            allocation,
            max_positions
        ):
            bought.append(row["Coin"])

    if bought:
        st.success("Sanal alım: " + ", ".join(bought))

# -------------------- AÇIK POZİSYONLAR --------------------

st.subheader("Açık pozisyonlar")

positions = get_positions()

if positions:
    rows = []

    for p in positions:
        live = prices.get(p["symbol"], p["entry"])
        estimated = p["qty"] * live * (1-FEE) - p["cost"]

        rows.append({
            "Coin": p["symbol"],
            "Alış": p["entry"],
            "Anlık": live,
            "Stop": p["stop"],
            "Tahmini K/Z": estimated
        })

    st.dataframe(
        pd.DataFrame(rows),
        use_container_width=True,
        hide_index=True
    )

    for p in positions:
        live = prices.get(p["symbol"], p["entry"])

        col1, col2, col3 = st.columns([2, 2, 1])
        col1.write(p["symbol"])
        col2.write(f"{live:.8g} USDT")

        if col3.button("Demo sat", key=f"sell_{p['id']}"):
            close_demo(p, live, "MANUEL SATIŞ")
            st.rerun()
else:
    st.info("Açık sanal pozisyon yok.")

# -------------------- TARAMA SONUÇLARI --------------------

st.subheader("İlk 150 coin tarama sonuçları")

if not scan.empty:
    st.dataframe(
        scan.round(3),
        use_container_width=True,
        hide_index=True
    )

    st.write(
        "Alım adayı:",
        int((scan["Sinyal"] == "ALIM ADAYI").sum())
    )
else:
    st.warning("Analiz edilebilir coin bulunamadı.")

# -------------------- İŞLEM GEÇMİŞİ --------------------

st.subheader("Kapanan işlemler")

history = get_history()

if history:
    df = pd.DataFrame(history)

    total_pnl = df["pnl"].sum()
    win_rate = (df["pnl"] > 0).mean() * 100

    c1, c2, c3 = st.columns(3)
    c1.metric("Toplam K/Z", f"{total_pnl:.2f} USDT")
    c2.metric("Başarı oranı", f"{win_rate:.1f}%")
    c3.metric("İşlem sayısı", len(df))

    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True
    )
else:
    st.info("Henüz kapanan işlem yok.")

st.caption(
    "Bu sistem yalnızca sanal işlem yapar. Stop kontrolü yaklaşık "
    "30 saniyelik yenileme döngüsünde gerçekleşir. Fiyat boşluklarında "
    "satış stop seviyesinden daha aşağıda olabilir. Uygulama kapalıyken "
    "otomasyon çalışmaz. Bulut veritabanı kalıcılığı garanti edilmez."
)
