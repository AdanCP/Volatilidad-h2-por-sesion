"""Reversion a la media DIARIA (estilo Larry Connors) para indices y oro. Estrategia propia: no usa engine.simular ni reversion.py.

Velas diarias: se arman desde las velas M5 con una sesion configurable en HORA LOCAL de la bolsa (indices EEUU: contado 09:30-16:00 de Nueva York;
oro: corte diario, por defecto 17:00 de NY a 17:00 del dia siguiente). Solo cuentan los dias COMPLETOS; los incompletos (cierres anticipados, huecos) se
saltan y los feriados (sin velas) se cuentan aparte. Todos los indicadores diarios (SMA, RSI de Wilder, ATR de Wilder) salen de dias ya cerrados.

Momento de la decision (sin mirar el futuro): la señal se calcula con la vela M5 que CIERRA `rd_antes_min` minutos antes del fin de la sesion (15:50 de NY por
defecto); su cierre es el cierre PROVISIONAL del dia (maximo / minimo / cierre del dia hasta esa vela). Se entra a ese mismo precio (largo al ask = cierre +
spread, corto al bid = cierre). Alternativa `rd_entrada="apertura"`: la señal sale con el dia ya cerrado y se entra en la apertura de la sesion siguiente.
Nunca se calcula con el cierre final y se entra a ese mismo precio.

Salidas: a la hora de decision de cada dia (cierre provisional contra la SMA de salida y/o RSI(2) de salida), por tiempo (D dias habiles) o al cerrar la
semana (si no se mantiene el fin de semana). SL OBLIGATORIO (entrada -/+ k x ATR(14) diario) revisado vela por vela, de dia y de noche. Si una vela abre mas alla
del SL se sale al PRECIO DE APERTURA (gap), no al SL. Sin TP (opcional en R, apagado).
Costos: spread de cada vela + costo extra por operacion + swap en US$ por lote por noche (triple el dia configurado) + comision por lote.
Cuenta: reglas de perdida diaria / total, proteccion del SL, riesgo maximo por operacion y pausa tras una perdida, reimplementadas aca.
"""
from dataclasses import dataclass, field, replace
from typing import Optional
import itertools

import numpy as np
import pandas as pd

import engine as eng
import noticias as noti_
import sessions as ses

SETUPS = ("rsi", "ibs", "bajistas")
ENTRADAS = ("decision", "apertura")
LOTE_MODOS = ("fijo", "riesgo")

PRESETS = {
    "nq": {"nombre": "Nasdaq 100 (contado NY)", "rd_tz": "America/New_York", "rd_inicio": 9 * 60 + 30, "rd_largo": 390, "rd_tolerancia": 1.0},
    "oro": {"nombre": "Oro (corte 17:00 NY)", "rd_tz": "America/New_York", "rd_inicio": 17 * 60, "rd_largo": 1440, "rd_tolerancia": 0.95},
}


def hhmm(minutos: int) -> str:
    return f"{int(minutos) // 60:02d}:{int(minutos) % 60:02d}"


@dataclass
class ConfigRD:
    rd_tz: str = "America/New_York"
    rd_inicio: int = 9 * 60 + 30            # inicio de la sesion (hora local de la bolsa)
    rd_largo: int = 390                     # largo de la sesion en minutos (390 = 9:30-16:00; 1440 = oro 17:00-17:00)
    rd_antes_min: int = 10                  # la decision es la vela que CIERRA estos minutos antes del fin de la sesion (15:50)
    rd_tolerancia: float = 1.0              # fraccion minima de velas esperadas para que el dia cuente (indices 1.0; oro ~0.95)
    rd_entrada: str = "decision"            # "decision" (vela de las 15:50) | "apertura" (apertura de la sesion siguiente)
    # setup (uno solo)
    rd_setup: str = "rsi"
    rd_rsi_umbral: float = 10.0
    rd_ibs_umbral: float = 0.2
    rd_k_bajistas: int = 3
    rd_sma_tend: int = 200                  # filtro de tendencia OBLIGATORIO
    rd_conf_sma5: bool = False              # confirmacion opcional: cierre por debajo de la SMA(5) (largos)
    rd_cortos: bool = False                 # los cortos van en espejo
    # salidas
    rd_salida_sma: bool = True
    rd_sma_salida: int = 5
    rd_salida_rsi: bool = False
    rd_rsi_salida: float = 70.0
    rd_dias_max: int = 5
    rd_sl_k: float = 2.0                    # SL = k x ATR(14) diario. NO se puede apagar.
    rd_atr_n: int = 14
    rd_tp_r: float = 0.0                    # TP en R (0 = sin TP)
    rd_no_mantener: bool = True             # no mantener el fin de semana (cierra el ultimo dia de la semana y ese dia no abre)
    # swap (US$ por lote por noche, con el signo del broker: negativo = cobra) y rollover
    rd_swap_largo: float = 0.0
    rd_swap_corto: float = 0.0
    rd_triple_dia: int = 2                  # dia de la semana (0 = lunes) en que el swap cuenta triple; -1 = ninguno
    rd_roll_tz: str = "America/New_York"
    rd_roll_min: int = 17 * 60              # hora local del rollover
    # lotes
    rd_lote_modo: str = "fijo"              # "fijo" | "riesgo"
    rd_lotes: float = 1.0
    rd_riesgo_usd: float = 100.0
    rd_vu_lote: float = 1.0                 # US$ por cada 1,00 de precio y por lote
    rd_comision_lote: float = 0.0           # comision por lote y por operacion (ida y vuelta)

    @classmethod
    def preset(cls, clave: str, **cambios) -> "ConfigRD":
        p = {k: v for k, v in PRESETS[clave].items() if k != "nombre"}
        return cls(**{**p, **cambios})

    def validar(self, cfg) -> None:
        try:
            import zoneinfo
            zoneinfo.ZoneInfo(self.rd_tz)
            zoneinfo.ZoneInfo(self.rd_roll_tz)
        except Exception:
            raise ValueError("Reversión diaria: la zona horaria no existe.")
        if not 0 <= self.rd_inicio < 1440 or not 0 < self.rd_largo <= 1440:
            raise ValueError("Reversión diaria: el inicio y el largo de la sesión no son válidos.")
        if not 0 <= self.rd_antes_min < self.rd_largo:
            raise ValueError("Reversión diaria: los minutos antes del cierre tienen que ser menores que la sesión.")
        if not 0 < self.rd_tolerancia <= 1:
            raise ValueError("Reversión diaria: la tolerancia de velas completas tiene que estar entre 0 y 1.")
        if self.rd_entrada not in ENTRADAS:
            raise ValueError("Reversión diaria: la entrada es 'decision' o 'apertura'.")
        if self.rd_setup not in SETUPS:
            raise ValueError("Reversión diaria: el setup es 'rsi', 'ibs' o 'bajistas'.")
        if self.rd_sma_tend < 2 or self.rd_sma_salida < 2:
            raise ValueError("Reversión diaria: las SMA necesitan al menos 2 días.")
        if not (0 < self.rd_ibs_umbral < 1) or not (0 < self.rd_rsi_umbral < 50) or self.rd_k_bajistas < 1:
            raise ValueError("Reversión diaria: umbrales fuera de rango (RSI 0-50, IBS 0-1, cierres bajistas >= 1).")
        if not (self.rd_salida_sma or self.rd_salida_rsi):
            raise ValueError("Reversión diaria: elegí al menos una salida por señal (SMA y/o RSI). El SL y el tiempo máximo siempre rigen.")
        if not 50 < self.rd_rsi_salida < 100:
            raise ValueError("Reversión diaria: el RSI de salida tiene que estar entre 50 y 100.")
        if self.rd_dias_max < 1:
            raise ValueError("Reversión diaria: el máximo de días abierta es al menos 1.")
        if not self.rd_sl_k > 0:
            raise ValueError("Reversión diaria: el SL es obligatorio (k × ATR mayor que 0); no se puede apagar.")
        if self.rd_atr_n < 2 or self.rd_tp_r < 0:
            raise ValueError("Reversión diaria: ATR o TP no válidos.")
        if self.rd_lote_modo not in LOTE_MODOS:
            raise ValueError("Reversión diaria: el lote es 'fijo' o 'riesgo'.")
        if not self.rd_vu_lote > 0:
            raise ValueError("Reversión diaria: hace falta el valor en US$ por 1,00 de precio y por lote.")
        if self.rd_lote_modo == "fijo" and not self.rd_lotes > 0:
            raise ValueError("Reversión diaria: el lote fijo tiene que ser mayor que 0.")
        if self.rd_lote_modo == "riesgo" and not self.rd_riesgo_usd > 0:
            raise ValueError("Reversión diaria: el riesgo en US$ por operación tiene que ser mayor que 0.")
        if not -1 <= self.rd_triple_dia <= 6 or not 0 <= self.rd_roll_min < 1440:
            raise ValueError("Reversión diaria: día del swap triple u hora del rollover no válidos.")
        if cfg.servidor_offset_horas is None:
            raise ValueError("Reversión diaria: hace falta el desfase horario del servidor (servidor_offset_horas).")
        no_soportadas = [n for n, on in (("pausa tras ganancia", cfg.pausa_gan_activa), ("retiros / consistencia", cfg.retiro_activo),
                                         ("breakeven", cfg.be_activo), ("cierre parcial", cfg.parcial_activo),
                                         ("reentrada", cfg.reentrada_activa), ("pullback", cfg.pullback_activo)) if on]
        if no_soportadas:
            raise ValueError("Reversión diaria: no soporta " + ", ".join(no_soportadas) + ". Apagalo para correr esta estrategia.")
        if cfg.reglas_activas and not cfg.capital > 0:
            raise ValueError("Reversión diaria: las reglas de cuenta necesitan el capital.")


