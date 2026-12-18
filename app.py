from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import pandas as pd
import numpy as np
import streamlit as st
import yfinance as yf

TZ = ZoneInfo("Europe/Istanbul")
BINANCE = "https://data-api.binance.vision"
BIST = ["AEFES","AKBNK","ALARK","ARCLK","ASELS","ASTOR","BIMAS","CCOLA","CIMSA","DOAS","EKGYO","ENKAI","EREGL","FROTO","GARAN","GUBRF","ISCTR","ISMEN","KCHOL","KOZAL","MAVI","MGROS","ODAS","OYAKC","PETKM","PGSUS","SAHOL","SASA","SISE","SOKM","TCELL","THYAO","TKFEN","TOASO","TSKB","TTKOM","TUPRS","TURSG","ULKER","VAKBN","VESTL","YKBNK","ZOREN"]
FALLBACK = ["BTCUSDT","ETHUSDT","BNBUSDT","SOLUSDT","XRPUSDT","DOGEUSDT","ADAUSDT","LINKUSDT","AVAXUSDT","FETUSDT"]

st.set_page_config(page_title="Akıllı Piyasa V3", page_icon="📊", layout="wide")
st.title("◈ AKILLI PİYASA V3")
st.caption("Günlük yön + saatlik fırsat | Türkiye saati | Sadece analiz ve sanal takip")
st.warning("Yatırım tavsiyesi değildir. Otomatik emir göndermez. Sinyal puanı başarı olasılığı değildir.")

with st.sidebar:
    st.header("Tarama ayarları")
    markets = st.multiselect("Piyasalar", ["Kripto", "BIST"], default=["Kripto", "BIST"])
    crypto_count = st.slider("Kripto parite sayısı", 10, 100, 25, step=5)
    st.caption("Yeni tarama için sayfayı yenileyin veya Şimdi tara düğmesine basın.")

now_tr = datetime.now(timezone.utc).astimezone(TZ)
st.caption(f"Türkiye saati: {now_tr:%d.%m.%Y %H:%M:%S} | Günlük yön + kapanmış saatlik mum")
if st.button("Şimdi tara", type="primary"):
    st.cache_data.clear()

@st.cache_data(ttl=3600, show_spinner=False)
def crypto_universe():
    r=requests.get(f"{BINANCE}/api/v3/exchangeInfo",timeout=20); r.raise_for_status()
    t=requests.get(f"{BINANCE}/api/v3/ticker/24hr",timeout=20); t.raise_for_status()
    vols={x['symbol']:float(x.get('quoteVolume') or 0) for x in t.json()}
    stable={"USDC","FDUSD","TUSD","DAI","USDP","PYUSD","USDE","USTC"}
    pairs=[]
    for x in r.json().get('symbols',[]):
        b=x.get('baseAsset',''); s=x.get('symbol','')
        if x.get('status')=='TRADING' and x.get('quoteAsset')=='USDT' and x.get('isSpotTradingAllowed',True) and b not in stable and not b.endswith(('UP','DOWN','BULL','BEAR')) and vols.get(s,0)>0:
            pairs.append((s,vols[s]))
    return [s for s,v in sorted(pairs,key=lambda z:z[1],reverse=True)]

@st.cache_data(ttl=840, show_spinner=False)
def crypto_klines(symbol, interval, limit=260):
    r=requests.get(f"{BINANCE}/api/v3/klines",params={"symbol":symbol,"interval":interval,"limit":limit},timeout=20); r.raise_for_status()
    raw=r.json()
    cols=["open_ms","Open","High","Low","Close","Volume","close_ms","qv","trades","tb","tq","ignore"]
    d=pd.DataFrame(raw,columns=cols)
    for c in ["Open","High","Low","Close","Volume"]: d[c]=pd.to_numeric(d[c],errors="coerce")
    # Binance zaman damgaları UTC'dir. Son mum henüz kapanmadıysa analizden çıkar.
    d["open_time"]=pd.to_datetime(d.open_ms,unit="ms",utc=True)
    d["close_time"]=pd.to_datetime(d.close_ms,unit="ms",utc=True)
    d=d[d.close_time < pd.Timestamp.now(tz="UTC")].copy()
    d=d.set_index("close_time")[["Open","High","Low","Close","Volume"]]
    d.index=d.index.tz_convert(TZ)
    return d.dropna()

@st.cache_data(ttl=840, show_spinner=False)
def bist_frame(symbol, period, interval):
    d=yf.download(symbol+".IS",period=period,interval=interval,auto_adjust=True,progress=False,threads=False)
    if d is None or d.empty: raise ValueError("Yahoo Finance veri döndürmedi")
    if isinstance(d.columns,pd.MultiIndex): d.columns=d.columns.get_level_values(0)
    d=d[["Open","High","Low","Close","Volume"]].dropna()
    idx=pd.to_datetime(d.index)
    if idx.tz is None: idx=idx.tz_localize("Europe/Istanbul")
    else: idx=idx.tz_convert(TZ)
    d.index=idx
    # Son saatlik mum kapanmamışsa çıkar. Günlük veride de kapanış zamanından sonrası yoktur.
    if interval=="1h": d=d[d.index + pd.Timedelta(hours=1) <= pd.Timestamp.now(tz=TZ)]
    return d

