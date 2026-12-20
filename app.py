import streamlit as st
import pandas as pd
import numpy as np
import requests
import sqlite3
import time
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

# --------------------------------------------------
# DEMO V2 - BINANCE SPOT
# Gerçek emir göndermez. API anahtarı kullanmaz.
# --------------------------------------------------

st.set_page_config(
    page_title="Demo V2 - Binance Spot",
    page_icon="🟢",
    layout="wide"
)

DB_FILE = "demo_v2.db"
INITIAL_BALANCE = 1000.0
COMMISSION = 0.001
STOP_LOSS = 0.03
MAX_COINS = 150

BASE_URLS = [
    "https://data-api.binance.vision",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api.binance.com",
]

session = requests.Session()
session.headers.update({"User-Agent": "DemoV2-PaperTrading/1.0"})


# --------------------------------------------------
# VERİTABANI
# --------------------------------------------------

def db():
    return sqlite3.connect(DB_FILE, timeout=20)



def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS account (
                id INTEGER PRIMARY KEY CHECK(id=1),
                cash REAL NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                symbol TEXT PRIMARY KEY,
                entry REAL NOT NULL,
                qty REAL NOT NULL,
                cost REAL NOT NULL,
                opened TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT,
                side TEXT,
                price REAL,
                qty REAL,
                fee REAL,
                pnl REAL,
                time TEXT
            )
        """)

        # Eski işlem tablosunu yeni yapıya uyarla
        columns = {
            row[1] for row in
            con.execute("PRAGMA table_info(trades)").fetchall()
        }

        required_columns = {
            "id": "INTEGER",
            "symbol": "TEXT",
            "side": "TEXT",
            "price": "REAL",
            "qty": "REAL",
            "fee": "REAL",
            "pnl": "REAL",
            "time": "TEXT"
        }

        for column, data_type in required_columns.items():
            if column not in columns:
                con.execute(
                    f"ALTER TABLE trades ADD COLUMN {column} {data_type}"
                )

        row = con.execute(
            "SELECT cash FROM account WHERE id=1"
        ).fetchone()

        if row is None:
            con.execute(
                "INSERT INTO account (id, cash) VALUES (1, ?)",
                (INITIAL_BALANCE,)
            )



def get_cash():
    with db() as con:
        row = con.execute(
            "SELECT cash FROM account WHERE id=1"
        ).fetchone()
    return float(row[0])


def set_cash(value):
    with db() as con:
        con.execute(
            "UPDATE account SET cash=? WHERE id=1",
            (float(value),)
        )


def get_positions():
    with db() as con:
        rows = con.execute("""
            SELECT symbol, entry, qty, cost, opened
            FROM positions ORDER BY opened DESC
        """).fetchall()
    return [
        {
            "symbol": r[0],
            "entry": float(r[1]),
            "qty": float(r[2]),
            "cost": float(r[3]),
            "opened": r[4]
        }
        for r in rows
    ]


def get_trades():
    with db() as con:
        rows = con.execute("""
            SELECT time, symbol, side, price, qty, fee, pnl
            FROM trades ORDER BY id DESC LIMIT 100
        """).fetchall()
    return rows


def open_position(symbol, price, allocation_pct):
    cash = get_cash()
    positions = get_positions()

    if any(p["symbol"] == symbol for p in positions):
        return False, "Bu coin zaten açık pozisyonda."

    if cash <= 0:
        return False, "Kullanılabilir sanal bakiye yok."

    spend = cash * allocation_pct / 100
    fee = spend * COMMISSION
    total_cost = spend + fee

    if total_cost > cash:
        spend = cash / (1 + COMMISSION)
        fee = spend * COMMISSION
        total_cost = spend + fee

    if spend <= 0 or price <= 0:
        return False, "Geçersiz işlem tutarı."

    qty = spend / price
    new_cash = cash - total_cost

    with db() as con:
        con.execute(
            "UPDATE account SET cash=? WHERE id=1",
            (new_cash,)
        )
        con.execute("""
            INSERT INTO positions
            (symbol, entry, qty, cost, opened)
            VALUES (?, ?, ?, ?, ?)
        """, (
            symbol, price, qty, total_cost,
            datetime.now(timezone.utc).isoformat()
        ))
        con.execute("""
            INSERT INTO trades
            (symbol, side, price, qty, fee, pnl, time)
            VALUES (?, 'ALIŞ', ?, ?, ?, 0, ?)
        """, (
            symbol, price, qty, fee,
            datetime.now(timezone.utc).isoformat()
        ))

    return True, "Demo alış gerçekleşti."


def close_position(position, price, reason):
    if price <= 0:
        return False

    proceeds_before_fee = position["qty"] * price
    sell_fee = proceeds_before_fee * COMMISSION
    proceeds = proceeds_before_fee - sell_fee
    pnl = proceeds - position["cost"]

    cash = get_cash()

    with db() as con:
        con.execute(
            "UPDATE account SET cash=? WHERE id=1",
            (cash + proceeds,)
        )
        con.execute(
            "DELETE FROM positions WHERE symbol=?",
            (position["symbol"],)
        )
        con.execute("""
            INSERT INTO trades
            (symbol, side, price, qty, fee, pnl, time)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            position["symbol"],
            "SATIŞ - " + reason,
            price,
            position["qty"],
            sell_fee,
            pnl,
            datetime.now(timezone.utc).isoformat()
        ))

    return True


