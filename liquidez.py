"""Estrategia de toma de liquidez (liquidity sweep) en la apertura de la sesion de una bolsa.

Niveles: maximo y minimo del RANGO PREVIO (desde el cierre del contado anterior hasta la apertura) y/o del DIA ANTERIOR (sesion de contado completa).
Barrida: dentro de los primeros `liq_ventana_min` minutos tras la apertura, el precio supera un nivel (maximo de la mecha antes de volver)
entre `liq_barrida_min_atr` y `liq_barrida_max_atr` ATR diarios; si se pasa mas es una ruptura y se descarta. Dentro de `liq_velas_retorno` velas
(contadas desde la primera que supera el nivel) tiene que haber una vela que CIERRE de vuelta adentro: se entra a su cierre, en contra de la barrida
(barrida del maximo -> venta; del minimo -> compra).
SL: mas alla del extremo de la mecha + `liq_sl_margen_atr` ATR diarios. TP: extremo opuesto, mitad del rango o RR fijo (con tope `liq_rr_max`);
se descarta si el RR queda por debajo de `liq_rr_min`. Cierre forzado a la hora local indicada. Maximo de operaciones por dia.

Todos los horarios son hora LOCAL de la bolsa (zona `liq_tz`): del servidor a UTC (desfase + horario de verano de EEUU) y de ahi a la zona de la bolsa.
Sin mirar el futuro: el ATR diario sale solo de sesiones de contado ya cerradas, el rango previo existe recien cuando termina su ventana y los niveles
del dia anterior salen de su sesion de contado completa. Los dias incompletos (feriados, huecos) se saltan y se cuentan aparte.
Una vela que toca el SL y el TP a la vez cuenta como SL (lo resuelve el motor y queda marcada como ambigua).

Este modulo NO simula: genera las señales (como "cruces" del motor), la distancia del SL y del TP de cada una y las mascaras de horario.
La simulacion es la del motor (engine.simular). Se activa con Config.liquidez = ConfigLiq(...); con None, el motor es el de siempre.
"""
from dataclasses import dataclass, replace
from typing import Optional

import numpy as np
import pandas as pd

import noticias as noti_
import sessions as ses

NIVELES = ("rango_previo", "dia_anterior", "ambos")
OBJETIVOS = ("extremo_opuesto", "mitad_rango", "rr")
CONFIRMACIONES = ("cierre",)           # "estructura" (cambio de estructura en velas menores) queda para mas adelante: necesitaria liq_swing_velas
MOT_DIA = ("tamano",)


def hhmm(minutos: int) -> str:
    return f"{int(minutos) // 60:02d}:{int(minutos) % 60:02d}"


# Presets por mercado (minutos desde la medianoche, hora local de la bolsa). El resto de los parametros arranca igual en todos.
PRESETS = {
    "nq":     {"nombre": "Nasdaq 100 (NY)", "liq_tz": "America/New_York", "liq_apertura": 9 * 60 + 30, "liq_rango_desde": 16 * 60,
               "liq_cierre_contado": 16 * 60, "liq_cierre_forzado": 15 * 60 + 55},
    "dax":    {"nombre": "DAX / GER40",     "liq_tz": "Europe/Berlin",    "liq_apertura": 9 * 60,      "liq_rango_desde": 17 * 60 + 30,
               "liq_cierre_contado": 17 * 60 + 30, "liq_cierre_forzado": 17 * 60 + 25},
    "nikkei": {"nombre": "Nikkei / JP225",  "liq_tz": "Asia/Tokyo",       "liq_apertura": 9 * 60,      "liq_rango_desde": 15 * 60 + 30,
               "liq_cierre_contado": 15 * 60 + 30, "liq_cierre_forzado": 15 * 60 + 25},
}


