import time
from streamlit_autorefresh import st_autorefresh
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests
import streamlit as st
import plotly.graph_objects as go
import yfinance as yf
from streamlit_autorefresh import st_autorefresh

# Akilli Piyasa V3 - karar destek / paper trading. Emir gondermez.
st.set_page_config(page_title="Akıllı Piyasa V3", page_icon="◈", layout="wide", initial_sidebar_state="collapsed")

st.markdown("""
<style>
:root { color-scheme: dark; }
.stApp { background: radial-gradient(ellipse at top left, #14243b 0%, #080e18 48%, #070b12 100%); color:#e7eef8; }
.block-container { max-width: 1500px; padding-top: 1.1rem; padding-bottom: 2rem; }
[data-testid="stMetric"] { background:linear-gradient(145deg,#14243a,#0d1726); border:1px solid #243a54; padding:15px 17px; border-radius:15px; }
[data-testid="stMetricLabel"] { color:#8fa8c3; }
[data-testid="stMetricValue"] { color:#f2f7ff; }
div[data-testid="stTabs"] button { color:#a9bdd3; }
div[data-testid="stTabs"] button[aria-selected="true"] { color:#56d6a0; border-bottom-color:#56d6a0; }
.ap-card { background:linear-gradient(145deg,rgba(20,36,58,.96),rgba(11,20,33,.96)); border:1px solid #263e59; border-radius:16px; padding:16px 18px; margin-bottom:10px; }
.ap-muted { color:#91a7bf; font-size:.86rem; }
.ap-green { color:#56d6a0; font-weight:700; }
.ap-red { color:#ff6b78; font-weight:700; }
.ap-yellow { color:#f5c76b; font-weight:700; }
</style>
""", unsafe_allow_html=True)

BINANCE = "https://data-api.binance.vision"
BIST50 = ["AEFES","AGHOL","AKBNK","AKSA","AKSEN","ALARK","ARCLK","ASELS","ASTOR","BIMAS","BRSAN","CCOLA","CIMSA","DOAS","DOHOL","ECILC","EKGYO","ENJSA","ENKAI","EREGL","FROTO","GARAN","GUBRF","ISCTR","ISMEN","KCHOL","KONTR","KOZAL","KOZAA","MAVI","MGROS","MIATK","ODAS","OTKAR","OYAKC","PGSUS","PETKM","SAHOL","SASA","SISE","SKBNK","SOKM","TAVHL","TCELL","THYAO","TKFEN","TOASO","TSKB","TUPRS","YKBNK"]
STABLES = {"USDC","FDUSD","TUSD","DAI","USDP","PYUSD","USDE","USTC","EUR","AEUR","EURI","BUSD"}

st.markdown("<div class='ap-muted'>MARKET INTELLIGENCE TERMINAL · V3 · SADECE ANALİZ / SANAL TAKİP</div>", unsafe_allow_html=True)
st.title("◈ AKILLI PİYASA")
st.caption("Günlük yön + saatlik fırsat | 15 dakikada bir kontrol | Gerçek emir göndermez")
st.warning("Bu sistem yatırım tavsiyesi veya otomatik al-sat robotu değildir. İlk aşamada yalnızca sanal takip yapın. Sinyal puanı başarı olasılığı değildir.")

with st.sidebar:
    st.header("Tarama ayarları")
    market_choice = st.multiselect("Piyasalar", ["Kripto", "BIST"], default=["Kripto", "BIST"])
    crypto_n = st.select_slider("Kripto parite sayısı", options=[25,50,75,100], value=100)
    refresh_min = st.selectbox("Yenileme", [15,30,60], index=0, format_func=lambda x:f"{x} dakikada bir")
    st.caption("Kripto: Binance Spot USDT hacim sıralaması. BIST: izleme amaçlı BIST 50 sembol listesi; üyelik zamanla değişebilir.")
    st.divider()
    st.caption("Açık saatlik mumlar sinyal üretiminde kullanılmaz.")

auto_tick = st_autorefresh(interval=refresh_min * 60 * 1000, key="akilli_piyasa_refresh") if auto else 0