# ------------------------------------------------------------------ velas diarias
@dataclass
class PrepRD:
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    sp: np.ndarray
    indice: pd.DatetimeIndex
    per: int                                # minutos por vela
    wr: np.ndarray                          # minutos de pared (zona del rollover) de la APERTURA de cada vela
    dkey: np.ndarray                        # clave de dia de las reglas de cuenta
    D: dict                                 # tabla de dias validos (arrays)
    embudo: dict
    avisos: list
    noti: Optional[dict] = None


def velas_diarias(df: pd.DataFrame, cfg, rd: ConfigRD):
    """Arma los dias validos desde las velas. Devuelve (D, embudo, per)."""
    per_s = noti_.periodo_seg(df.index)
    if per_s % 60 or per_s < 60:
        raise ValueError("Reversión diaria: las velas tienen que ser de un número entero de minutos.")
    per = per_s // 60
    if rd.rd_largo % per or (rd.rd_largo - rd.rd_antes_min) % per:
        raise ValueError(f"Reversión diaria: la sesión y la hora de decisión tienen que ser múltiplos de la vela de {per} minutos.")
    n = len(df)
    utc = ses.servidor_a_utc(df.index, cfg.servidor_offset_horas, cfg.servidor_dst_eeuu)
    loc = pd.DatetimeIndex(utc).tz_localize("UTC").tz_convert(rd.rd_tz).tz_localize(None)
    w = loc.values.astype("datetime64[m]").astype(np.int64)
    rel = w - rd.rd_inicio
    sid = np.floor_divide(rel, 1440)
    off = rel - sid * 1440
    en = off < rd.rd_largo
    pos = np.flatnonzero(en)
    o, h, l, c = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    esp = rd.rd_largo // per
    dec_off = rd.rd_largo - rd.rd_antes_min - per
    n_dec = dec_off // per + 1
    campos = ("O", "H", "L", "C", "pH", "pL", "pC", "ini_i", "dec_i", "fin_i", "lab", "wd", "sem", "completo")
    out = {k: [] for k in campos}
    emb = {"sesiones": 0, "validas": 0, "incompletas": 0, "sin_decision": 0, "sin_datos": 0, "fin_de_semana": 0}
    if len(pos):
        s_e = sid[pos]
        cortes = np.r_[0, np.flatnonzero(np.diff(s_e) != 0) + 1, len(pos)]
        ult = len(cortes) - 2
        for g in range(len(cortes) - 1):
            p = pos[cortes[g]:cortes[g + 1]]
            of = off[p]
            m_dec = np.flatnonzero(of == dec_off)
            dec_p = int(p[m_dec[0]]) if len(m_dec) else -1
            if dec_p >= 0:
                cierre_dec = loc[dec_p] + pd.Timedelta(minutes=per)
                lab = cierre_dec.normalize()
            else:
                lab = (loc[int(p[0])] + pd.Timedelta(minutes=int(rd.rd_largo))).normalize() if rd.rd_largo >= 1440 else loc[int(p[0])].normalize()
            if lab.weekday() >= 5:
                emb["fin_de_semana"] += 1
                continue
            emb["sesiones"] += 1
            hasta = of <= dec_off
            ok_dec = dec_p >= 0 and int(hasta.sum()) >= rd.rd_tolerancia * n_dec - 1e-9
            ok_full = len(p) >= rd.rd_tolerancia * esp - 1e-9 and ok_dec
            valida = ok_full or (g == ult and ok_dec)         # el ultimo dia de los datos puede estar cortado despues de la decision
            if not valida:
                emb["incompletas" if dec_p >= 0 else "sin_decision"] += 1
                continue
            emb["validas"] += 1
            q = p[hasta]
            out["O"].append(o[p[0]]); out["H"].append(h[p].max()); out["L"].append(l[p].min()); out["C"].append(c[p[-1]])
            out["pH"].append(h[q].max()); out["pL"].append(l[q].min()); out["pC"].append(c[dec_p])
            out["ini_i"].append(int(p[0])); out["dec_i"].append(dec_p); out["fin_i"].append(int(p[-1]))
            out["lab"].append(lab.to_datetime64().astype("datetime64[D]")); out["wd"].append(lab.weekday())
            out["sem"].append(lab.isocalendar()[0] * 100 + lab.isocalendar()[1]); out["completo"].append(bool(ok_full))
    D = {k: np.asarray(v) for k, v in out.items()}
    for k in ("O", "H", "L", "C", "pH", "pL", "pC"):
        D[k] = D[k].astype(float) if len(D[k]) else np.zeros(0)
    for k in ("ini_i", "dec_i", "fin_i", "wd", "sem"):
        D[k] = D[k].astype(np.int64) if len(D[k]) else np.zeros(0, dtype=np.int64)
    if len(D["lab"]):
        emb["sin_datos"] = max(int(np.busday_count(D["lab"][0], D["lab"][-1] + np.timedelta64(1, "D"))) - len(D["lab"]) - emb["incompletas"] - emb["sin_decision"], 0)
    return D, emb, per