@dataclass
class ConfigLiq:
    liq_activo: bool = True
    liq_tz: str = "America/New_York"          # zona horaria de la bolsa
    liq_apertura: int = 9 * 60 + 30           # apertura del contado (hora local)
    liq_rango_desde: int = 16 * 60            # donde empieza el rango previo (hora local; del dia habil anterior si es >= la apertura)
    liq_cierre_contado: int = 16 * 60         # cierre del contado (define la sesion del dia anterior y el ATR diario)
    liq_niveles: str = "rango_previo"         # "rango_previo" | "dia_anterior" | "ambos"
    liq_rango_min_atr: float = 0.0            # tamaño del rango del nivel, en ATR diarios (0 y 0 = sin filtro de tamaño)
    liq_rango_max_atr: float = 0.0
    liq_ventana_min: int = 60                 # minutos desde la apertura en los que puede empezar una barrida
    liq_barrida_min_atr: float = 0.03
    liq_barrida_max_atr: float = 0.30
    liq_velas_retorno: int = 3                # velas (desde la primera que supera el nivel) para volver a cerrar adentro
    liq_confirmacion: str = "cierre"
    liq_sl_margen_atr: float = 0.02
    liq_objetivo: str = "extremo_opuesto"     # "extremo_opuesto" | "mitad_rango" | "rr"
    liq_rr: float = 2.0                       # con objetivo "rr"
    liq_rr_min: float = 1.5                   # se descarta la operacion si su RR queda por debajo
    liq_rr_max: float = 0.0                   # tope del RR (0 = sin tope); evita objetivos lejanisimos con el extremo opuesto
    liq_cierre_forzado: int = 15 * 60 + 55    # cierre a mercado (hora local)
    liq_max_ops_dia: int = 1
    liq_atr_periodo: int = 14

    @classmethod
    def preset(cls, clave: str, **cambios) -> "ConfigLiq":
        p = {k: v for k, v in PRESETS[clave].items() if k != "nombre"}
        return cls(**{**p, **cambios})

    def validar(self, cfg) -> None:
        try:
            import zoneinfo
            zoneinfo.ZoneInfo(self.liq_tz)
        except Exception:
            raise ValueError(f"Liquidez: la zona horaria '{self.liq_tz}' no existe.")
        for k in ("liq_apertura", "liq_rango_desde", "liq_cierre_contado", "liq_cierre_forzado"):
            if not 0 <= getattr(self, k) < 24 * 60:
                raise ValueError("Liquidez: los horarios tienen que estar entre 00:00 y 23:59.")
        if not self.liq_apertura < self.liq_cierre_contado:
            raise ValueError("Liquidez: el cierre del contado tiene que ser posterior a la apertura.")
        if not self.liq_apertura < self.liq_cierre_forzado <= self.liq_cierre_contado:
            raise ValueError("Liquidez: el cierre forzado tiene que estar entre la apertura y el cierre del contado.")
        if self.liq_niveles not in NIVELES:
            raise ValueError("Liquidez: los niveles tienen que ser 'rango_previo', 'dia_anterior' o 'ambos'.")
        if self.liq_objetivo not in OBJETIVOS:
            raise ValueError("Liquidez: el objetivo tiene que ser 'extremo_opuesto', 'mitad_rango' o 'rr'.")
        if self.liq_confirmacion not in CONFIRMACIONES:
            raise ValueError("Liquidez: por ahora la confirmacion es solo 'cierre' (la de estructura todavia no esta).")
        if self.liq_ventana_min < 1:
            raise ValueError("Liquidez: la ventana tras la apertura tiene que durar al menos 1 minuto.")
        if not (self.liq_barrida_min_atr >= 0 and self.liq_barrida_max_atr > self.liq_barrida_min_atr):
            raise ValueError("Liquidez: la barrida minima (0 o mas) tiene que ser menor que la maxima.")
        if self.liq_velas_retorno < 1:
            raise ValueError("Liquidez: las velas para volver adentro tienen que ser al menos 1.")
        if self.liq_sl_margen_atr < 0:
            raise ValueError("Liquidez: el margen del SL no puede ser negativo.")
        if self.liq_objetivo == "rr" and not self.liq_rr > 0:
            raise ValueError("Liquidez: el RR del objetivo tiene que ser mayor que 0.")
        if self.liq_rr_min < 0 or self.liq_rr_max < 0 or (self.liq_rr_max and self.liq_rr_max < self.liq_rr_min):
            raise ValueError("Liquidez: el RR maximo (0 = sin tope) no puede ser menor que el RR minimo.")
        if self.liq_objetivo == "rr" and self.liq_rr < self.liq_rr_min:
            raise ValueError("Liquidez: el RR del objetivo es menor que el RR minimo: se descartaria todo.")
        if self.liq_rango_min_atr < 0 or (self.liq_rango_max_atr and self.liq_rango_max_atr <= self.liq_rango_min_atr):
            raise ValueError("Liquidez: el rango maximo en ATR (0 = sin filtro) tiene que ser mayor que el minimo.")
        if self.liq_max_ops_dia < 1:
            raise ValueError("Liquidez: al menos 1 operacion por dia.")
        if self.liq_atr_periodo < 1:
            raise ValueError("Liquidez: el periodo del ATR diario tiene que ser al menos 1.")
        if cfg.servidor_offset_horas is None:
            raise ValueError("Liquidez: hace falta el desfase horario del servidor (servidor_offset_horas) para ubicar la apertura de la bolsa.")
        if cfg.pullback_activo or cfg.reentrada_activa or cfg.salida_modo != "rr" or cfg.sl_modo == "ema":
            raise ValueError("Liquidez: no se combina con pullback, reentrada, salida por cruce ni SL anclado a una media.")