def indicators(d):
    x=d.copy(); c=x.Close
    x['EMA20']=c.ewm(span=20,adjust=False).mean(); x['EMA50']=c.ewm(span=50,adjust=False).mean(); x['EMA200']=c.ewm(span=200,adjust=False).mean()
    delta=c.diff(); gain=delta.clip(lower=0).ewm(alpha=1/14,adjust=False).mean(); loss=(-delta.clip(upper=0)).ewm(alpha=1/14,adjust=False).mean()
    x['RSI']=100-100/(1+gain/loss.replace(0,np.nan))
    up=x.High.diff(); down=-x.Low.diff()
    plus=pd.Series(np.where((up>down)&(up>0),up,0),index=x.index).ewm(alpha=1/14,adjust=False).mean()
    minus=pd.Series(np.where((down>up)&(down>0),down,0),index=x.index).ewm(alpha=1/14,adjust=False).mean()
    tr=pd.concat([x.High-x.Low,(x.High-c.shift()).abs(),(x.Low-c.shift()).abs()],axis=1).max(axis=1)
    atr=tr.ewm(alpha=1/14,adjust=False).mean()
    pdi=100*plus/atr.replace(0,np.nan); mdi=100*minus/atr.replace(0,np.nan)
    dx=100*(pdi-mdi).abs()/(pdi+mdi).replace(0,np.nan)
    x['ADX']=dx.ewm(alpha=1/14,adjust=False).mean(); x['+DI']=pdi; x['-DI']=mdi
    x['VOLx']=x.Volume/x.Volume.rolling(20).mean()
    return x.dropna()

def analyze(market,symbol):
    if market=="Kripto":
        daily=crypto_klines(symbol,"1d",260); hourly=crypto_klines(symbol,"1h",260)
    else:
        daily=bist_frame(symbol,"2y","1d"); hourly=bist_frame(symbol,"730d","1h")
    d=indicators(daily); h=indicators(hourly)
    if len(d)<200 or len(h)<60: raise ValueError("Yeterli kapanmış mum yok")
    a=d.iloc[-1]; b=h.iloc[-1]; price=float(b.Close)
    direction="YUKARI" if a.Close>a.EMA200 and a.EMA20>a.EMA50 else ("AŞAĞI" if a.Close<a.EMA200 and a.EMA20<a.EMA50 else "YATAY / KARARSIZ")
    entry="ALIM ADAYI" if direction=="YUKARI" and b.Close>b.EMA200 and b.EMA20>b.EMA50 and 45<=b.RSI<=70 and b['+DI']>b['-DI'] else ("UZAK DUR" if direction=="AŞAĞI" else "BEKLE / TEYİT")
    score=0
    score+=25 if direction=="YUKARI" else 0
    score+=20 if b.Close>b.EMA200 else 0
    score+=15 if b.EMA20>b.EMA50 else 0
    score+=15 if b['+DI']>b['-DI'] and b.ADX>=20 else 0
    score+=10 if 45<=b.RSI<=70 else 0
    score+=10 if b.VOLx>=1.2 else 0
    support=float(hourly.Low.tail(20).min()); resistance=float(hourly.High.tail(20).max())
    return {"Piyasa":market,"Kod":symbol,"Günlük yön":direction,"Saatlik durum":entry,"Puan":score,"Fiyat":price,"RSI (1s)":round(float(b.RSI),1),"ADX (1s)":round(float(b.ADX),1),"Hacim x":round(float(b.VOLx),2),"Destek":support,"Direnç":resistance,"Günlük mum":d.index[-1].strftime("%d.%m %H:%M"),"Saatlik mum":h.index[-1].strftime("%d.%m %H:%M")}

symbols=[]
if "Kripto" in markets:
    try: symbols += [("Kripto",s) for s in crypto_universe()[:crypto_count]]
    except Exception as e: st.warning(f"Binance parite listesi alınamadı: {e}"); symbols += [("Kripto",s) for s in FALLBACK[:crypto_count]]
if "BIST" in markets: symbols += [("BIST",s) for s in BIST]

if not symbols:
    st.info("Sol menüden en az bir piyasa seçin.")
else:
    results=[]; errors=[]
    bar=st.progress(0); status=st.empty()
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs={pool.submit(analyze,m,s):(m,s) for m,s in symbols}
        for i,f in enumerate(as_completed(jobs),1):
            m,s=jobs[f]
            try: results.append(f.result())
            except Exception as e: errors.append(f"{s}: {str(e)[:110]}")
            bar.progress(i/len(symbols)); status.write(f"Taranıyor: {i}/{len(symbols)}")
    status.empty(); bar.empty()
    if results:
        out=pd.DataFrame(results).sort_values(["Puan","Hacim x"],ascending=False)
        c1,c2,c3=st.columns(3)
        c1.metric("Başarılı tarama",len(out)); c2.metric("Alım adayı",int((out["Saatlik durum"]=="ALIM ADAYI").sum())); c3.metric("Uzak dur",int((out["Saatlik durum"]=="UZAK DUR").sum()))
        st.subheader("Tarama sonuçları")
        st.dataframe(out,use_container_width=True,hide_index=True)
        st.download_button("CSV indir",out.to_csv(index=False).encode("utf-8-sig"),"akilli_piyasa_v3.csv","text/csv")
    else: st.error("Bu taramada veri alınamadı. Kaynakları veya internet bağlantısını kontrol edin.")
    if errors:
        with st.expander(f"Veri alınamayan semboller ({len(errors)})"):
            st.write("\n".join(errors))

st.divider()
st.markdown("""**Sistem mantığı**\n- Günlük grafik yalnızca ana yön filtresidir.\n- Saatlik grafik giriş koşullarını değerlendirir.\n- Son kapanmamış mum sinyal hesabına alınmaz.\n- Binance zamanları UTC'den `Europe/Istanbul` saatine çevrilir; fiyat verisinin kendisi kaydırılmaz.\n- BIST ücretsiz Yahoo Finance verisi gecikmeli veya eksik olabilir.\n- Ekran yenilemesi için sayfayı yenileyin; otomatik yenileme eklentisi kullanılmadığından paket kaynaklı NameError oluşmaz.\n- Bu uygulama emir göndermez ve yalnızca araştırma/sanal takip içindir.""")