def preparar_rd(df: pd.DataFrame, cfg, rd: ConfigRD) -> PrepRD:
    rd.validar(cfg)
    D, emb, per = velas_diarias(df, cfg, rd)
    if len(D["C"]) < 30:
        raise ValueError("Reversión diaria: hay menos de 30 días completos; no alcanza para calcular indicadores.")
    utc = ses.servidor_a_utc(df.index, cfg.servidor_offset_horas, cfg.servidor_dst_eeuu)
    wl = pd.DatetimeIndex(utc).tz_localize("UTC").tz_convert(rd.rd_roll_tz).tz_localize(None)
    wr = wl.values.astype("datetime64[m]").astype(np.int64)
    noti = None
    avisos = []
    if cfg.noticias_activo:
        utc_n = utc
        if cfg.noticias_fuente == "csv":
            ev_n = np.asarray(cfg.noticias_eventos, dtype=np.int64)
        else:
            ev_n, _a, avisos_n = noti_.eventos_en_velas(df, cfg)
            avisos += list(avisos_n)
        noti = noti_.armar(utc_n, ev_n, cfg.noticias_min)
    if len(D["C"]) and emb["incompletas"] + emb["sin_decision"] > 0.2 * max(emb["sesiones"], 1):
        avisos.append(f"{emb['incompletas'] + emb['sin_decision']} de {emb['sesiones']} sesiones quedaron incompletas: revisá el horario de la sesión, el desfase del servidor o la tolerancia.")
    return PrepRD(df["Open"].to_numpy(float), df["High"].to_numpy(float), df["Low"].to_numpy(float), df["Close"].to_numpy(float),
                  eng._spread(df, cfg), df.index, per, wr, eng.claves_dia(df.index, cfg), D, emb, avisos, noti)


# ------------------------------------------------------------------ indicadores diarios (solo con dias cerrados + el cierre provisional)
def _wilder_rsi_estado(C, n):
    """Ganancia y perdida medias de Wilder tras cada dia CERRADO (nan hasta tener n cambios)."""
    K = len(C)
    ag, al = np.full(K, np.nan), np.full(K, np.nan)
    if K <= n:
        return ag, al
    ch = np.diff(C, prepend=np.nan)
    g, p = np.where(ch > 0, ch, 0.0), np.where(ch < 0, -ch, 0.0)
    ag[n], al[n] = g[1:n + 1].mean(), p[1:n + 1].mean()
    for k in range(n + 1, K):
        ag[k] = (ag[k - 1] * (n - 1) + g[k]) / n
        al[k] = (al[k - 1] * (n - 1) + p[k]) / n
    return ag, al


def _rsi_de(ag, al):
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = ag / al
        r = 100.0 - 100.0 / (1.0 + rs)
    r = np.where(al == 0, np.where(ag == 0, 50.0, 100.0), r)
    return np.where(np.isnan(ag) | np.isnan(al), np.nan, r)


def _atr_cerrado(H, L, C, n):
    """ATR de Wilder tras cada dia CERRADO."""
    K = len(C)
    tr = np.empty(K)
    tr[0] = H[0] - L[0]
    pc = C[:-1]
    tr[1:] = np.maximum(H[1:] - L[1:], np.maximum(np.abs(H[1:] - pc), np.abs(L[1:] - pc)))
    a = np.full(K, np.nan)
    if K >= n:
        a[n - 1] = tr[:n].mean()
        for k in range(n, K):
            a[k] = (a[k - 1] * (n - 1) + tr[k]) / n
    return a


def _sma_prov(C, pC, N):
    """SMA(N) del dia k: los N-1 cierres finales anteriores + el cierre provisional del dia k."""
    K = len(C)
    cs = np.r_[0.0, np.cumsum(C)]
    out = np.full(K, np.nan)
    k = np.arange(N - 1, K)
    out[k] = (cs[k] - cs[k - N + 1] + pC[k]) / N
    return out


def indicadores(D: dict, rd: ConfigRD) -> dict:
    """Indicadores y señales por dia. En modo 'decision' el dia k usa su cierre PROVISIONAL (vela de las 15:50) y el ATR hasta el dia k-1;
    en modo 'apertura' el dia k ya esta cerrado (maximo, minimo y cierre finales) y el ATR llega hasta k."""
    ap = rd.rd_entrada == "apertura"
    C = D["C"]
    pH, pL, pC = (D["H"], D["L"], D["C"]) if ap else (D["pH"], D["pL"], D["pC"])
    K = len(C)
    sma_t = _sma_prov(C, pC, rd.rd_sma_tend)
    sma_s = _sma_prov(C, pC, rd.rd_sma_salida)
    sma_5 = _sma_prov(C, pC, 5)
    ag, al = _wilder_rsi_estado(C, 2)
    gp = np.r_[np.nan, np.maximum(pC[1:] - C[:-1], 0.0)]
    pp = np.r_[np.nan, np.maximum(C[:-1] - pC[1:], 0.0)]
    ag_p, al_p = np.full(K, np.nan), np.full(K, np.nan)
    ag_p[1:] = (ag[:-1] * 1 + gp[1:]) / 2.0
    al_p[1:] = (al[:-1] * 1 + pp[1:]) / 2.0
    rsi = _rsi_de(ag_p, al_p)
    atr_c = _atr_cerrado(D["H"], D["L"], C, rd.rd_atr_n)
    atr = atr_c.copy() if ap else np.r_[np.nan, atr_c[:-1]]
    with np.errstate(divide="ignore", invalid="ignore"):
        ibs = np.where(pH > pL, (pC - pL) / (pH - pL), np.nan)
    baj_c = np.r_[False, C[1:] < C[:-1]]                     # dias cerrados bajistas (k contra k-1)
    alc_c = np.r_[False, C[1:] > C[:-1]]
    def corrida(b):
        r = np.zeros(K, dtype=np.int64)
        for k in range(1, K):
            r[k] = r[k - 1] + 1 if b[k] else 0
        return r
    rb, ra = corrida(baj_c), corrida(alc_c)
    kb = rd.rd_k_bajistas
    prev = lambda a: np.r_[0, a[:-1]]
    pc_prev = np.r_[np.nan, C[:-1]]
    with np.errstate(invalid="ignore"):
        baj_k = (pC < pc_prev) & (prev(rb) >= kb - 1)
        alc_k = (pC > pc_prev) & (prev(ra) >= kb - 1)
        trend_l, trend_s = pC > sma_t, pC < sma_t
        if rd.rd_setup == "rsi":
            set_l, set_s = rsi < rd.rd_rsi_umbral, rsi > 100.0 - rd.rd_rsi_umbral
        elif rd.rd_setup == "ibs":
            set_l, set_s = ibs < rd.rd_ibs_umbral, ibs > 1.0 - rd.rd_ibs_umbral
        else:
            set_l, set_s = baj_k, alc_k
        conf_l = (pC < sma_5) if rd.rd_conf_sma5 else np.ones(K, dtype=bool)
        conf_s = (pC > sma_5) if rd.rd_conf_sma5 else np.ones(K, dtype=bool)
        ex_l = np.zeros(K, dtype=bool)
        ex_s = np.zeros(K, dtype=bool)
        if rd.rd_salida_sma:
            ex_l |= pC > sma_s
            ex_s |= pC < sma_s
        if rd.rd_salida_rsi:
            ex_l |= rsi > rd.rd_rsi_salida
            ex_s |= rsi < 100.0 - rd.rd_rsi_salida
    listo = ~(np.isnan(sma_t) | np.isnan(atr) | np.isnan(rsi))
    if rd.rd_conf_sma5 or rd.rd_salida_sma:
        listo &= ~np.isnan(sma_5) & ~np.isnan(sma_s)
    ent_l = listo & trend_l & set_l & conf_l
    ent_s = listo & trend_s & set_s & conf_s & rd.rd_cortos
    return {"sma_tend": sma_t, "sma_salida": sma_s, "sma5": sma_5, "rsi": rsi, "ibs": ibs, "atr": atr, "listo": listo,
            "trend_l": trend_l, "trend_s": trend_s, "set_l": set_l, "set_s": set_s, "ent_l": ent_l, "ent_s": ent_s,
            "ex_l": ex_l, "ex_s": ex_s}