def _barrida(lado_alto, nivel, ini, fin_max, h, l, c, cierre, forzado, atr_d, lq, ventana_fin_i):
    """Busca la primera barrida valida de un nivel. lado_alto: el nivel es un maximo (se barre hacia arriba, entrada en venta).
    Devuelve (evento, j_conf, extremo): evento 'valida' | 'larga' | 'sin_retorno' | 'corta' | 'hora' | None (nunca lo supero)."""
    b, ext, res = None, None, []
    j = ini
    while j <= fin_max:
        if b is None:
            if j > ventana_fin_i:
                break
            if (h[j] > nivel) if lado_alto else (l[j] < nivel):
                b, ext = j, (h[j] if lado_alto else l[j])
            else:
                j += 1
                continue
        else:
            ext = max(ext, h[j]) if lado_alto else min(ext, l[j])
        exceso = (ext - nivel) if lado_alto else (nivel - ext)
        if exceso > lq.liq_barrida_max_atr * atr_d:
            res.append(("larga", j, ext))                 # se paso del maximo: es una ruptura, no una barrida
            return res
        adentro = (c[j] <= nivel) if lado_alto else (c[j] >= nivel)
        if adentro:
            if exceso >= lq.liq_barrida_min_atr * atr_d:
                if cierre[j] >= lq.liq_cierre_forzado:
                    res.append(("hora", j, ext))
                else:
                    res.append(("valida", j, ext))
                return res
            res.append(("corta", j, ext))                 # volvio, pero no llego a la barrida minima: no cuenta; el nivel sigue vivo
            b = None
        elif j - b + 1 >= lq.liq_velas_retorno:
            res.append(("sin_retorno", j, ext))
            return res
        j += 1
    return res