# ---------- indicators ----------
def ema(s, n): return s.ewm(span=n, adjust=False).mean()
def rsi(s, n=14):
    d=s.diff(); gain=d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean(); loss=(-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    rs=gain/loss.replace(0,np.nan); return 100-(100/(1+rs))
def adx_di(df, n=14):
    h,l,c=df.High,df.Low,df.Close; up=h.diff(); down=-l.diff()
    pdm=pd.Series(np.where((up>down)&(up>0),up,0),index=df.index); mdm=pd.Series(np.where((down>up)&(down>0),down,0),index=df.index)
    tr=pd.concat([(h-l),(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1)
    atr=tr.ewm(alpha=1/n,adjust=False).mean()
    pdi=100*pdm.ewm(alpha=1/n,adjust=False).mean()/atr.replace(0,np.nan); mdi=100*mdm.ewm(alpha=1/n,adjust=False).mean()/atr.replace(0,np.nan)
    dx=100*(pdi-mdi).abs()/(pdi+mdi).replace(0,np.nan)
    return dx.ewm(alpha=1/n,adjust=False).mean(),pdi,mdi,atr

def enrich(df):
    x=df.copy().dropna()
    x["EMA20"]=ema(x.Close,20); x["EMA50"]=ema(x.Close,50); x["EMA200"]=ema(x.Close,200); x["RSI"]=rsi(x.Close)
    x["ADX"],x["+DI"],x["-DI"],x["ATR"]=adx_di(x)
    x["VOL20"]=x.Volume.rolling(20).mean(); x["VOL_X"]=x.Volume/x.VOL20.replace(0,np.nan)
    return x.dropna()

def classify(daily, hourly):
    d=daily.iloc[-1]; h=hourly.iloc[-1]; hp=hourly.iloc[-2]
    # Günlük yön etiketi
    if d.Close>d.EMA200 and d.EMA20>d.EMA50: trend="YÜKSELİŞ"
    elif d.EMA20>d.EMA50 and d.RSI>45: trend="ERKEN DÖNÜŞ İZLE"
    elif d.Close<d.EMA200 and d.EMA20<d.EMA50: trend="DÜŞÜŞ"
    else: trend="YATAY / TEYİT"
    # Saatlikte üç ayrı AL senaryosu
    rsi_recover=(h.RSI>=48 and h.RSI>hp.RSI)
    di_bull=h["+DI"]>h["-DI"]
    adx_ok=h.ADX>=16 and h.ADX>=hp.ADX
    volume_ok=(pd.notna(h.VOL_X) and h.VOL_X>=1.10)
    momentum=(h.EMA20>h.EMA50 and h.Close>h.EMA20)
    early=(h.Close<h.EMA200 and h.EMA20>hp.EMA20 and h.EMA20>h.EMA50 and rsi_recover and di_bull and adx_ok)
    breakout=(h.Close>h.EMA200 and hp.Close<=hp.EMA200 and momentum and rsi_recover and di_bull and volume_ok)
    retest=(h.Close>h.EMA200 and abs(h.Low-h.EMA200)<=max(h.ATR*0.55,h.Close*0.002) and h.Close>h.EMA20 and rsi_recover and di_bull)
    # Aşırı kovalamayı engelle: EMA200'den ATR bazlı uzaklık + RSI
    overextended=(h.RSI>=76 or (h.Close>h.EMA200 and (h.Close-h.EMA200)>2.5*h.ATR))
    if overextended: signal="UZAK DUR"; reason="Aşırı yükseliş / fiyat uzamış"
    elif breakout and trend!="DÜŞÜŞ": signal="AL · EMA200 KIRILIMI"; reason="Saatlik kapanış + hacim teyidi"
    elif retest and trend!="DÜŞÜŞ": signal="AL · GERİ ÇEKİLME"; reason="EMA200 bölgesinden tutunma"
    elif early: signal="ERKEN DÖNÜŞ ADAYI"; reason="EMA200 altında dönüş işaretleri; yüksek risk"
    elif h.Close<h.EMA20 and h.RSI<45: signal="SAT / ZAYIFLAMA"; reason="Saatlik momentum ve EMA20 zayıfladı"
    else: signal="BEKLE"; reason="Net ve teyitli kurulum yok"
    support=float(hourly.Low.tail(20).min()); resistance=float(hourly.High.tail(20).max())
    stop=float(h.Close-1.5*h.ATR); target=float(h.Close+2*h.ATR)
    score=0
    score += 20 if momentum else 0; score += 15 if di_bull else 0; score += 15 if adx_ok else 0
    score += 15 if rsi_recover else 0; score += 15 if volume_ok else 0; score += 20 if h.Close>h.EMA200 else (8 if early else 0)
    return {"Günlük yön":trend,"Sinyal":signal,"Açıklama":reason,"Puan":int(score),"Fiyat":float(h.Close),"RSI":float(h.RSI),"ADX":float(h.ADX),"Hacim x":float(h.VOL_X) if pd.notna(h.VOL_X) else np.nan,"EMA200":float(h.EMA200),"Destek":support,"Direnç":resistance,"Referans stop":stop,"Referans hedef":target,"ATR":float(h.ATR)}

# ---------- data ----------
@st.cache_data(ttl=840, show_spinner=False)
def crypto_universe(limit):
    ex=requests.get(f"{BINANCE}/api/v3/exchangeInfo",timeout=15); ex.raise_for_status()
    tk=requests.get(f"{BINANCE}/api/v3/ticker/24hr",timeout=15); tk.raise_for_status()
    vols={z["symbol"]:float(z.get("quoteVolume",0) or 0) for z in tk.json()}
    pairs=[]
    for s in ex.json().get("symbols",[]):
        base=s.get("baseAsset",""); sym=s.get("symbol","")
        if s.get("status")=="TRADING" and s.get("quoteAsset")=="USDT" and s.get("isSpotTradingAllowed",True) and base not in STABLES and not base.endswith(("UP","DOWN","BULL","BEAR")) and vols.get(sym,0)>0:
            pairs.append((sym,vols[sym]))
    return [p[0] for p in sorted(pairs,key=lambda z:z[1],reverse=True)[:limit]]

@st.cache_data(ttl=840, show_spinner=False)
def get_crypto(symbol, interval, limit=260):
    r=requests.get(f"{BINANCE}/api/v3/klines",params={"symbol":symbol,"interval":interval,"limit":limit},timeout=15); r.raise_for_status()
    rows=r.json(); cols=["OpenTime","Open","High","Low","Close","Volume","CloseTime","QuoteVolume","Trades","TakerBuyBase","TakerBuyQuote","Ignore"]
    z=pd.DataFrame(rows,columns=cols)
    for c in ["Open","High","Low","Close","Volume"]: z[c]=pd.to_numeric(z[c],errors="coerce")
    # Binance closeTime ms; keep only fully closed candles
    now=int(time.time()*1000); z=z[z.CloseTime.astype("int64")<now]
    z.index=pd.to_datetime(z.OpenTime.astype("int64"),unit="ms",utc=True)
    return z[["Open","High","Low","Close","Volume"]].dropna()

@st.cache_data(ttl=840, show_spinner=False)
def get_bist(symbol, interval):
    period="2y" if interval=="1d" else "730d"
    z=yf.download(symbol+".IS",period=period,interval=interval,auto_adjust=True,progress=False,threads=False)
    if z is None or z.empty: raise ValueError("Yahoo Finance verisi yok")
    if isinstance(z.columns,pd.MultiIndex): z.columns=z.columns.get_level_values(0)
    z=z[["Open","High","Low","Close","Volume"]].dropna()
    # Yahoo son barı açık olabilir; son satırı temkinli şekilde dışarıda bırak.
    if len(z)>1: z=z.iloc[:-1]
    return z

def analyze(market,symbol):
    if market=="Kripto":
        d=get_crypto(symbol,"1d",260); h=get_crypto(symbol,"1h",260)
    else:
        d=get_bist(symbol,"1d"); h=get_bist(symbol,"1h")
    d=enrich(d); h=enrich(h)
    if len(d)<205 or len(h)<205: raise ValueError("EMA200 için yeterli geçmiş veri yok")
    result=classify(d,h); result.update({"Piyasa":market,"Kod":symbol,"Zaman":str(h.index[-1])})
    return result,d,h

# ---------- dashboard ----------
if "scan_results" not in st.session_state: st.session_state.scan_results=pd.DataFrame()
if "paper" not in st.session_state: st.session_state.paper=[]
if "last_scan" not in st.session_state: st.session_state.last_scan=None

col1,col2,col3=st.columns([1,1,2])
with col1: run_scan=st.button("⟳ TARAMAYI BAŞLAT",use_container_width=True,type="primary")
with col2: auto=st.toggle("Otomatik yenileme",value=False)
with col3: st.markdown(f"<div class='ap-muted' style='text-align:right;padding-top:10px'>Son tarama: {st.session_state.last_scan or 'Henüz yapılmadı'} · Tarama periyodu: {refresh_min} dk</div>",unsafe_allow_html=True)
if auto:
    st.markdown(f"<meta http-equiv='refresh' content='{refresh_min*60}'>",unsafe_allow_html=True)

if run_scan or st.session_state.scan_results.empty or (auto and auto_tick > 0):
    symbols=[]; errors=[]
    if "Kripto" in market_choice:
        try: symbols += [("Kripto",s) for s in crypto_universe(crypto_n)]
        except Exception as e: errors.append("Kripto evreni: "+str(e)[:120])
    if "BIST" in market_choice: symbols += [("BIST",s) for s in BIST50]
    results=[]; chart_cache={}
    bar=st.progress(0); status=st.empty()
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures={pool.submit(analyze,m,s):(m,s) for m,s in symbols}
        for i,f in enumerate(as_completed(futures),1):
            m,s=futures[f]
            try:
                result,d,h=f.result(); results.append(result)
                if len(chart_cache)<30: chart_cache[m+":"+s]=(d,h)
            except Exception as e: errors.append(f"{m} {s}: {str(e)[:100]}")
            bar.progress(i/max(len(symbols),1)); status.write(f"Taranıyor {i}/{len(symbols)} · {m} {s}")
    status.empty(); st.session_state.scan_results=pd.DataFrame(results); st.session_state.chart_cache=chart_cache
    st.session_state.errors=errors; st.session_state.last_scan=datetime.now().strftime("%d.%m.%Y %H:%M:%S")

out=st.session_state.scan_results.copy()
tabs=st.tabs(["GENEL BAKIŞ","KRİPTO RADARI","BIST RADARI","GRAFİK ANALİZ","SANAL PORTFÖY","SİNYAL GEÇMİŞİ"])
if not out.empty:
    buys=out["Sinyal"].astype(str).str.startswith("AL") | (out["Sinyal"]=="ERKEN DÖNÜŞ ADAYI")
    sells=out["Sinyal"].astype(str).str.startswith("SAT")
    with tabs[0]:
        m1,m2,m3,m4=st.columns(4); m1.metric("Taranan varlık",len(out)); m2.metric("Alım senaryosu",int(buys.sum())); m3.metric("Satış / zayıflama",int(sells.sum())); m4.metric("Bekle / uzak dur",int((~buys & ~sells).sum()))
        st.subheader("Öne çıkan sinyaller")
        priority=out[out["Sinyal"].astype(str).str.contains("AL|DÖNÜŞ|SAT",regex=True)].sort_values("Puan",ascending=False)
        if priority.empty: st.info("Şu an teyitli bir fırsat yok. Sistem BEKLE diyor; boşluğu sinyalle doldurmuyoruz.")
        else: st.dataframe(priority[["Piyasa","Kod","Günlük yön","Sinyal","Puan","Fiyat","RSI","ADX","Hacim x"]],use_container_width=True,hide_index=True)
        st.caption("Puan, kurulum koşullarının sayısal özeti; geçmişte test edilmeden başarı oranı olarak yorumlanamaz.")
    with tabs[1]:
        c=out[out.Piyasa=="Kripto"].sort_values("Puan",ascending=False)
        st.dataframe(c[["Kod","Günlük yön","Sinyal","Puan","Fiyat","RSI","ADX","Hacim x","Destek","Direnç"]],use_container_width=True,hide_index=True)
    with tabs[2]:
        c=out[out.Piyasa=="BIST"].sort_values("Puan",ascending=False)
        st.dataframe(c[["Kod","Günlük yön","Sinyal","Puan","Fiyat","RSI","ADX","Hacim x","Destek","Direnç"]],use_container_width=True,hide_index=True)
    with tabs[3]:
        choices=sorted(out.Piyasa+":"+out.Kod)
        selected=st.selectbox("Grafiğini incele",choices)
        cached=getattr(st.session_state,"chart_cache",{}).get(selected)
        if cached:
            d,h=cached; g=go.Figure()
            g.add_trace(go.Candlestick(x=h.index,open=h.Open,high=h.High,low=h.Low,close=h.Close,name="Saatlik"))
            for key,color in [("EMA20","#4bd6a4"),("EMA50","#f4c76b"),("EMA200","#70a7ff")]: g.add_trace(go.Scatter(x=h.index,y=ema(h.Close,int(key[3:])),name=key,line=dict(width=1.4)))
            g.update_layout(template="plotly_dark",height=520,xaxis_rangeslider_visible=False,margin=dict(l=10,r=10,t=25,b=10),paper_bgcolor="rgba(0,0,0,0)",plot_bgcolor="rgba(5,12,22,.8)")
            st.plotly_chart(g,use_container_width=True)
            st.caption("Grafik göstergeleri kapanmış saatlik mumlar üzerinden gösterilir. Destek/direnç seviyeleri tarama tablosundadır.")
        else: st.info("Grafik önbelleği bu taramada oluşmadı. Yeniden taratıp deneyin.")
    with tabs[4]:
        st.subheader("Sanal işlem kaydı")
        st.caption("Bu bölüm gerçek emir göndermez. İlk sürümde kayıtlar oturum boyunca tutulur; kalıcı kayıt sonraki geliştirme adımıdır.")
        candidates=out[out["Sinyal"].astype(str).str.contains("AL|DÖNÜŞ",regex=True)]
        if not candidates.empty:
            chosen=st.selectbox("Sanal takip edilecek varlık",candidates.Piyasa+":"+candidates.Kod)
            row=candidates[(candidates.Piyasa+":"+candidates.Kod)==chosen].iloc[0]
            qty=st.number_input("Sanal miktar",min_value=0.000001,value=1.0,step=1.0,format="%.6f")
            if st.button("Sanal pozisyon aç"):
                st.session_state.paper.append({"Varlık":chosen,"Giriş":float(row.Fiyat),"Miktar":float(qty),"Sinyal":row.Sinyal,"Zaman":datetime.now().strftime("%d.%m %H:%M")})
                st.success("Sanal kayıt eklendi.")
        if st.session_state.paper:
            p=pd.DataFrame(st.session_state.paper); st.dataframe(p,use_container_width=True,hide_index=True)
            if st.button("Sanal kayıtları temizle"): st.session_state.paper=[]; st.rerun()
        else: st.info("Henüz sanal pozisyon yok.")
    with tabs[5]:
        st.subheader("Son tarama kayıtları")
        st.dataframe(out[["Zaman","Piyasa","Kod","Günlük yön","Sinyal","Puan"]],use_container_width=True,hide_index=True)
    st.download_button("Tarama sonuçlarını CSV indir",out.to_csv(index=False).encode("utf-8-sig"),"akilli_piyasa_v3.csv","text/csv")
else:
    for t in tabs: pass
    st.error("Veri alınamadı veya yeterli geçmiş bulunamadı. Bağlantıyı ve veri sağlayıcılarını kontrol edin.")

errs=getattr(st.session_state,"errors",[])
if errs:
    with st.expander(f"Veri alınamayan semboller ({len(errs)})"):
        for e in errs: st.write("• "+e)

st.divider()
st.markdown("<div class='ap-muted'>V3 geliştirme sürümü · Emir göndermez · Binance Spot herkese açık veri ve Yahoo Finance kullanır. BIST saatlik veri kapsamı sağlayıcıya göre sınırlı olabilir. Önce geçmiş test ve sanal takip yapılmalıdır.</div>",unsafe_allow_html=True)