# ------------------------------------------------------------------ simulacion
def _stop_y_tp(PD, a, b, lado, entrada, stop, tp, b_solo_apertura=False):
    """Revisa las velas a..b (incluidas) contra el stop y el TP. Con b_solo_apertura la ultima vela solo se mira por su apertura (la salida es a la apertura).
    Devuelve (j, precio, motivo, gap) o None. Una vela que abre mas alla del stop sale al precio de APERTURA (gap). El stop gana sobre el TP en la misma vela."""
    o, h, l, sp = PD.o, PD.h, PD.l, PD.sp
    if b < a:
        return None
    fin = b - 1 if b_solo_apertura else b
    if lado == 1:
        if fin >= a:
            hs = l[a:fin + 1] <= stop
            ht = (h[a:fin + 1] >= tp) if tp is not None else np.zeros(fin - a + 1, dtype=bool)
        else:
            hs = ht = np.zeros(0, dtype=bool)
        js = int(np.argmax(hs)) if hs.any() else None
        jt = int(np.argmax(ht)) if ht.any() else None
    else:
        if fin >= a:
            hs = h[a:fin + 1] + sp[a:fin + 1] >= stop
            ht = (l[a:fin + 1] + sp[a:fin + 1] <= tp) if tp is not None else np.zeros(fin - a + 1, dtype=bool)
        else:
            hs = ht = np.zeros(0, dtype=bool)
        js = int(np.argmax(hs)) if hs.any() else None
        jt = int(np.argmax(ht)) if ht.any() else None
    if b_solo_apertura:                                       # la ultima vela: solo el precio de apertura
        px_b = o[b] if lado == 1 else o[b] + sp[b]
        if js is None and ((px_b <= stop) if lado == 1 else (px_b >= stop)):
            js = b - a
        if jt is None and tp is not None and ((px_b >= tp) if lado == 1 else (px_b <= tp)) and (js is None or js > b - a):
            jt = b - a
    if js is not None and (jt is None or js <= jt):
        j = a + js
        px_o = o[j] if lado == 1 else o[j] + sp[j]
        gap = (px_o < stop) if lado == 1 else (px_o > stop)
        return j, float(px_o if gap else stop), "gap" if gap else "sl", bool(gap)
    if jt is not None:
        j = a + jt
        px_o = o[j] if lado == 1 else o[j] + sp[j]
        fav = (px_o > tp) if lado == 1 else (px_o < tp)
        return j, float(px_o if fav else tp), "tp", False
    return None


def _ejecucion(PD, rd):
    """Vela de ejecucion de cada dia (-1 si no hay) y si se opera al 'close' de esa vela o a su 'open'."""
    D = PD.D
    K = len(D["C"])
    if rd.rd_entrada == "decision":
        return D["dec_i"].copy(), "close"
    E = np.full(K, -1, dtype=np.int64)
    E[:-1] = D["ini_i"][1:]
    return E, "open"


