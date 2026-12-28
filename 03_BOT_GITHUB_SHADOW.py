# ==============================================================================
# ARCHIVO: 03_BOT_GITHUB_SHADOW.py
# BOT: B10-SWEEP-4H (BOT_10_LIQUIDITY_SWEEP_4H - BIDIRECCIONAL GRADO A)
# ESTANDAR: PLAN DE AUDITORIA V3.0 BLINDADA / LLAVE MAESTRA V9.6
# FUENTE: Gate.io Futures Perpetuos USDT-M (100% ASCII PURO | HORA VET UTC-4)
# ==============================================================================

import os
import json
import math
import time
import requests
import pandas as pd
import numpy as np

# ------------------------------------------------------------------------------
# 1. FLOTA OFICIAL CERTIFICADA GRADO A (7 ACTIVOS) Y REGLAS DE LOTE MINIMO
# ------------------------------------------------------------------------------
ACTIVOS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "LINKUSDT",
    "ZECUSDT", "AVAXUSDT", "ATOMUSDT"
]

REGLAS = {
    "BTCUSDT":  {"step": 0.001, "min_q": 0.001, "min_n": 100.0},
    "ETHUSDT":  {"step": 0.001, "min_q": 0.001, "min_n": 20.0},
    "SOLUSDT":  {"step": 0.01,  "min_q": 0.01,  "min_n": 5.0},
    "LINKUSDT": {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0},
    "ZECUSDT":  {"step": 0.01,  "min_q": 0.01,  "min_n": 5.0},
    "AVAXUSDT": {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0},
    "ATOMUSDT": {"step": 0.1,   "min_q": 0.1,   "min_n": 5.0}
}

# Parametros Canonicos Certificados (NO MODIFICAR)
P_LOOKBACK = 30
P_VOL_LEN  = 20
P_K_VOL    = 1.30
P_EMA_LEN  = 200
P_ATR_LEN  = 14
P_SL_ATR   = 0.25
P_RR_TP    = 2.20
P_RIESGO   = 0.0050   # 0.50% por trade
P_MAX_LEV  = 10.0     # Tope apalancamiento 10x
P_FEE_PATA = 0.0005   # 0.05% por lado (0.10% ida/vuelta)

PROTO = "https" + ":" + "//"

# ------------------------------------------------------------------------------
# 2. COMUNICACION TELEGRAM Y PERSISTENCIA DE ESTADO
# ------------------------------------------------------------------------------
def enviar_telegram(msg):
    tk = os.getenv("TELEGRAM_TOKEN", "").strip()
    cid = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tk and cid:
        url = PROTO + "/".join(["api.telegram.org", "bot" + tk, "sendMessage"])
        for intento in range(3):
            try:
                requests.post(url, json={"chat_id": cid, "text": msg, "parse_mode": "Markdown"}, timeout=15)
                break
            except Exception as e:
                print(f"Error Telegram (intento {intento + 1}):", e)
                time.sleep(2)