def senales(df, cfg, lq: ConfigLiq, sp, atr) -> dict:
    """Arma las señales de toma de liquidez. Devuelve un dict:
      sube / baja: vela de confirmacion (compra tras barrer un minimo / venta tras barrer un maximo)
      dist / tp_dist: distancia del SL y del TP de esa señal (precio, desde el precio de entrada), nan en el resto
      pre: motivo de descarte ('rr', 'hora') o None;  hcierre: vela del cierre forzado;  grupo: id del dia
      info: {i: datos de la operacion (nivel, mecha, tamaño del rango...)};  dias: tabla por dia con el embudo"""
    lq.validar(cfg)
    n = len(df)
    h, l, c = (df[k].to_numpy(float) for k in ("High", "Low", "Close"))
    utc = ses.servidor_a_utc(df.index, cfg.servidor_offset_horas, cfg.servidor_dst_eeuu)
    loc = pd.DatetimeIndex(utc).tz_localize("UTC").tz_convert(lq.liq_tz)
    m = (loc.hour.to_numpy() * 60 + loc.minute.to_numpy()).astype(np.int64)
    fecha = (loc.year.to_numpy() * 10000 + loc.month.to_numpy() * 100 + loc.day.to_numpy()).astype(np.int64)
    wd = loc.weekday.to_numpy()
    per_s = noti_.periodo_seg(df.index)
    if per_s % 60 or per_s < 60:
        raise ValueError("Liquidez: las velas tienen que ser de un numero entero de minutos.")
    per = per_s // 60
    if per > lq.liq_ventana_min:
        raise ValueError(f"Liquidez: la ventana de {lq.liq_ventana_min} minutos es menor que la vela de {per} minutos.")
    cierre = m + per                                   # minuto (hora local) en que cierra cada vela
    esperadas = (lq.liq_cierre_contado - lq.liq_apertura) // per
    bloques = []                                       # dias habiles con velas: (a, b)
    inicios = np.r_[0, np.flatnonzero(np.diff(fecha) != 0) + 1, n]
    for k in range(len(inicios) - 1):
        a, b = int(inicios[k]), int(inicios[k + 1])
        if wd[a] < 5:
            bloques.append((a, b))

    sube, baja = np.zeros(n, dtype=bool), np.zeros(n, dtype=bool)
    dist, tpd = np.full(n, np.nan), np.full(n, np.nan)
    pre = np.full(n, None, dtype=object)
    hcierre = np.zeros(n, dtype=bool)
    grupo = np.full(n, -1, dtype=np.int64)
    ventana = np.zeros(n, dtype=bool)                  # velas donde puede caer una confirmacion (para el azar)
    info, filas = {}, []
    ses_prev = []                                      # sesiones de contado completas anteriores: (H, L, C, indice de bloque)
    trs = []
    gid = 0
    nuevo = lambda: {"tamano": 0, "larga": 0, "sin_retorno": 0, "corta": 0, "hora": 0, "rr": 0, "validas": 0}
    for bi, (a, b) in enumerate(bloques):
        mm = m[a:b]
        fila = {"fecha": int(fecha[a]), "i0": a, "estado": "ok", "gid": -1, "tam_atr": np.nan, **nuevo()}
        # --- sesion de contado de este dia (se usa para el ATR y los niveles de los dias siguientes, nunca para hoy)
        en_ses = (mm >= lq.liq_apertura) & (mm < lq.liq_cierre_contado)
        completa = int(en_ses.sum()) == esperadas and bool(en_ses.any()) and mm[en_ses][0] == lq.liq_apertura
        i_open = a + int(np.flatnonzero(mm == lq.liq_apertura)[0]) if (mm == lq.liq_apertura).any() else None
        # hcierre: ultima vela que cierra a la hora forzada o antes
        cand = np.flatnonzero((mm >= lq.liq_apertura) & (cierre[a:b] <= lq.liq_cierre_forzado))
        if len(cand):
            hcierre[a + int(cand[-1])] = True
        ses_hoy = None
        if completa:
            ix = a + np.flatnonzero(en_ses)
            ses_hoy = (float(h[ix].max()), float(l[ix].min()), float(c[ix[-1]]))
        # --- estado del dia
        atr_d = np.nan
        if len(trs) >= lq.liq_atr_periodo:
            atr_d = float(np.mean(trs[-lq.liq_atr_periodo:]))
        prev = ses_prev[-1] if ses_prev else None
        i_ini = None
        if bi > 0:                                      # rango previo: desde liq_rango_desde del dia habil anterior (o del mismo dia si es antes de la apertura)
            pa, pb_ = bloques[bi - 1]
            if lq.liq_rango_desde >= lq.liq_apertura:
                k_ = np.flatnonzero(m[pa:pb_] >= lq.liq_rango_desde)
                i_ini = pa + int(k_[0]) if len(k_) else None
        if lq.liq_rango_desde < lq.liq_apertura:
            k_ = np.flatnonzero(mm >= lq.liq_rango_desde)
            i_ini = a + int(k_[0]) if len(k_) else None
        niveles = []
        if i_open is None:
            fila["estado"] = "sin_apertura"             # feriado o hueco: no hay vela de apertura
        elif atr_d != atr_d:
            fila["estado"] = "sin_historial"
        else:
            pidx = None
            if lq.liq_niveles in ("rango_previo", "ambos") and i_ini is not None and i_ini < i_open:
                pidx = (float(h[i_ini:i_open].max()), float(l[i_ini:i_open].min()))
                niveles.append(("rango_previo", pidx[0], pidx[1]))
            if lq.liq_niveles in ("dia_anterior", "ambos") and prev is not None and prev[3] == bi - 1:
                niveles.append(("dia_anterior", prev[0], prev[1]))
            if not niveles:
                fila["estado"] = "sin_previo"           # sin rango previo / sin sesion anterior completa
        fila["atr"] = atr_d
        if fila["estado"] == "ok":
            fin_ses = a + int(np.flatnonzero(cierre[a:b] <= lq.liq_cierre_forzado)[-1]) if (cierre[a:b] <= lq.liq_cierre_forzado).any() else i_open
            ven_fin_i = a + int(np.flatnonzero(mm < lq.liq_apertura + lq.liq_ventana_min)[-1]) if (mm < lq.liq_apertura + lq.liq_ventana_min).any() else i_open
            ven_fin_i = min(ven_fin_i, fin_ses)
            jmax = min(fin_ses, ven_fin_i + lq.liq_velas_retorno)
            vi = np.arange(i_open, fin_ses + 1)
            grupo[vi] = gid
            fila["gid"] = gid
            gid += 1
            ventana[i_open:jmax + 1] = True
            cands = []
            for orden, (tipo, nh, nl) in enumerate(niveles):
                tam_atr = (nh - nl) / atr_d
                if tipo == "rango_previo":
                    fila["tam_atr"] = tam_atr
                if (lq.liq_rango_min_atr and tam_atr < lq.liq_rango_min_atr) or (lq.liq_rango_max_atr and tam_atr > lq.liq_rango_max_atr):
                    fila["tamano"] += 1
                    continue
                for alto, nivel in ((True, nh), (False, nl)):
                    for ev, j, ext in _barrida(alto, nivel, i_open, jmax, h, l, c, cierre, lq.liq_cierre_forzado, atr_d, lq, ven_fin_i):
                        if ev == "valida":
                            cands.append((j, orden, tipo, alto, nivel, ext, nh, nl, tam_atr))
                        else:
                            fila[ev] += 1
            cands.sort(key=lambda x: (x[0], x[1], not x[3]))
            for (j, orden, tipo, alto, nivel, ext, nh, nl, tam_atr) in cands:
                fila["validas"] += 1
                margen = lq.liq_sl_margen_atr * atr_d
                if alto:                                 # barrio el maximo: venta (entra al bid = cierre)
                    ent, sl_px = c[j], ext + margen
                    d = sl_px - ent
                    obj = nl if lq.liq_objetivo == "extremo_opuesto" else (nh + nl) / 2.0
                    t_d = ent - obj
                else:                                    # barrio el minimo: compra (entra al ask)
                    ent, sl_px = c[j] + sp[j], ext - margen
                    d = ent - sl_px
                    obj = nh if lq.liq_objetivo == "extremo_opuesto" else (nh + nl) / 2.0
                    t_d = obj - ent
                if lq.liq_objetivo == "rr":
                    t_d = d * lq.liq_rr
                if not d > 0:
                    continue
                rr_ = t_d / d
                if lq.liq_rr_max and rr_ > lq.liq_rr_max:
                    t_d, rr_ = d * lq.liq_rr_max, lq.liq_rr_max
                ya = sube[j] or baja[j]
                if not (rr_ >= lq.liq_rr_min and t_d > 0):
                    fila["rr"] += 1
                    if not ya:                           # queda anotada como cruce descartado (embudo)
                        (baja if alto else sube)[j] = True
                        dist[j], tpd[j], pre[j] = d, np.nan, "rr"
                    continue
                if ya and pre[j] is None:
                    continue                             # ya hay una señal valida en esa vela (niveles que coinciden): vale la primera
                (baja if alto else sube)[j] = True
                (sube if alto else baja)[j] = False
                dist[j], tpd[j], pre[j] = d, t_d, None
                info[j] = {"nivel_tipo": tipo, "nivel_lado": "maximo" if alto else "minimo", "nivel_precio": float(nivel), "extremo_mecha": float(ext),
                           "rango_atr": float(tam_atr), "min_apertura": int(m[j] + per - lq.liq_apertura), "rr_objetivo": float(rr_)}
        filas.append(fila)
        # --- al final del dia: esta sesion pasa a ser historia
        if ses_hoy is not None:
            pc = ses_prev[-1][2] if ses_prev else None
            tr = ses_hoy[0] - ses_hoy[1] if pc is None else max(ses_hoy[0] - ses_hoy[1], abs(ses_hoy[0] - pc), abs(ses_hoy[1] - pc))
            if pc is not None:
                trs.append(tr)
            ses_prev.append((ses_hoy[0], ses_hoy[1], ses_hoy[2], bi))
    dias = pd.DataFrame(filas)
    ok = dias[dias["gid"] >= 0] if len(dias) else dias
    return {"sube": sube, "baja": baja, "dist": dist, "tp_dist": tpd, "pre": pre, "hcierre": hcierre, "grupo": grupo, "ventana": ventana,
            "info": info, "dias": dias, "per": per, "n_grupos": gid,
            "grupo_de_dia": {int(a_): int(g) for a_, g in zip(ok["i0"], ok["gid"])}}