def _noches(PD, rd, t_ent, t_sal, lado):
    """Noches abiertas entre dos instantes (minutos de pared de la zona del rollover): rollovers Lun-Vie, triple el dia configurado.
    Devuelve (noches enteras, noches ponderadas)."""
    d0, d1 = int(t_ent // 1440), int(t_sal // 1440) + 1
    n = pond = 0
    for d in range(d0, d1 + 1):
        r = d * 1440 + rd.rd_roll_min
        if t_ent < r <= t_sal:
            wd = (d + 3) % 7
            if wd < 5:
                n += 1
                pond += 3 if wd == rd.rd_triple_dia else 1
    return n, pond


def _cuenta_nueva(cfg):
    p_dia, p_tot = cfg.limites_efectivos()
    return {"capital": float(cfg.capital), "p_dia": p_dia, "modo_dia": cfg.perd_dia_modo, "p_tot": p_tot, "modo_tot": cfg.perd_tot_modo,
            "proteger": bool(cfg.proteger_sl), "riesgo_pct": float(cfg.riesgo_op_pct) if cfg.riesgo_op_activo else None,
            "pausa_min": float(cfg.pausa_min) if cfg.pausa_activa else None, "sentido": cfg.pausa_sentido}


def simular_rd(PD: PrepRD, cfg, rd: ConfigRD, lo: int = 0, hi: Optional[int] = None, sig: Optional[dict] = None):
    """Simula la estrategia. Las entradas se toman solo con la vela de ejecucion entre lo y hi (indices de vela). Devuelve (trades DataFrame, contadores, cuenta)."""
    D = PD.D
    n = len(PD.c)
    hi = n if hi is None else hi
    sig = sig if sig is not None else indicadores(D, rd)
    K = len(D["C"])
    o, h, l, c, sp = PD.o, PD.h, PD.l, PD.c, PD.sp
    E, kind = _ejecucion(PD, rd)
    lab, sem, per = D["lab"], D["sem"], PD.per
    cruza = np.zeros(K, dtype=bool)                          # el dia siguiente es de otra semana (o no hay): con no_mantener se cierra / no se abre
    if K:
        cruza[:-1] = sem[1:] != sem[:-1]
        cruza[-1] = False
    ct = _cuenta_nueva(cfg) if cfg.reglas_activas else None
    cap = float(cfg.capital)
    cs = {"saltadas_dia": 0, "saltadas_pausa": 0, "saltadas_pausa_gan": 0, "saltadas_retroceso": 0, "saltadas_riesgo": 0, "saltadas_proteccion": 0,
          "forzadas": 0, "dias_bloqueados": 0, "quemada": False, "quemada_en": None, "peor_dia_usd": 0.0,
          "balance_final": cap, "balance_min": cap, "balance_max": cap, "retiros": [], "retirado": 0.0, "prot_desde": None, "prot_n": 0}
    S = {"bal": cap, "pico": cap, "dia": None, "bal_dia": cap, "bloq": None, "perd_j": {1: None, -1: None}}
    cont = {"señales": 0, "tomadas": 0, "ignoradas_posicion": 0, "saltadas_finde": 0, "saltadas_noticias": 0, "saltadas_lote_min": 0,
            "saltadas_cuenta": 0, "saltadas_sl_invalido": 0}
    ts_min = PD.indice.to_numpy().astype("datetime64[s]").astype("int64") / 60.0
    dkey = PD.dkey
    filas = []

    def rodar_dia(j):
        if S["dia"] != dkey[j]:
            S["dia"], S["bal_dia"] = dkey[j], S["bal"]

    def pisos():
        pd_, pt_ = -np.inf, -np.inf
        if ct["p_dia"] > 0:
            pd_ = S["bal_dia"] * (1 - ct["p_dia"] / 100.0) if ct["modo_dia"] == "trailing" else S["bal_dia"] - ct["p_dia"] / 100.0 * cap
        if ct["p_tot"] > 0:
            pt_ = (S["pico"] if ct["modo_tot"] == "trailing" else cap) * (1 - ct["p_tot"] / 100.0)
        return pd_, pt_

    def frena(lado, j):
        if ct["pausa_min"] is None:
            return False
        u = S["perd_j"]
        s = ct["sentido"]
        jj = u[lado] if s == "mismo" else (u[-lado] if s == "contrario" else max([x for x in u.values() if x is not None], default=None))
        return jj is not None and ts_min[j] - ts_min[jj] < ct["pausa_min"]

    def puerta(d, vu, comm):
        riesgo = d * vu + comm
        if ct["riesgo_pct"] is not None and riesgo / cap * 100.0 > ct["riesgo_pct"] + 1e-12:
            return "saltadas_riesgo", None
        pd_, pt_ = pisos()
        if ct["proteger"] and (S["bal"] - riesgo <= pd_ or S["bal"] - riesgo <= pt_):
            return "saltadas_proteccion", None
        margen = min(S["bal"] - pd_, S["bal"] - pt_) - comm
        lim = max(margen, 0.0) / vu
        return "ok", (lim if lim < d else None)

    def aplicar_cuenta(pnl, j_out, lado):
        rodar_dia(j_out)
        S["bal"] += pnl
        S["pico"] = max(S["pico"], S["bal"])
        cs["peor_dia_usd"] = min(cs["peor_dia_usd"], S["bal"] - S["bal_dia"])
        cs["balance_min"] = min(cs["balance_min"], S["bal"])
        cs["balance_max"] = S["pico"]
        cs["balance_final"] = S["bal"]
        if pnl < 0:
            S["perd_j"][lado] = j_out
        pd_, pt_ = pisos()
        if S["bal"] <= pt_ + 1e-9:
            cs["quemada"], cs["quemada_en"] = True, j_out
        elif S["bal"] <= pd_ + 1e-9 and S["bloq"] != dkey[j_out]:
            S["bloq"] = dkey[j_out]
            cs["dias_bloqueados"] += 1

    def t_ent(i, kd):
        return PD.wr[i] + (PD.per if kd == "close" else 0)

    def cerrar(p, j_out, px, motivo, gap, kd_sal, k_sal, abierta=False):
        lado, d, ent = p["lado"], p["d"], p["entrada"]
        bruto = lado * (px - ent)
        vu = rd.rd_vu_lote * p["lotes"]
        t_in = t_ent(p["i"], kind)
        t_out = t_ent(j_out, kd_sal)
        nn, pond = _noches(PD, rd, t_in, t_out, lado)
        sw = p["lotes"] * (rd.rd_swap_largo if lado == 1 else rd.rd_swap_corto) * pond
        com = rd.rd_comision_lote * p["lotes"]
        pnl = (bruto - cfg.costo_extra) * vu - com + sw
        R = pnl / (d * vu)
        extra = 0.0
        if gap:
            extra = max(lado * (p["stop"] - px), 0.0) / d if p["stop"] is not None else 0.0
        filas.append({"i": p["i"], "señal": p["señal"], "lado": lado, "entrada": ent, "sl": p["sl"], "tp": p["tp"] if p["tp"] is not None else np.nan, "dist": d,
                      "res": "ABIERTA" if abierta else ("TP" if R > 0 else "SL"), "amb": False, "salida": j_out, "precio_salida": px,
                      "R": R, "R_sinswap": R - sw / (d * vu), "R_bruto": bruto / d, "motivo": motivo, "be": 0, "parcial": 0, "gap": bool(gap), "gap_extra_R": extra,
                      "lotes": p["lotes"], "swap_usd": sw, "noches": nn, "noches_pond": pond, "pnl_usd": pnl,
                      "dias": int(np.busday_count(lab[p["k0"]], lab[k_sal])) if k_sal >= 0 else 0, "ev": k_sal - p["k0"],
                      "k0": p["k0"], "k1": k_sal})
        if ct and not abierta:
            if motivo == "limite":
                cs["forzadas"] += 1
            aplicar_cuenta(pnl, j_out, lado)

    pos = None
    for k in range(K):
        Ek = int(E[k])
        # ---- apertura: el cierre de fin de semana se hace al cierre del dia k, antes de la apertura siguiente
        if pos is not None and kind == "open" and rd.rd_no_mantener and cruza[k]:
            fi = int(D["fin_i"][k])
            r = _stop_y_tp(PD, pos["scan"], fi, pos["lado"], pos["entrada"], pos["stop"], pos["tp"])
            if r:
                j, px, mot, gap = r
                cerrar(pos, j, px, "limite" if (mot in ("sl", "gap") and pos["es_lim"]) else mot, gap, "close", k)
            else:
                cerrar(pos, fi, c[fi] if pos["lado"] == 1 else c[fi] + sp[fi], "finde", False, "close", k)
            pos = None
        if Ek < 0:
            continue
        salio_aca = False
        # ---- gestion de la posicion abierta hasta la vela de ejecucion del dia k
        if pos is not None:
            solo_ap = kind == "open"
            r = _stop_y_tp(PD, pos["scan"], Ek, pos["lado"], pos["entrada"], pos["stop"], pos["tp"], solo_ap)
            if r:
                j, px, mot, gap = r
                cerrar(pos, j, px, "limite" if (mot in ("sl", "gap") and pos["es_lim"]) else mot, gap, "open" if (gap or (solo_ap and j == Ek)) else "close", k)
                pos, salio_aca = None, True
            else:
                dias = int(np.busday_count(lab[pos["k0"]], lab[k]))
                lado = pos["lado"]
                motivo = None
                if kind == "close" and rd.rd_no_mantener and cruza[k]:
                    motivo = "finde"
                elif dias >= rd.rd_dias_max:
                    motivo = "tiempo"
                elif sig["ex_l"][k] if lado == 1 else sig["ex_s"][k]:
                    motivo = "senal"
                if motivo is not None:
                    px = (o[Ek] if lado == 1 else o[Ek] + sp[Ek]) if kind == "open" else (c[Ek] if lado == 1 else c[Ek] + sp[Ek])
                    cerrar(pos, Ek, px, motivo, False, kind, k)
                    pos, salio_aca = None, True
        # ---- entrada
        if pos is not None or salio_aca:
            if pos is not None and (sig["ent_l"][k] or sig["ent_s"][k]):
                cont["ignoradas_posicion"] += 1
            continue
        if not (lo <= Ek < hi):
            continue
        lado = 1 if sig["ent_l"][k] else (-1 if sig["ent_s"][k] else 0)
        if lado == 0:
            continue
        cont["señales"] += 1
        if rd.rd_no_mantener and ((cruza[k] if kind == "close" else (k + 1 < K and cruza[k + 1])) or (kind == "open" and k + 1 >= K)):
            cont["saltadas_finde"] += 1
            continue
        if PD.noti is not None and PD.noti["ent"][Ek]:
            cont["saltadas_noticias"] += 1
            continue
        if ct:
            if cs["quemada"]:
                cont["saltadas_cuenta"] += 1
                continue
            rodar_dia(Ek)
            if S["bloq"] == dkey[Ek]:
                cs["saltadas_dia"] += 1
                continue
            if frena(lado, Ek):
                cs["saltadas_pausa"] += 1
                continue
        if kind == "open":
            entrada = o[Ek] + sp[Ek] if lado == 1 else o[Ek]
        else:
            entrada = c[Ek] + sp[Ek] if lado == 1 else c[Ek]
        d = rd.rd_sl_k * float(sig["atr"][k])
        if not d > 0:
            cont["saltadas_sl_invalido"] += 1
            continue
        if rd.rd_lote_modo == "riesgo":
            paso = cfg.lote_paso if cfg.lote_paso > 0 else 0.01
            lotes = np.floor(rd.rd_riesgo_usd / (d * rd.rd_vu_lote) / paso + 1e-9) * paso
            if lotes < max(cfg.lote_min, paso) - 1e-9:
                cont["saltadas_lote_min"] += 1
                continue
        else:
            lotes = float(rd.rd_lotes)
        vu = rd.rd_vu_lote * lotes
        lim = None
        if ct:
            motivo_p, lim = puerta(d, vu, rd.rd_comision_lote * lotes)
            if motivo_p != "ok":
                cs[motivo_p] += 1
                if motivo_p == "saltadas_proteccion":
                    cs["prot_n"] += 1
                    cs["prot_desde"] = Ek if cs["prot_desde"] is None else cs["prot_desde"]
                continue
        dist_stop = min(d, lim) if lim is not None else d
        sl = entrada - lado * d
        stop = entrada - lado * dist_stop
        tp = entrada + lado * rd.rd_tp_r * d if rd.rd_tp_r > 0 else None
        pos = {"lado": lado, "entrada": entrada, "sl": sl, "stop": stop, "tp": tp, "d": d, "k0": k, "i": Ek, "señal": int(D["dec_i"][k]),
               "lotes": lotes, "scan": Ek + (1 if kind == "close" else 0), "es_lim": lim is not None and lim < d}
        cont["tomadas"] += 1
    if pos is not None:                                        # abierta al terminar los datos
        j = n - 1
        r = _stop_y_tp(PD, pos["scan"], j, pos["lado"], pos["entrada"], pos["stop"], pos["tp"])
        if r:
            jj, px, mot, gap = r
            cerrar(pos, jj, px, "limite" if (mot in ("sl", "gap") and pos["es_lim"]) else mot, gap, "close", K - 1)
        else:
            cerrar(pos, j, c[j] if pos["lado"] == 1 else c[j] + sp[j], "fin_datos", False, "close", K - 1, abierta=True)
    cols = ["i", "señal", "lado", "entrada", "sl", "tp", "dist", "res", "amb", "salida", "precio_salida", "R", "R_sinswap", "R_bruto", "motivo", "be", "parcial",
            "gap", "gap_extra_R", "lotes", "swap_usd", "noches", "noches_pond", "pnl_usd", "dias", "ev", "k0", "k1"]
    tr = pd.DataFrame(filas, columns=cols)
    return tr, cont, (cs if ct else {})


# ------------------------------------------------------------------ azar
def _trade_simple(PD, rd, sig, E, kind, cruza, k0, lado, ev):
    """Una operacion al azar: mismo SL, mismas salidas por tiempo / fin de semana, sin señales. Devuelve R (precio, sin swap) o None."""
    o, c, sp = PD.o, PD.c, PD.sp
    D = PD.D
    K = len(D["C"])
    Ek = int(E[k0])
    entrada = (o[Ek] + sp[Ek] if lado == 1 else o[Ek]) if kind == "open" else (c[Ek] + sp[Ek] if lado == 1 else c[Ek])
    d = rd.rd_sl_k * float(sig["atr"][k0])
    if not d > 0:
        return None
    stop = entrada - lado * d
    tp = entrada + lado * rd.rd_tp_r * d if rd.rd_tp_r > 0 else None
    k1 = k0
    for kk in range(k0 + 1, min(k0 + ev, K - 1) + 1):
        k1 = kk
        if int(E[kk]) < 0:
            return None
        if rd.rd_no_mantener and cruza[kk]:
            break
    Ex = int(E[k1])
    if k1 == k0 or Ex < 0:
        return None
    a = Ek + (1 if kind == "close" else 0)
    r = _stop_y_tp(PD, a, Ex, lado, entrada, stop, tp, kind == "open")
    if r:
        px = r[1]
    else:
        px = (o[Ex] if lado == 1 else o[Ex] + sp[Ex]) if kind == "open" else (c[Ex] if lado == 1 else c[Ex] + sp[Ex])
    return (lado * (px - entrada)) / d - 0.0


def azar_rd(PD, cfg, rd, sig, lo, hi, trades, veces, rng):
    """Expectativa en R (sin swap) de entradas al azar en dias validos que pasan el filtro de tendencia, con la MISMA distribucion de dias de
    permanencia y el mismo SL. Devuelve un array con la expectativa de cada repeticion."""
    if not len(trades):
        return np.array([])
    D = PD.D
    K = len(D["C"])
    E, kind = _ejecucion(PD, rd)
    sem = D["sem"]
    cruza = np.zeros(K, dtype=bool)
    cruza[:-1] = sem[1:] != sem[:-1]
    lados = trades["lado"].to_numpy()
    ev = trades["ev"].to_numpy()
    ev = np.where(ev < 1, 1, ev)
    ok_l, ok_s = sig["listo"] & sig["trend_l"], sig["listo"] & sig["trend_s"]
    cand = []
    for k in range(K):
        Ek = int(E[k])
        if Ek < lo or Ek >= hi or Ek < 0:
            continue
        if rd.rd_no_mantener and ((cruza[k] if kind == "close" else (k + 1 < K and cruza[k + 1])) or (kind == "open" and k + 1 >= K)):
            continue
        cand.append(k)
    cand = np.asarray(cand, dtype=np.int64)
    nt = len(trades)
    if len(cand) < nt:
        return np.array([])
    out = []
    for _ in range(veces):
        ocupado = np.zeros(K + 12, dtype=bool)
        rs = []
        for k0 in rng.permutation(cand):
            if len(rs) >= nt:
                break
            m = int(rng.integers(0, nt))
            lado, e = int(lados[m]), int(ev[m])
            if not (ok_l[k0] if lado == 1 else ok_s[k0]) or ocupado[k0:k0 + e + 1].any():
                continue
            r = _trade_simple(PD, rd, sig, E, kind, cruza, int(k0), lado, e)
            if r is None:
                continue
            ocupado[k0:k0 + e + 1] = True
            rs.append(r - cfg.costo_extra / (rd.rd_sl_k * float(sig["atr"][k0])))
        if len(rs) >= max(5, nt // 2):
            out.append(float(np.mean(rs)))
    return np.asarray(out)


# ------------------------------------------------------------------ metricas
def rr_equilibrio(tr: pd.DataFrame) -> float:
    if not len(tr):
        return 1.0
    g, p = tr.loc[tr["res"] == "TP", "R"], tr.loc[tr["res"] == "SL", "R"]
    if len(g) and len(p) and g.mean() > 0 and p.mean() < 0:
        return float(g.mean() / -p.mean())
    return 1.0


def resumen_rd(tr: pd.DataFrame) -> dict:
    import metrics as met
    return met.resumen(tr, rr_equilibrio(tr))


def metricas_propias(tr: pd.DataFrame, PD, lo: int = 0, hi: Optional[int] = None) -> dict:
    """Dias promedio abierta, % del tiempo con posicion, noches, swap, gaps y cierres por motivo."""
    hi = len(PD.c) if hi is None else hi
    cerr = tr[tr["res"] != "ABIERTA"] if len(tr) else tr
    m = {"operaciones": int(len(cerr))}
    if not len(cerr):
        return {**m, "dias_prom": np.nan, "pct_tiempo": 0.0, "noches": 0, "swap_total": 0.0, "swap_por_op": np.nan, "gap_n": 0, "gap_extra_R": 0.0,
                "gap_extra_usd": 0.0, "por_motivo": {}}
    abiertas = (cerr["salida"] - cerr["i"]).clip(lower=0).sum()
    gap = cerr[cerr["gap"]]
    usd_gap = float((gap["gap_extra_R"] * gap["dist"] * gap["lotes"]).sum()) if len(gap) else 0.0
    return {**m, "dias_prom": float(cerr["dias"].mean()), "pct_tiempo": float(100 * abiertas / max(hi - lo, 1)),
            "noches": int(cerr["noches"].sum()), "swap_total": float(cerr["swap_usd"].sum()), "swap_por_op": float(cerr["swap_usd"].mean()),
            "gap_n": int(len(gap)), "gap_extra_R": float(gap["gap_extra_R"].sum()) if len(gap) else 0.0, "gap_extra_usd": usd_gap,
            "por_motivo": {k: int(v) for k, v in cerr["motivo"].value_counts().items()}}


def tramos(PD, oos_pct: float = 0.3):
    n = len(PD.c)
    corte = int(n * (1 - oos_pct))
    return [("Todo", 0, n), ("In-sample", 0, corte), ("Out-of-sample", corte, n)]


def evaluar_rd(df, cfg, rd: ConfigRD, oos_pct: float = 0.3, azar_veces: int = 100, semilla: int = 42, contador=None) -> dict:
    """Corre la estrategia: tramos Todo / In-sample / Out-of-sample, azar, resultados por año y metricas propias."""
    prueba = contador.sumar() if contador else None
    PD = preparar_rd(df, cfg, rd)
    sig = indicadores(PD.D, rd)
    rng = np.random.default_rng(semilla)
    filas, res_todo, propias = [], None, {}
    for nombre, lo, hi in tramos(PD, oos_pct):
        tr, cont, cuenta = simular_rd(PD, cfg, rd, lo, hi, sig)
        if nombre == "Todo":
            res_todo = (tr, cont, cuenta)
        s = resumen_rd(tr)
        base = azar_rd(PD, cfg, rd, sig, lo, hi, tr[tr["res"] != "ABIERTA"], azar_veces, rng) if azar_veces else np.array([])
        cerr = tr[tr["res"] != "ABIERTA"]
        real_sw = float(cerr["R_sinswap"].mean()) if len(cerr) else np.nan
        s["exp_R_sinswap"] = real_sw
        s["azar_exp_R"] = float(base.mean()) if len(base) else np.nan
        s["mejor_que_%azar"] = 100 * float((base < real_sw).mean()) if len(base) and not np.isnan(real_sw) else np.nan
        s["cruces"], s["tomados"], s["ignoradas"] = cont["señales"], cont["tomadas"], cont["ignoradas_posicion"]
        s["descartes"] = {k: v for k, v in cont.items() if k.startswith("saltadas") and v}
        s["pb"] = {}
        filas.append({"tramo": nombre, **s})
        propias[nombre] = metricas_propias(tr, PD, lo, hi)
    tabla = pd.DataFrame(filas).set_index("tramo")
    tr, cont, cuenta = res_todo
    tr = tr.copy()
    por_anio = pd.DataFrame()
    if len(tr):
        tr["fecha_entrada"] = PD.indice[tr["i"].to_numpy()]
        tr["fecha_salida"] = PD.indice[tr["salida"].to_numpy()]
        tr["anio"] = tr["fecha_entrada"].dt.year
        por_anio = pd.DataFrame([{"año": y, "resueltas": int(g["res"].isin(["TP", "SL"]).sum()), "TP": int((g["res"] == "TP").sum()), "SL": int((g["res"] == "SL").sum()),
                                  "operaciones": len(g), "WR_resultado": float(100 * (g["R"] > 0).mean()), "exp_R": float(g["R"].mean()),
                                  "R_total": float(g["R"].sum())} for y, g in tr[tr["res"] != "ABIERTA"].groupby("anio")]).set_index("año") if (tr["res"] != "ABIERTA").any() else pd.DataFrame()
    avisos = list(PD.avisos)
    for nombre, f in tabla.iterrows():
        if f["resueltas"] < 100:
            avisos.append(f"{nombre}: solo {int(f['resueltas'])} operaciones resueltas; muestra débil (el veredicto suele quedar «no concluyente»).")
    if cfg.spread == "vela" and rd.rd_swap_largo == 0 and rd.rd_swap_corto == 0:
        avisos.append("El swap está en 0: cargá el swap del broker (US$ por lote por noche) o el resultado de operaciones de varios días queda sobreestimado.")
    if prueba and prueba >= 20:
        avisos.append(f"Prueba n.º {prueba}: con tantas pruebas, un resultado bueno puede ser azar.")
    from types import SimpleNamespace
    ceros = float(100 * np.mean(df["Spread"].to_numpy(float) <= 0)) if "Spread" in df else 100.0
    P = SimpleNamespace(dist=rd.rd_sl_k * sig["atr"][sig["listo"]], sp=PD.sp, spread_ceros_pct=ceros, indice=PD.indice, c=PD.c)   # lo que mira el veredicto
    return {"tabla": tabla, "trades": tr, "por_anio": por_anio, "avisos": avisos, "prueba": prueba, "PD": PD, "P": P, "sig": sig,
            "descartes": {k: v for k, v in cont.items() if k.startswith("saltadas") and v}, "contadores": cont, "cuenta": cuenta,
            "propias": propias, "embudo": PD.embudo, "corte": tramos(PD, oos_pct)[2][1]}


# ------------------------------------------------------------------ grilla de robustez
def _valores_umbral(rd: ConfigRD):
    if rd.rd_setup == "rsi":
        v = [rd.rd_rsi_umbral - 2, rd.rd_rsi_umbral, rd.rd_rsi_umbral + 2]
        return "rd_rsi_umbral", [max(x, 1.0) for x in v]
    if rd.rd_setup == "ibs":
        v = [rd.rd_ibs_umbral - 0.05, rd.rd_ibs_umbral, rd.rd_ibs_umbral + 0.05]
        return "rd_ibs_umbral", [min(max(round(x, 3), 0.02), 0.98) for x in v]
    v = [rd.rd_k_bajistas - 1, rd.rd_k_bajistas, rd.rd_k_bajistas + 1]
    return "rd_k_bajistas", [max(int(x), 1) for x in v]


EJES = (("umbral", None), ("sma_tend", (100, 150, 200)), ("sma_salida", (3, 5, 10)), ("sl_k", (1.5, 2.0, 3.0)))


def grilla_rd(df, cfg, rd: ConfigRD, oos_pct: float = 0.3, contador=None, min_ops: int = 30, progreso=None) -> pd.DataFrame:
    """Corre las 81 combinaciones (umbral del setup ±2 pasos × SMA de tendencia 100/150/200 × SMA de salida 3/5/10 × k del SL 1,5/2/3) y marca las
    ZONAS ESTABLES: una celda es estable si gana in-sample y out-of-sample y la mayoria de sus vecinas (un paso en un eje) tambien. Cada combinacion
    cuenta como una prueba en el contador de sobreajuste. Sin reglas de cuenta (R normalizado) y con el mismo lote; IS / OOS por vela de entrada."""
    PD = preparar_rd(df, cfg, rd)
    cfg2 = replace(cfg, reglas_activas=False)
    campo_u, vals_u = _valores_umbral(rd)
    corte = int(len(PD.c) * (1 - oos_pct))
    ejes_v = [vals_u, EJES[1][1], EJES[2][1], EJES[3][1]]
    filas = []
    combos = list(itertools.product(*[range(3)] * 4))
    for q, (a, b, cc, dd) in enumerate(combos):
        rd2 = replace(rd, **{campo_u: ejes_v[0][a], "rd_sma_tend": ejes_v[1][b], "rd_sma_salida": ejes_v[2][cc], "rd_sl_k": ejes_v[3][dd],
                             "rd_salida_sma": True if not rd.rd_salida_rsi else rd.rd_salida_sma})
        if contador:
            contador.sumar()
        try:
            tr, _cont, _ = simular_rd(PD, cfg2, rd2)
        except ValueError:
            tr = pd.DataFrame(columns=["i", "R", "res"])
        cerr = tr[tr["res"] != "ABIERTA"] if len(tr) else tr
        is_, os_ = (cerr[cerr["i"] < corte], cerr[cerr["i"] >= corte]) if len(cerr) else (cerr, cerr)
        eq = cerr["R"].cumsum().to_numpy() if len(cerr) else np.array([0.0])
        dd_ = float((np.maximum.accumulate(np.r_[0.0, eq]) - np.r_[0.0, eq]).max())
        neg = 0
        if len(cerr):
            anio = PD.indice[cerr["i"].to_numpy()].year
            neg = int((cerr.groupby(anio)["R"].sum() < 0).sum())
        filas.append({"a": a, "b": b, "c": cc, "d": dd, "umbral": ejes_v[0][a], "sma_tend": ejes_v[1][b], "sma_salida": ejes_v[2][cc], "sl_k": ejes_v[3][dd],
                      "operaciones": int(len(cerr)), "exp_R_IS": float(is_["R"].mean()) if len(is_) else np.nan,
                      "exp_R_OOS": float(os_["R"].mean()) if len(os_) else np.nan, "ops_OOS": int(len(os_)), "maxDD_R": dd_, "años_negativos": neg})
        if progreso:
            progreso((q + 1) / len(combos))
    T = pd.DataFrame(filas)
    bueno = ((T["operaciones"] >= min_ops) & (T["exp_R_IS"] > 0) & (T["exp_R_OOS"] > 0)).to_numpy()
    idx = {(int(r.a), int(r.b), int(r.c), int(r.d)): i for i, r in enumerate(T.itertuples())}
    vec_ok, estable = np.zeros(len(T)), np.zeros(len(T), dtype=bool)
    for (a, b, cc, dd), i in idx.items():
        vec = []
        for eje in range(4):
            for dlt in (-1, 1):
                q = [a, b, cc, dd]
                q[eje] += dlt
                if tuple(q) in idx:
                    vec.append(idx[tuple(q)])
        frac = float(np.mean([bueno[j] for j in vec])) if vec else 0.0
        vec_ok[i] = frac
        estable[i] = bool(bueno[i] and frac >= 0.6)
    T["vecinas_ok_%"] = 100 * vec_ok
    T["estable"] = estable
    return T.drop(columns=["a", "b", "c", "d"])


# ------------------------------------------------------------------ datos de demostracion
def sintetico_rd(n_dias: int = 1500, seed: int = 1, drift: float = 0.0005, vol: float = 0.011, sp: float = 0.8, base: float = 15000.0) -> pd.DataFrame:
    """M5 sintetico de un indice de EEUU (09:30-16:00 de NY) en hora de servidor GMT+2 con horario de verano de EEUU (NY + 7 h). Solo para probar la pantalla."""
    rng = np.random.default_rng(seed)
    idx, O, H, L, C = [], [], [], [], []
    px = base
    for d in pd.bdate_range("2019-01-02", periods=n_dias):
        px *= 1 + rng.normal(0, vol * 0.3)
        r = rng.normal(drift / 78, vol / np.sqrt(78), 78)
        cl = px * np.cumprod(1 + r)
        op = np.r_[px, cl[:-1]]
        hi = np.maximum(op, cl) * (1 + np.abs(rng.normal(0, 0.0004, 78)))
        lo = np.minimum(op, cl) * (1 - np.abs(rng.normal(0, 0.0004, 78)))
        idx += list(pd.date_range(d + pd.Timedelta(hours=9, minutes=30), periods=78, freq="5min")); O += list(op); H += list(hi); L += list(lo); C += list(cl)
        px = cl[-1]
    return pd.DataFrame({"Open": O, "High": H, "Low": L, "Close": C, "Volume": 1, "Spread": sp}, index=pd.DatetimeIndex(idx) + pd.Timedelta(hours=7))