# --------------------------------------------------
# BINANCE VERİSİ - ALTERNATİF ADRESLER
# --------------------------------------------------

def api_get(path, params=None, timeout=12):
    errors = []

    for base in BASE_URLS:
        try:
            response = session.get(
                base + path,
                params=params,
                timeout=timeout
            )
            response.raise_for_status()
            return response.json()
        except Exception as e:
            errors.append(f"{base}: {str(e)[:120]}")

    raise RuntimeError(
        "Binance veri adreslerine erişilemedi. "
        + " | ".join(errors)
    )


def get_market_list():
    data = api_get("/api/v3/ticker/24hr")

    excluded = (
        "USDC", "FDUSD", "TUSD", "USDP", "DAI",
        "USDE", "EUR", "TRY", "BRL", "GBP",
        "BUSD", "UST", "PAX"
    )

    coins = []

    for item in data:
        symbol = item.get("symbol", "")

        if not symbol.endswith("USDT"):
            continue

        base = symbol[:-4]

        if any(base.endswith(x) for x in excluded):
            continue

        try:
            quote_volume = float(item.get("quoteVolume", 0))
            price = float(item.get("lastPrice", 0))
        except (TypeError, ValueError):
            continue

        if quote_volume <= 0 or price <= 0:
            continue

        coins.append({
            "symbol": symbol,
            "price": price,
            "volume": quote_volume,
            "change": float(item.get("priceChangePercent", 0))
        })

    coins.sort(key=lambda x: x["volume"], reverse=True)
    return coins[:MAX_COINS]


def get_price_map():
    data = api_get("/api/v3/ticker/price")
    return {
        x["symbol"]: float(x["price"])
        for x in data
        if x.get("symbol", "").endswith("USDT")
    }


def get_candles(symbol, interval, limit=220):
    data = api_get(
        "/api/v3/klines",
        {
            "symbol": symbol,
            "interval": interval,
            "limit": limit
        }
    )

    columns = [
        "time", "open", "high", "low", "close",
        "volume", "close_time", "quote_volume",
        "trades", "taker_buy_base",
        "taker_buy_quote", "ignore"
    ]

    df = pd.DataFrame(data, columns=columns)

    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    return df


# --------------------------------------------------
# TEKNİK GÖSTERGELER
# --------------------------------------------------