def columnas_trades(P, trades: pd.DataFrame) -> pd.DataFrame:
    """Agrega a las operaciones las columnas propias de la estrategia (nivel barrido, mecha, rango en ATR, minutos, RR, motivo de salida)."""
    if not len(trades):
        return trades
    info = P.liq["info"]
    sal = {"tp": "tp", "sl": "sl", "be": "be", "hora": "cierre_forzado"}
    t = trades.copy()
    for k in ("nivel_tipo", "nivel_lado", "nivel_precio", "extremo_mecha", "rango_atr", "min_apertura", "rr_objetivo"):
        t["liq_" + k] = [info.get(int(i), {}).get(k) for i in t["señal"]]
    t["liq_salida"] = [sal.get(x, x) for x in t["motivo"]]
    return t


def embudo(P, trades: pd.DataFrame, cruces, lo: int = 0, hi: Optional[int] = None) -> dict:
    """Cuenta DIAS y señales por etapa en el tramo [lo, hi)."""
    L = P.liq
    hi = len(P.c) if hi is None else hi
    d = L["dias"]
    d = d[(d["i0"] >= lo) & (d["i0"] < hi)] if len(d) else d
    out = {"dias": int(len(d)), "sin_apertura": 0, "sin_historial": 0, "sin_previo": 0, "validos": 0,
           "tamano": 0, "larga": 0, "sin_retorno": 0, "corta": 0, "hora": 0, "validas": 0, "rr": 0, "tomadas": 0, "descartadas_otros": 0}
    if len(d):
        for k in ("sin_apertura", "sin_historial", "sin_previo"):
            out[k] = int((d["estado"] == k).sum())
        out["validos"] = int((d["estado"] == "ok").sum())
        for k in ("tamano", "larga", "sin_retorno", "corta", "hora", "validas", "rr"):
            out[k] = int(d[k].sum())
    out["tomadas"] = int(len(trades[(trades["i"] >= lo) & (trades["i"] < hi)])) if len(trades) else 0
    out["descartadas_otros"] = max(out["validas"] - out["rr"] - out["tomadas"], 0)
    return out


