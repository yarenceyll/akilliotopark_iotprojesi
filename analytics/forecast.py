import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from prophet import Prophet

CAPACITY = 4
DEFAULT_DB_PATH = Path(__file__).resolve().parent / "sim.db"
MIN_HOURS_FOR_FORECAST = 48  # daha az saatlik veriyle Prophet anlamlı tahmin üretemez

def load_hourly_series(db_path: Path, capacity: int = CAPACITY) -> pd.DataFrame:
    """SQLite entry_log tablosundan saatlik doluluk serisi (ds, y) üretir."""
    if not db_path.exists():
        raise FileNotFoundError(f"Veritabani bulunamadi: {db_path}")

    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        query = """
            SELECT strftime('%Y-%m-%d %H:00', ts) AS saat, MAX(occupancy) AS doluluk
            FROM entry_log
            WHERE event IN ('entry', 'exit')
            GROUP BY saat
            ORDER BY saat
        """
        df = pd.read_sql_query(query, conn)
    finally:
        conn.close()

    # veritabanı boşsa (henüz giriş/çıkış yoksa) tek satırlık sıfır değerli seri döndür
    if df.empty:
        now_hour = datetime.now().replace(minute=0, second=0, microsecond=0)
        return pd.DataFrame({"ds": [now_hour], "y": [0.0]})

    df["ds"] = pd.to_datetime(df["saat"])
    df = df.set_index("ds")[["doluluk"]].sort_index()

    # eksik saatleri önceki doluluk değeriyle tamamla
    full_idx = pd.date_range(start=df.index.min(), end=df.index.max(), freq="h")
    df = df.reindex(full_idx)
    df["doluluk"] = df["doluluk"].ffill().fillna(0.0).clip(0, capacity)

    out = df.reset_index().rename(columns={"index": "ds", "doluluk": "y"})
    out["y"] = out["y"].astype(float)
    return out


def evaluate_mae(df: pd.DataFrame, horizon_hours: int = 168, capacity: int = CAPACITY) -> float | None:
    """Son horizon_hours (varsayılan 7 gün = 168 saat) için MAE hesaplar."""
    if len(df) <= horizon_hours + 24:
        return None

    train_df = df.iloc[:-horizon_hours].copy()
    test_df = df.iloc[-horizon_hours:].copy()

    model = Prophet(weekly_seasonality=True, daily_seasonality=True)
    model.fit(train_df)

    future = test_df[["ds"]].copy()
    forecast = model.predict(future)
    preds = np.clip(forecast["yhat"].to_numpy(), 0, capacity)
    actuals = test_df["y"].to_numpy()

    mae = float(np.mean(np.abs(actuals - preds)))
    return round(mae, 2)


def run_forecast(db_path: Path = DEFAULT_DB_PATH, periods: int = 168, capacity: int = CAPACITY) -> dict:
    """Modeli eğitir, MAE hesaplar, gelecek tahminini ve Cuma 14:00 özetini döndürür."""
    series_df = load_hourly_series(db_path=db_path, capacity=capacity)
    if len(series_df) < MIN_HOURS_FOR_FORECAST:
        # Prophet için yeterli geçmiş yok: forecast=None döner, panel bilgi mesajı gösterir
        return {"history": series_df, "forecast": None, "mae": None, "friday_14": None}
    mae = evaluate_mae(series_df, horizon_hours=min(168, max(24, len(series_df) // 4)), capacity=capacity)

    model = Prophet(weekly_seasonality=True, daily_seasonality=True)
    model.fit(series_df)

    future = model.make_future_dataframe(periods=periods, freq="h")
    forecast = model.predict(future)

    for col in ["yhat", "yhat_lower", "yhat_upper"]:
        if col in forecast.columns:
            forecast[col] = np.clip(forecast[col], 0, capacity)

    forecast["occupancy_pct"] = np.round((forecast["yhat"] / capacity) * 100, 1)

    # gelecekteki ilk cuma 14:00 kaydını bul
    last_actual_ds = series_df["ds"].max()
    future_only = forecast[forecast["ds"] > last_actual_ds].copy()
    friday_14 = future_only[(future_only["ds"].dt.day_of_week == 4) & (future_only["ds"].dt.hour == 14)]

    if friday_14.empty:
        friday_14 = forecast[(forecast["ds"].dt.day_of_week == 4) & (forecast["ds"].dt.hour == 14)].tail(1)

    friday_summary = None
    if not friday_14.empty:
        row = friday_14.iloc[0]
        pct = int(round(float(row["yhat"]) / capacity * 100))
        friday_summary = {
            "ds": row["ds"].strftime("%Y-%m-%d %H:%M"),
            "yhat": round(float(row["yhat"]), 1),
            "capacity": capacity,
            "pct": pct,
            "sentence": f"Cuma 14:00'te otopark %{pct} dolu olacak ({row['yhat']:.1f}/{capacity} arac)",
        }

    return {
        "history": series_df,
        "forecast": forecast,
        "mae": mae,
        "friday_14": friday_summary,
    }


if __name__ == "__main__":
    result = run_forecast()
    print(f"MAE (test seti): {result['mae']} arac")
    if result["friday_14"]:
        print("Demo tahmin cumlesi:", result["friday_14"]["sentence"])
    print(result["forecast"][["ds", "yhat", "yhat_lower", "yhat_upper", "occupancy_pct"]].tail(5))