def add_indicators(df):
    df = df.copy()

    close = df["close"]
    high = df["high"]
    low = df["low"]
    volume = df["volume"]

    df["ema20"] = close.ewm(span=20, adjust=False).mean()
    df["ema50"] = close.ewm(span=50, adjust=False).mean()
    df["ema200"] = close.ewm(span=200, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1/14, adjust=False, min_periods=14
    ).mean()
    avg_loss = loss.ewm(
        alpha=1/14, adjust=False, min_periods=14
    ).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)
    df["rsi"] = 100 - (100 / (1 + rs))
    df["rsi"] = df["rsi"].fillna(50)

    prev_close = close.shift(1)

    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)

    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where(
            (up_move > down_move) & (up_move > 0),
            up_move, 0
        ), index=df.index
    )

    minus_dm = pd.Series(
        np.where(
            (down_move > up_move) & (down_move > 0),
            down_move, 0
        ), index=df.index
    )

    atr = tr.ewm(alpha=1/14, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(
        alpha=1/14, adjust=False
    ).mean() / atr.replace(0, np.nan)

    minus_di = 100 * minus_dm.ewm(
        alpha=1/14, adjust=False
    ).mean() / atr.replace(0, np.nan)

    dx = (
        (plus_di - minus_di).abs()
        / (plus_di + minus_di).replace(0, np.nan)
    ) * 100

    df["adx"] = dx.ewm(
        alpha=1/14, adjust=False
    ).mean().fillna(0)

    df["pdi"] = plus_di.fillna(0)
    df["mdi"] = minus_di.fillna(0)

    df["volume_avg"] = volume.rolling(20).mean()
    df["volume_ratio"] = (
        volume / df["volume_avg"].replace(0, np.nan)
    ).fillna(0)

    return df


# --------------------------------------------------
# SİNYAL MANTIĞI
# Günlük yön + 4 saat teyit + 1 saat giriş
# --------------------------------------------------

def analyze_coin(coin):
    symbol = coin["symbol"]

    try:
        daily = add_indicators(get_candles(symbol, "1d"))
        four_h = add_indicators(get_candles(symbol, "4h"))
        one_h = add_indicators(get_candles(symbol, "1h"))

        d = daily.iloc[-2]
        h4 = four_h.iloc[-2]
        h1 = one_h.iloc[-2]

        daily_up = (
            d["close"] > d["ema50"]
            and d["ema50"] > d["ema200"]
        )

        four_h_up = (
            h4["close"] > h4["ema20"]
            and h4["ema20"] > h4["ema50"]
            and h4["rsi"] >= 50
            and h4["pdi"] > h4["mdi"]
        )

        hourly_entry = (
            h1["close"] > h1["ema20"]
            and h1["rsi"] >= 50
            and h1["rsi"] <= 72
            and h1["adx"] >= 18
            and h1["pdi"] > h1["mdi"]
            and h1["volume_ratio"] >= 0.8
        )

        signal = "BEKLE"

        if daily_up and four_h_up and hourly_entry:
            signal = "ALIM ADAYI"
        elif daily_up and four_h_up:
            signal = "TEYİT BEKLE"

        return {
            "Coin": symbol,
            "Fiyat": coin["price"],
            "24s Değişim %": coin["change"],
            "24s Hacim (USDT)": coin["volume"],
            "Günlük Yön": "YUKARI" if daily_up else "ZAYIF",
            "4s Teyit": "VAR" if four_h_up else "YOK",
            "1s RSI": round(float(h1["rsi"]), 1),
            "1s ADX": round(float(h1["adx"]), 1),
            "Hacim Oranı": round(float(h1["volume_ratio"]), 2),
            "Sinyal": signal
        }

    except Exception:
        return None


# --------------------------------------------------
# ARAYÜZ
# --------------------------------------------------

init_db()

st.title("🟢 DEMO V2 - BINANCE SPOT")
st.caption(
    "Sanal otomatik al-sat sistemi | Kaldıraçsız | "
    "Gerçek emir göndermez"
)

with st.sidebar:
    st.header("Demo ayarları")

    allocation = st.slider(
        "Her işlemde kullanılacak nakit %",
        min_value=5,
        max_value=30,
        value=10,
        step=1
    )

    max_positions = st.slider(
        "Maksimum açık pozisyon",
        min_value=1,
        max_value=20,
        value=8
    )

    st.markdown("**Stop-loss:** -%3")
    st.markdown("**Komisyon:** alış %0,10 + satış %0,10")
    st.markdown("**Coin sayısı:** İlk 150")

    bot_on = st.toggle(
        "Otomatik demo alım",
        value=False
    )

    st.caption(
        "Bot yalnızca bu sayfa açıkken ve yenilendiğinde "
        "işlem kontrolü yapar."
    )

refresh = st.button("🔄 Şimdi yenile ve tara", type="primary")

cash = get_cash()
positions = get_positions()

# --------------------------------------------------
# VERİ AL
# --------------------------------------------------

try:
    if refresh or "market_data" not in st.session_state:
        with st.spinner("Binance verileri alınıyor..."):
            st.session_state.market_data = get_market_list()
            st.session_state.price_map = get_price_map()

    market = st.session_state.market_data
    prices = st.session_state.price_map

except Exception as e:
    st.error(f"Binance verisi alınamadı: {e}")
    st.info(
        "Bu hata veri sağlayıcısına erişimle ilgilidir. "
        "Demo hesabındaki sanal bakiye ve kayıtlar korunur."
    )
    st.stop()


# --------------------------------------------------
# AÇIK POZİSYONLARI KONTROL ET
# --------------------------------------------------

for position in get_positions():
    current_price = prices.get(position["symbol"])

    if current_price is None:
        continue

    stop_price = position["entry"] * (1 - STOP_LOSS)

    if current_price <= stop_price:
        close_position(
            position,
            current_price,
            "STOP-LOSS"
        )


# --------------------------------------------------
# COIN TARAMA
# --------------------------------------------------

if refresh or "scan_results" not in st.session_state:
    results = []

    progress = st.progress(0)
    status = st.empty()

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [
            executor.submit(analyze_coin, coin)
            for coin in market
        ]

        total = len(futures)
        completed = 0

        for future in as_completed(futures):
            result = future.result()
            completed += 1

            if result:
                results.append(result)

            progress.progress(completed / total)
            status.text(
                f"Tarama: {completed}/{total} coin"
            )

    progress.empty()
    status.empty()

    st.session_state.scan_results = results

results = st.session_state.scan_results
scan_df = pd.DataFrame(results)

# --------------------------------------------------
# OTOMATİK DEMO ALIM
# --------------------------------------------------

if bot_on and not scan_df.empty:
    open_symbols = {
        p["symbol"] for p in get_positions()
    }

    candidates = scan_df[
        scan_df["Sinyal"] == "ALIM ADAYI"
    ].sort_values(
        by=["1s ADX", "Hacim Oranı"],
        ascending=False
    )

    for _, row in candidates.iterrows():
        current_positions = get_positions()

        if len(current_positions) >= max_positions:
            break

        if row["Coin"] in open_symbols:
            continue

        current_price = prices.get(row["Coin"], row["Fiyat"])

        ok, message = open_position(
            row["Coin"],
            current_price,
            allocation
        )

        if ok:
            open_symbols.add(row["Coin"])


# --------------------------------------------------
# HESAP ÖZETİ
# --------------------------------------------------

cash = get_cash()
positions = get_positions()

total_position_value = 0
unrealized_pnl = 0

position_rows = []

for p in positions:
    current_price = prices.get(p["symbol"], p["entry"])
    market_value = p["qty"] * current_price
    pnl = market_value * (1 - COMMISSION) - p["cost"]

    total_position_value += market_value
    unrealized_pnl += pnl

    position_rows.append({
        "Coin": p["symbol"],
        "Giriş": p["entry"],
        "Güncel": current_price,
        "Stop": p["entry"] * (1 - STOP_LOSS),
        "Miktar": p["qty"],
        "Tahmini K/Z": pnl,
        "Açılış": p["opened"][:19].replace("T", " ")
    })

equity = cash + total_position_value

st.divider()
st.subheader("💰 Demo hesap")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Kullanılabilir nakit", f"{cash:,.2f} USDT")
c2.metric("Açık pozisyon", len(positions))
c3.metric("Açık pozisyon K/Z", f"{unrealized_pnl:+,.2f} USDT")
c4.metric("Toplam hesap değeri", f"{equity:,.2f} USDT")

st.caption(
    f"Başlangıç sanal bakiye: {INITIAL_BALANCE:.2f} USDT | "
    f"Toplam hesap değeri = nakit + açık pozisyonların güncel değeri"
)

# --------------------------------------------------
# AÇIK POZİSYONLAR
# --------------------------------------------------

st.divider()
st.subheader("📌 Açık pozisyonlar")


if position_rows:
    st.dataframe(
        pd.DataFrame(position_rows),
        use_container_width=True,
        hide_index=True
    )

    st.markdown("### Manuel pozisyon kapatma")

    for p in get_positions():
        col1, col2, col3 = st.columns([3, 2, 2])

        with col1:
            st.write(f"**{p['symbol']}**")

        with col2:
            st.write(f"Giriş: {p['entry']:.6f}")

        with col3:
            if st.button(
                f"MANUEL SAT - {p['symbol']}",
                key=f"manual_sell_{p['symbol']}"
            ):
                current_price = prices.get(p["symbol"])

                if current_price is None:
                    st.error("Güncel fiyat alınamadı. Yenilemeyi dene.")
                else:
                    close_position(p, current_price, "MANUEL")
                    st.success(
                        f"{p['symbol']} sanal olarak satıldı."
                    )
                    st.rerun()

    st.caption(
        "Stop seviyesi giriş fiyatının %3 altındadır. "
        "Hızlı fiyat hareketlerinde satış stop fiyatından "
        "daha aşağıda gerçekleşebilir."
    )
else:
    st.info("Şu anda açık demo pozisyon yok.")

if position_rows:
    st.dataframe(
        pd.DataFrame(position_rows),
        use_container_width=True,
        hide_index=True
    )

    st.markdown("### Manuel pozisyon kapatma")

    for p in get_positions():
        col1, col2, col3 = st.columns([3, 2, 2])

        with col1:
            st.write(f"**{p['symbol']}**")

        with col2:
            st.write(f"Giriş: {p['entry']:.6f}")

        with col3:
            if st.button(
                f"MANUEL SAT - {p['symbol']}",
                key=f"manual_sell_{p['symbol']}"
            ):
                current_price = prices.get(p["symbol"])

                if current_price is None:
                    st.error("Güncel fiyat alınamadı. Yenilemeyi dene.")
                else:
                    close_position(p, current_price, "MANUEL")
                    st.success(
                        f"{p['symbol']} sanal olarak satıldı."
                    )
                    st.rerun()

    st.caption(
        "Stop seviyesi giriş fiyatının %3 altındadır. "
        "Hızlı fiyat hareketlerinde satış stop fiyatından "
        "daha aşağıda gerçekleşebilir."
    )
else:
    st.info("Şu anda açık demo pozisyon yok.")

if position_rows:
    st.dataframe(
        pd.DataFrame(position_rows),
        use_container_width=True,
        hide_index=True
    )

    st.markdown("### Manuel pozisyon kapatma")

    for p in get_positions():
        col1, col2, col3 = st.columns([3, 2, 2])

        with col1:
            st.write(f"**{p['symbol']}**")

        with col2:
            st.write(f"Giriş: {p['entry']:.6f}")

        with col3:
            if st.button(
                f"MANUEL SAT - {p['symbol']}",
                key=f"manual_sell_{p['symbol']}"
            ):
                current_price = prices.get(p["symbol"])

                if current_price is None:
                    st.error("Güncel fiyat alınamadı. Yenilemeyi dene.")
                else:
                    close_position(p, current_price, "MANUEL")
                    st.success(
                        f"{p['symbol']} sanal olarak satıldı."
                    )
                    st.rerun()

    st.caption(
        "Stop seviyesi giriş fiyatının %3 altındadır. "
        "Hızlı fiyat hareketlerinde satış stop fiyatından "
        "daha aşağıda gerçekleşebilir."
    )
else:
    st.info("Şu anda açık demo pozisyon yok.")

if position_rows:
    st.dataframe(
        pd.DataFrame(position_rows),
        use_container_width=True,
        hide_index=True
    )

    st.markdown("### Manuel pozisyon kapatma")

    for p in get_positions():
        col1, col2, col3 = st.columns([3, 2, 2])

        with col1:
            st.write(f"**{p['symbol']}**")

        with col2:
            st.write(f"Giriş: {p['entry']:.6f}")

        with col3:
            if st.button(
                f"MANUEL SAT - {p['symbol']}",
                key=f"manual_sell_{p['symbol']}"
            ):
                current_price = prices.get(p["symbol"])

                if current_price is None:
                    st.error("Güncel fiyat alınamadı. Yenilemeyi dene.")
                else:
                    close_position(p, current_price, "MANUEL")
                    st.success(
                        f"{p['symbol']} sanal olarak satıldı."
                    )
                    st.rerun()

    st.caption(
        "Stop seviyesi giriş fiyatının %3 altındadır. "
        "Hızlı fiyat hareketlerinde satış stop fiyatından "
        "daha aşağıda gerçekleşebilir."
    )
else:
    st.info("Şu anda açık demo pozisyon yok.")

else:
    st.info("Şu anda açık demo pozisyon yok.")
Python

if position_rows:
    st.dataframe(
        pd.DataFrame(position_rows),
        use_container_width=True,
        hide_index=True
    )

    st.markdown("### Manuel pozisyon kapatma")

    for p in get_positions():
        col1, col2, col3 = st.columns([3, 2, 2])

        with col1:
            st.write(f"**{p['symbol']}**")

        with col2:
            st.write(f"Giriş: {p['entry']:.6f}")

        with col3:
            if st.button(
                f"MANUEL SAT - {p['symbol']}",
                key=f"manual_sell_{p['symbol']}"
            ):
                current_price = prices.get(p["symbol"])

                if current_price is None:
                    st.error("Güncel fiyat alınamadı. Yenilemeyi dene.")
                else:
                    close_position(p, current_price, "MANUEL")
                    st.success(
                        f"{p['symbol']} sanal olarak satıldı."
                    )
                    st.rerun()

    st.caption(
        "Stop seviyesi giriş fiyatının %3 altındadır. "
        "Hızlı fiyat hareketlerinde satış stop fiyatından "
        "daha aşağıda gerçekleşebilir."
    )
else:
    st.info("Şu anda açık demo pozisyon yok.")


# --------------------------------------------------
# TARAMA SONUÇLARI
# --------------------------------------------------

st.divider()
st.subheader("🔎 İlk 150 coin taraması")

if not scan_df.empty:
    signal_filter = st.selectbox(
        "Sinyal filtresi",
        ["Tümü", "ALIM ADAYI", "TEYİT BEKLE", "BEKLE"]
    )

    shown_df = scan_df.copy()

    if signal_filter != "Tümü":
        shown_df = shown_df[
            shown_df["Sinyal"] == signal_filter
        ]

    st.dataframe(
        shown_df.sort_values(
            by="24s Hacim (USDT)",
            ascending=False
        ),
        use_container_width=True,
        hide_index=True
    )

    csv = scan_df.to_csv(
        index=False
    ).encode("utf-8-sig")

    st.download_button(
        "📥 Tarama sonuçlarını CSV indir",
        data=csv,
        file_name="demo_v2_tarama.csv",
        mime="text/csv"
    )
else:
    st.warning(
        "Tarama sonucu bulunamadı. Yeniden taramayı deneyebilirsin."
    )


# --------------------------------------------------
# İŞLEM GEÇMİŞİ
# --------------------------------------------------

st.divider()
st.subheader("📜 Demo işlem geçmişi")

trades = get_trades()

if trades:
    trade_df = pd.DataFrame(
        trades,
        columns=[
            "Zaman", "Coin", "İşlem",
            "Fiyat", "Miktar", "Komisyon", "Gerçekleşen K/Z"
        ]
    )

    st.dataframe(
        trade_df,
        use_container_width=True,
        hide_index=True
    )
else:
    st.info("Henüz demo işlem yapılmadı.")


st.divider()
st.caption(
    "Demo V2 | Spot işlem | Kaldıraç yok | Short yok | "
    "Martingale yok | Gerçek emir yok"
)