def estadisticas(P, trades: pd.DataFrame, lo: int = 0, hi: Optional[int] = None) -> dict:
    """Resultados por tipo de nivel y por lado, salidas y ambiguas, para las operaciones del tramo [lo, hi)."""
    hi = len(P.c) if hi is None else hi
    t = trades[(trades["i"] >= lo) & (trades["i"] < hi)] if len(trades) else trades
    out = {"n": int(len(t)), "salidas": {}, "lados": {}, "niveles": {}, "ambiguas": 0}
    if not len(t):
        return out
    t = columnas_trades(P, t)
    out["ambiguas"] = int(t["amb"].sum())
    for mot, g in t.groupby("liq_salida"):
        out["salidas"][mot] = {"n": int(len(g)), "R_medio": float(g["R"].mean())}
    for lado, g in t.groupby("lado"):
        out["lados"]["largos" if lado == 1 else "cortos"] = {"n": int(len(g)), "ganadoras_%": float(100 * (g["R"] > 0).mean()), "R_total": float(g["R"].sum())}
    for tipo, g in t.groupby("liq_nivel_tipo"):
        out["niveles"][tipo] = {"n": int(len(g)), "ganadoras_%": float(100 * (g["R"] > 0).mean()), "R_total": float(g["R"].sum())}
    return out


