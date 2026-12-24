import sqlite3
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

from forecast import CAPACITY, run_forecast

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "sim.db"

# Veri kaynağı ayarları
# DB_PATH: canlı kısım (anlık doluluk, son olaylar, çıkış butonu) bu dosyadan okunur.
#   Sunucu olmadan denemek için sim.db dosyasına yönlendirilebilir.
# FORECAST_DB_PATH: Prophet tahmini her zaman 30 günlük sentetik veriyle (sim.db) eğitilir.
#   Canlı parking.db anlamlı bir tahmin için yeterli geçmiş veri içermez.
DB_PATH = Path(__file__).resolve().parent.parent / "server" / "parking.db"
FORECAST_DB_PATH = Path(__file__).resolve().parent / "sim.db"
API_URL = "http://localhost:8000"
REFRESH_SECONDS = 3

st.set_page_config(
    page_title="Akıllı Otopark — Doluluk ve Tahmin Paneli",
    page_icon="🅿️",
    layout="wide",
)

st.markdown(
    """
    <style>
    /* Yenileme sirasindaki fade-in / fade-out (soluklasma) efektini kapatir */
    [data-stale="true"],
    [data-stale="true"] * {
        opacity: 1 !important;
        transition: none !important;
        animation: none !important;
    }

    /* Eleman kapsayicisindaki gecis animasyonunu kapatir */
    [data-testid="stElementContainer"],
    .element-container {
        transition: none !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def get_ro_connection(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def fetch_status_from_db(db_path: Path, capacity: int = CAPACITY) -> dict:
    """Sunucu kapalıysa veya erişilemiyorsa SQLite (read-only) üzerinden durum üretir."""
    if not db_path.exists():
        return {"occupancy": 0, "capacity": capacity, "free": capacity, "inside": [], "source": "db-missing"}

    conn = get_ro_connection(db_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT occupancy FROM entry_log ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
        occupancy = int(row[0]) if row is not None else 0
        occupancy = max(0, min(capacity, occupancy))

        # içerideki plakaları belirle (girişi olup sonrasında çıkışı olmayanlar)
        cur.execute("""
            SELECT plate, event, id FROM entry_log
            WHERE plate IS NOT NULL AND plate != '' AND event IN ('entry', 'exit')
            ORDER BY id ASC
        """)
        inside_set = []
        for plate, ev, _ in cur.fetchall():
            if ev == "entry":
                if plate not in inside_set:
                    inside_set.append(plate)
            elif ev == "exit":
                if plate in inside_set:
                    inside_set.remove(plate)

        return {
            "occupancy": occupancy,
            "capacity": capacity,
            "free": max(0, capacity - occupancy),
            "inside": inside_set[:occupancy],
            "source": f"sqlite ({db_path.name})",
        }
    finally:
        conn.close()


def get_live_status() -> dict:
    """Önce FastAPI /status dener, yanıt alamazsa SQLite'a düşer."""
    try:
        resp = requests.get(f"{API_URL}/status", timeout=0.8)
        if resp.status_code == 200:
            data = resp.json()
            cap = int(data.get("capacity", CAPACITY))
            occ = int(data.get("occupancy", 0))
            return {
                "occupancy": occ,
                "capacity": cap,
                "free": int(data.get("free", max(0, cap - occ))),
                "inside": list(data.get("inside", [])),
                "source": "FastAPI (/status)",
            }
    except requests.RequestException:
        pass
    return fetch_status_from_db(DB_PATH, CAPACITY)


def get_recent_logs(limit: int = 20) -> tuple[pd.DataFrame, str]:
    """Önce FastAPI /logs?limit=20 dener, ulaşamazsa SQLite entry_log okur."""
    try:
        resp = requests.get(f"{API_URL}/logs", params={"limit": limit}, timeout=0.8)
        if resp.status_code == 200:
            payload = resp.json()
            rows = payload.get("logs", payload) if isinstance(payload, dict) else payload
            if isinstance(rows, list):
                return pd.DataFrame(rows), "FastAPI (/logs)"
    except requests.RequestException:
        pass

    if not DB_PATH.exists():
        return pd.DataFrame(), "db-missing"

    conn = get_ro_connection(DB_PATH)
    try:
        df = pd.read_sql_query(
            f"SELECT id, ts, plate, matched, event, confidence, occupancy FROM entry_log ORDER BY id DESC LIMIT {int(limit)}",
            conn,
        )
        return df, f"sqlite ({DB_PATH.name})"
    finally:
        conn.close()


@st.cache_data(ttl=300, show_spinner="Prophet doluluk tahmini hesaplanıyor...")
def cached_forecast(db_path_str: str, db_mtime: float, capacity: int) -> dict:
    """Veritabanı değişmedikçe veya 5 dakika dolmadıkça tahmini önbellekten sunar."""
    return run_forecast(db_path=Path(db_path_str), periods=168, capacity=capacity)


def build_forecast_chart(forecast_df: pd.DataFrame, history_df: pd.DataFrame, horizon_hours: int, capacity: int) -> go.Figure:
    last_hist_ts = history_df["ds"].max()
    start_window = last_hist_ts - pd.Timedelta(hours=24)
    end_window = last_hist_ts + pd.Timedelta(hours=horizon_hours)

    hist_win = history_df[(history_df["ds"] >= start_window) & (history_df["ds"] <= last_hist_ts)]
    fut_win = forecast_df[(forecast_df["ds"] >= last_hist_ts) & (forecast_df["ds"] <= end_window)]

    fig = go.Figure()

    # güven aralığı (yhat_upper - yhat_lower)
    if not fut_win.empty and {"yhat_upper", "yhat_lower"}.issubset(fut_win.columns):
        fig.add_trace(
            go.Scatter(
                x=list(fut_win["ds"]) + list(fut_win["ds"])[::-1],
                y=list(fut_win["yhat_upper"]) + list(fut_win["yhat_lower"])[::-1],
                fill="toself",
                fillcolor="rgba(31, 119, 180, 0.15)",
                line=dict(color="rgba(255,255,255,0)"),
                hoverinfo="skip",
                name="Güven Aralığı",
            )
        )

    # gerçekleşen / son saatlik doluluk
    if not hist_win.empty:
        fig.add_trace(
            go.Scatter(
                x=hist_win["ds"],
                y=hist_win["y"],
                mode="lines+markers",
                name="Son Doluluk",
                line=dict(color="#1f77b4", width=2.5),
            )
        )

    # Prophet tahmin eğrisi
    if not fut_win.empty:
        fig.add_trace(
            go.Scatter(
                x=fut_win["ds"],
                y=fut_win["yhat"],
                mode="lines",
                name=f"Tahmin ({horizon_hours}s)",
                line=dict(color="#ff7f0e", width=2.5, dash="solid"),
            )
        )

    # maksimum kapasite çizgisi
    fig.add_hline(
        y=capacity,
        line_dash="dash",
        line_color="red",
        annotation_text=f"Kapasite ({capacity})",
        annotation_position="top left",
    )

    fig.update_layout(
        xaxis_title="Tarih / Saat",
        yaxis_title="Araç Sayısı",
        yaxis=dict(range=[0, capacity + 1.5]),
        hovermode="x unified",
        height=380,
        margin=dict(l=20, r=20, t=30, b=20),
    )
    return fig


st.title("Edge-AI Destekli Akıllı Otopark — Doluluk ve Tahmin Paneli")
st.caption(f"Aktif veri kaynağı: `{DB_PATH.name}` | Otomatik yenileme: her {REFRESH_SECONDS} saniyede bir")


@st.fragment(run_every=REFRESH_SECONDS)
def live_section():
    status = get_live_status()
    logs_df, logs_src = get_recent_logs(limit=20)

    occ = status["occupancy"]
    cap = status["capacity"]
    free = status["free"]
    ratio = min(1.0, max(0.0, occ / cap if cap else 0.0))

    # anlık doluluk + çubuk + çıkış simülasyonu
    col_left, col_right = st.columns([2, 1])

    with col_left:
        st.subheader("Anlık Otopark Doluluğu")
        m1, m2, m3 = st.columns(3)
        m1.metric("Anlık Doluluk", f"{occ} / {cap}", f"%{int(round(ratio * 100))}")
        m2.metric("Boş Yer", f"{free}")
        m3.metric("Veri Kaynağı", status["source"])
        st.progress(ratio, text=f"Doluluk Oranı: %{int(round(ratio * 100))} ({occ}/{cap} araç)")

    with col_right:
        st.subheader("Çıkış Simülasyonu")
        inside_list = status.get("inside", [])
        if inside_list:
            selected_plate = st.selectbox("İçerideki Araçlar", options=inside_list, key="exit_plate_select")
            if st.button("Seçili Aracı Çıkar (POST /exit)", type="primary", width="stretch"):
                try:
                    r = requests.post(f"{API_URL}/exit", params={"plate": selected_plate}, timeout=2.0)
                    if r.status_code in (200, 201):
                        st.success(f"{selected_plate} çıkışı tetiklendi.")
                    else:
                        st.warning(f"Sunucu yanıtı ({r.status_code}): {r.text}")
                except requests.RequestException:
                    st.error("FastAPI sunucusuna (localhost:8000) ulaşılamadı. Sunucu çalışınca bu buton çıkışı işleyecek.")
        else:
            st.info("Şu an içeride kayıtlı araç görünmüyor.")

    st.divider()

    # son girişler / olaylar tablosu
    st.subheader(f"Son Olaylar (Kaynak: {logs_src})")
    if logs_df.empty:
        st.info("Henüz log kaydı bulunmuyor.")
    else:
        st.dataframe(logs_df, width="stretch", hide_index=True)


live_section()

st.divider()

# Prophet tahmin grafiği ve örnek tahmin
st.subheader("Zaman Serisi Doluluk Tahmini (Prophet)")

if FORECAST_DB_PATH.exists():
    db_mtime = FORECAST_DB_PATH.stat().st_mtime
    fc_out = cached_forecast(str(FORECAST_DB_PATH), db_mtime, CAPACITY)
    st.caption(f"Tahmin verisi: `{FORECAST_DB_PATH.name}` (sentetik, 30 gün)")

    c_info1, c_info2 = st.columns([1, 2])
    mae_val = fc_out.get("mae")
    c_info1.metric("Model Doğruluğu (MAE)", f"{mae_val} araç" if mae_val is not None else "Yetersiz veri")

    fri_info = fc_out.get("friday_14")
    if fri_info:
        c_info2.success(f"**Demo Tahmin Senaryosu:** {fri_info['sentence']} ({fri_info['ds']})")

    if fc_out.get("forecast") is None:
        st.info("Tahmin için yeterli geçmiş veri yok (en az 48 saatlik kayıt gerekir).")
        st.stop()

    horizon = st.radio("Tahmin Penceresi", options=[24, 48], index=1, horizontal=True, format_func=lambda h: f"Gelecek {h} Saat")
    fig = build_forecast_chart(fc_out["forecast"], fc_out["history"], horizon_hours=horizon, capacity=CAPACITY)
    st.plotly_chart(fig, width="stretch")
else:
    st.warning(f"Veritabanı dosyası bulunamadı: `{FORECAST_DB_PATH}`")