def cargar_estado():
    if os.path.exists("estado_bot.json"):
        try:
            with open("estado_bot.json", "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {"balance": 60.00, "ultimas_velas": {}, "posiciones": {}, "historial": []}

def guardar_estado(st):
    with open("estado_bot.json", "w") as f:
        json.dump(st, f, indent=2)
    if st["historial"]:
        pd.DataFrame(st["historial"]).to_csv("historial_trades.csv", index=False)

def ajustar_lote(sym, qty_t, precio):
    r = REGLAS[sym]
    qty = round(math.floor(qty_t / r["step"]) * r["step"], 6)
    return qty if (qty >= r["min_q"] and (qty * precio) >= r["min_n"]) else 0.0

# ------------------------------------------------------------------------------
# 3. DESCARGA GATE.IO FUTURES USDT-M Y CALCULO DE INDICADORES (PARIDAD 1:1)
# ------------------------------------------------------------------------------
def descargar_futuros_4h(sym, limite=1000):
    try:
        contrato = sym.replace("USDT", "_USDT")
        url_g = PROTO + "/".join(["api.gateio.ws", "api", "v4", "futures", "usdt", "candlesticks"])
        r = requests.get(url_g, params={"contract": contrato, "interval": "4h", "limit": min(limite, 1000)}, timeout=15)
        if r.status_code == 200:
            lista = r.json()
            if lista and len(lista) > 210:
                df = pd.DataFrame(lista)[["t", "o", "h", "l", "c", "v"]].iloc[:-1].reset_index(drop=True)
                df.columns = ["ot", "o", "h", "l", "c", "v"]
                for col in ["o", "h", "l", "c", "v"]:
                    df[col] = df[col].astype(float)
                df["ot"] = (df["ot"].astype(np.int64)) * 1000
                return preparar_4h(df)
        else:
            print(f"[WARN] {contrato} HTTP {r.status_code}")
    except Exception as e:
        print(f"[ERR] {sym}: {e}")
    return pd.DataFrame()

def preparar_4h(df):
    df["dt_vet"] = pd.to_datetime(df["ot"], unit="ms", utc=True).dt.tz_convert("Etc/GMT+4")

    # Wilder ATR(14)
    prev_c = df["c"].shift(1)
    tr = pd.concat([
        df["h"] - df["l"],
        (df["h"] - prev_c).abs(),
        (df["l"] - prev_c).abs()
    ], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1.0 / P_ATR_LEN, adjust=False).mean()

    # SMA Volumen(20) y EMA(200)
    df["vol_sma"] = df["v"].rolling(window=P_VOL_LEN).mean()
    df["ema200"] = df["c"].ewm(span=P_EMA_LEN, adjust=False).mean()

    # Pools de Liquidez SSL y BSL (paridad exacta con ta.lowest(low, 28)[2])
    len_pool = max(1, P_LOOKBACK - 2)
    df["ssl_pool"] = df["l"].rolling(window=len_pool).min().shift(2)
    df["bsl_pool"] = df["h"].rolling(window=len_pool).max().shift(2)

    # Valores de vela anterior [1] para evaluacion en 2 velas
    df["prev_l"] = df["l"].shift(1)
    df["prev_h"] = df["h"].shift(1)
    df["prev_c"] = df["c"].shift(1)

    return df.dropna().reset_index(drop=True)

# ------------------------------------------------------------------------------
# 4. MOTOR DE EJECUCION SECUENCIAL SHADOW (SIN REPINTADO)
# ------------------------------------------------------------------------------
def ejecutar_ciclo():
    st = cargar_estado()
    for sym in ACTIVOS:
        df = descargar_futuros_4h(sym, 1000)
        if df.empty or len(df) < 10:
            continue

        ult_registrada = st.get("ultimas_velas", {}).get(sym, 0)
        if ult_registrada == 0:
            indices_nuevos = [len(df) - 1]
        else:
            indices_nuevos = [idx for idx in range(len(df)) if int(df["ot"].iloc[idx]) > ult_registrada]

        if not indices_nuevos:
            continue

        for idx in indices_nuevos:
            vela = df.iloc[idx]
            ult_ms = int(vela["ot"])
            h_vet = vela["dt_vet"].strftime("%Y-%m-%d %H:%M")
            h_tv = h_vet

            o_v = float(vela["o"])
            h_v = float(vela["h"])
            l_v = float(vela["l"])
            c_v = float(vela["c"])
            v_v = float(vela["v"])
            atr_v = float(vela["atr"])
            vsma_v = float(vela["vol_sma"])
            ema_v = float(vela["ema200"])
            ssl_v = float(vela["ssl_pool"])
            bsl_v = float(vela["bsl_pool"])
            prev_l = float(vela["prev_l"])
            prev_h = float(vela["prev_h"])
            prev_c = float(vela["prev_c"])

            # 1. Gestionar salida de posicion abierta (SL / TP)
            if sym in st["posiciones"]:
                p = st["posiciones"][sym]
                if p["dir"] == "LONG":
                    if l_v <= p["sl"]:
                        xp = p["sl"]
                        neto = ((xp - p["ep"]) * p["qty"]) - ((p["qty"] * p["ep"] + p["qty"] * xp) * P_FEE_PATA)
                        st["balance"] = round(st["balance"] + neto, 2)
                        st["historial"].append({
                            "Activo": sym, "Dir": "LONG", "Entrada": p["tin"], "Salida": h_vet,
                            "Motivo": "SL", "PyG": round(neto, 2), "Balance": st["balance"]
                        })
                        del st["posiciones"][sym]
                        enviar_telegram(
                            f"[CIERRE] *B10-SWEEP-4H LONG ({sym})*\n"
                            f"Motivo: `SL` | PyG: `${neto:+.2f}`\n"
                            f"Balance: `${st['balance']:.2f}` | VET: `{h_vet}`"
                        )
                    elif h_v >= p["tp"]:
                        xp = p["tp"]
                        neto = ((xp - p["ep"]) * p["qty"]) - ((p["qty"] * p["ep"] + p["qty"] * xp) * P_FEE_PATA)
                        st["balance"] = round(st["balance"] + neto, 2)
                        st["historial"].append({
                            "Activo": sym, "Dir": "LONG", "Entrada": p["tin"], "Salida": h_vet,
                            "Motivo": "TP", "PyG": round(neto, 2), "Balance": st["balance"]
                        })
                        del st["posiciones"][sym]
                        enviar_telegram(
                            f"[CIERRE] *B10-SWEEP-4H LONG ({sym})*\n"
                            f"Motivo: `TP` | PyG: `${neto:+.2f}`\n"
                            f"Balance: `${st['balance']:.2f}` | VET: `{h_vet}`"
                        )
                else:
                    if h_v >= p["sl"]:
                        xp = p["sl"]
                        neto = ((p["ep"] - xp) * p["qty"]) - ((p["qty"] * p["ep"] + p["qty"] * xp) * P_FEE_PATA)
                        st["balance"] = round(st["balance"] + neto, 2)
                        st["historial"].append({
                            "Activo": sym, "Dir": "SHORT", "Entrada": p["tin"], "Salida": h_vet,
                            "Motivo": "SL", "PyG": round(neto, 2), "Balance": st["balance"]
                        })
                        del st["posiciones"][sym]
                        enviar_telegram(
                            f"[CIERRE] *B10-SWEEP-4H SHORT ({sym})*\n"
                            f"Motivo: `SL` | PyG: `${neto:+.2f}`\n"
                            f"Balance: `${st['balance']:.2f}` | VET: `{h_vet}`"
                        )
                    elif l_v <= p["tp"]:
                        xp = p["tp"]
                        neto = ((p["ep"] - xp) * p["qty"]) - ((p["qty"] * p["ep"] + p["qty"] * xp) * P_FEE_PATA)
                        st["balance"] = round(st["balance"] + neto, 2)
                        st["historial"].append({
                            "Activo": sym, "Dir": "SHORT", "Entrada": p["tin"], "Salida": h_vet,
                            "Motivo": "TP", "PyG": round(neto, 2), "Balance": st["balance"]
                        })
                        del st["posiciones"][sym]
                        enviar_telegram(
                            f"[CIERRE] *B10-SWEEP-4H SHORT ({sym})*\n"
                            f"Motivo: `TP` | PyG: `${neto:+.2f}`\n"
                            f"Balance: `${st['balance']:.2f}` | VET: `{h_vet}`"
                        )

            # 2. Evaluar nueva entrada al cierre de vela (si no hay posicion activa)
            if sym not in st["posiciones"] and st["balance"] > 10.0 and atr_v > 0 and vsma_v > 0:
                vol_ok = v_v >= (P_K_VOL * vsma_v)

                if vol_ok:
                    # Gatillo LONG: Vela anterior barre SSL, vela actual recupera con cuerpo alcista
                    if (prev_l < ssl_v) and (prev_c <= ssl_v) and (c_v > ssl_v) and (c_v > o_v):
                        cand_sl = min(prev_l, l_v) - (P_SL_ATR * atr_v)
                        dist = c_v - cand_sl
                        if dist > 0:
                            sl = round(cand_sl, 4)
                            tp = round(c_v + (P_RR_TP * dist), 4)
                            qty_teorica = min((st["balance"] * P_RIESGO) / dist, (st["balance"] * P_MAX_LEV) / c_v)
                            qty = ajustar_lote(sym, qty_teorica, c_v)
                            if qty > 0:
                                st["posiciones"][sym] = {
                                    "dir": "LONG", "ep": c_v, "sl": sl, "tp": tp,
                                    "qty": qty, "tin": h_vet
                                }
                                enviar_telegram(
                                    f"[ENTRADA] *B10-SWEEP-4H - {sym}*\n"
                                    f"Lado: *LONG* (`SSL Sweep 2V + Vol>=1.3x`)\n"
                                    f"Precio: `{c_v:.4f}` | SL: `{sl:.4f}` | TP: `{tp:.4f}`\n"
                                    f"VET: `{h_vet}` | *TV 4H: `{h_tv}`*"
                                )

                    # Gatillo SHORT: Vela anterior barre BSL, vela actual rechaza bajo EMA200
                    elif (c_v < ema_v) and (prev_h > bsl_v) and (prev_c >= bsl_v) and (c_v < bsl_v) and (c_v < o_v):
                        cand_sl = max(prev_h, h_v) + (P_SL_ATR * atr_v)
                        dist = cand_sl - c_v
                        if dist > 0:
                            sl = round(cand_sl, 4)
                            tp = round(c_v - (P_RR_TP * dist), 4)
                            qty_teorica = min((st["balance"] * P_RIESGO) / dist, (st["balance"] * P_MAX_LEV) / c_v)
                            qty = ajustar_lote(sym, qty_teorica, c_v)
                            if qty > 0:
                                st["posiciones"][sym] = {
                                    "dir": "SHORT", "ep": c_v, "sl": sl, "tp": tp,
                                    "qty": qty, "tin": h_vet
                                }
                                enviar_telegram(
                                    f"[ENTRADA] *B10-SWEEP-4H - {sym}*\n"
                                    f"Lado: *SHORT* (`BSL Sweep 2V + Vol>=1.3x + <EMA200`)\n"
                                    f"Precio: `{c_v:.4f}` | SL: `{sl:.4f}` | TP: `{tp:.4f}`\n"
                                    f"VET: `{h_vet}` | *TV 4H: `{h_tv}`*"
                                )

            st.setdefault("ultimas_velas", {})[sym] = ult_ms

    guardar_estado(st)
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        enviar_telegram(f"[B10-SWEEP-4H] Test Shadow Futuros OK. Balance: `${st['balance']:.2f}`.")

if __name__ == "__main__":
    ejecutar_ciclo()