def azar(P, cfg, lo, hi, n_sig, veces, rng, trades_reales, simular_fn, resumen_fn) -> np.ndarray:
    """Expectativa en R de entradas al azar equivalentes: misma ventana horaria, lado al azar y distancia de SL / RR sacados al azar de las operaciones
    reales, con el mismo cierre forzado y el mismo maximo de operaciones por dia."""
    L = P.liq
    if not len(trades_reales):
        return np.array([])
    pool = np.flatnonzero(L["ventana"][lo:hi]) + lo
    n_sig = min(n_sig, len(pool))
    if n_sig < 1 or veces < 1:
        return np.array([])
    import engine as eng
    d_real = trades_reales["dist"].to_numpy(float)
    rr_real = (np.abs(trades_reales["tp"].to_numpy(float) - trades_reales["entrada"].to_numpy(float)) / d_real)
    lados = {"ambas": [1, -1], "largos": [1], "cortos": [-1]}[cfg.direccion]
    out = []
    n = len(P.c)
    for _ in range(veces):
        idx = np.sort(rng.choice(pool, size=n_sig, replace=False))
        pick = rng.integers(0, len(d_real), size=n_sig)
        dd, tt = np.full(n, np.nan), np.full(n, np.nan)
        dd[idx] = d_real[pick]
        tt[idx] = d_real[pick] * rr_real[pick]
        sig = list(zip(idx, rng.choice(lados, size=n_sig)))
        P2 = replace(P, dist=dd)
        tr, _ = simular_fn(P2, sig, cfg.rr, cfg.costo_extra, eng.pb_de(cfg), cfg.salida_modo, eng.cuenta_de(P2, cfg), eng.be_de(cfg), eng.parcial_de(cfg),
                           eng.reent_de(cfg), eng.tstop_de(cfg), eng.noti_de(cfg), tp_dist=tt, hcierre=L["hcierre"],
                           grupo={"id": L["grupo"], "max": cfg.liquidez.liq_max_ops_dia, "cualquiera": True})
        out.append(resumen_fn(tr, cfg.rr)["exp_R"])
    return np.array([x for x in out if not np.isnan(x)])
