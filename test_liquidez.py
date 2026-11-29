"""Toma de liquidez en la apertura: niveles, barrida (minima / maxima / retorno), entrada en contra, SL, los tres objetivos, tope y minimo de RR,
horario de verano (NY, Berlin, Tokio), dias incompletos, sin mirar el futuro, cierre forzado, operaciones por dia, vela ambigua y el azar equivalente."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

import engine as eng
import liquidez as liq
import metrics as met
import sessions as ses

PRE_HI, PRE_LO = 100.2, 99.0            # rango previo: 1,2 de alto; el ATR diario de los dias de historia es 2,0 (mide 0,6 ATR)
HIST = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08", "2024-01-09"]
HOY = "2024-01-10"


def _servidor(loc_idx):
    """Indice local de la bolsa (con zona) -> hora del servidor (UTC+2 en invierno, +3 con el verano de EEUU)."""
    utc = loc_idx.tz_convert("UTC").tz_localize(None)
    return utc + pd.to_timedelta(2 + ses.en_dst_eeuu(utc).astype(float), unit="h")


def _dia(fecha, tz="America/New_York", ap="09:30", cierre="16:00", ancho=False, cambios=None, faltan=(), pre=(PRE_HI, PRE_LO), desde="00:00", hasta="24:00"):
    """Velas M5 de un dia local. Fuera del contado: planas con maximo/minimo del rango previo. Dentro: quietas en 100 (ancho=True agrega una vela
    de 12:00 que mide 2: asi el ATR diario de la historia vale 2). cambios: {"HH:MM": (open, high, low, close)} (hora local de apertura de la vela)."""
    loc = pd.date_range(f"{fecha} {desde}", f"{fecha} 23:55", freq="5min")
    lab = np.array([t.strftime("%H:%M") for t in loc])
    o = np.full(len(loc), 100.0)
    h, l, c = o.copy(), o.copy(), o.copy()
    fuera = (lab < ap) | (lab >= cierre)
    h[fuera], l[fuera] = pre
    if ancho:
        k = list(lab).index("12:00")
        h[k], l[k] = 101.0, 99.0
    for t, v in (cambios or {}).items():
        k = list(lab).index(t)
        o[k], h[k], l[k], c[k] = v
    keep = np.array([t not in faltan for t in lab])
    idx = pd.DatetimeIndex(loc).tz_localize(tz, ambiguous="NaT", nonexistent="NaT")
    ok = ~pd.isna(idx) & keep
    return pd.DataFrame({"Open": o[ok], "High": h[ok], "Low": l[ok], "Close": c[ok], "Volume": 100.0, "Spread": 0.0}, index=_servidor(idx[ok]))


def _serie(hoy_cambios=None, hist=HIST, hoy=HOY, tz="America/New_York", **kw):
    dias = [_dia(f, tz=tz, ancho=True, **{k: v for k, v in kw.items() if k in ("ap", "cierre")}) for f in hist]
    dias.append(_dia(hoy, tz=tz, cambios=hoy_cambios, **{k: v for k, v in kw.items() if k in ("ap", "cierre", "faltan", "pre")}))
    return pd.concat(dias)


def _cfg(**kw):
    lq = kw.pop("lq", {})
    base = dict(sl_modo="precio", sl_valor=1.0, rr=2.0, servidor_offset_horas=2.0, servidor_dst_eeuu=True, spread="ninguno",
                liquidez=liq.ConfigLiq(**{"liq_atr_periodo": 3, **lq}))
    return eng.Config(**{**base, **kw})


def _run(df, cfg):
    P = eng.preparar(df, cfg)
    return P, eng.ejecutar(P, cfg)


def _i(df, fecha, hhmm, tz="America/New_York"):
    loc = pd.Timestamp(f"{fecha} {hhmm}").tz_localize(tz)
    return df.index.get_loc(_servidor(pd.DatetimeIndex([loc]))[0])


# barrida del maximo: sube a 100,3 (0,1 = 0,05 ATR sobre el nivel 100,2) y la vela cierra adentro (100,1)
VENTA = {"09:35": (100.0, 100.3, 100.0, 100.1)}
COMPRA = {"09:35": (100.0, 100.0, 98.9, 99.1)}           # baja a 98,9 (0,1 bajo 99,0) y cierra adentro (99,1)


def test_venta_tras_barrer_el_maximo():
    df = _serie(VENTA)
    P, r = _run(df, _cfg())
    t = r.trades
    assert len(t) == 1
    f = t.iloc[0]
    assert f["lado"] == -1 and f["i"] == _i(df, HOY, "09:35")
    assert f["entrada"] == pytest.approx(100.1)
    d = 100.3 + 0.02 * 2.0 - 100.1                          # extremo de la mecha + 0,02 ATR (ATR diario = 2)
    assert f["dist"] == pytest.approx(d)
    assert f["tp"] == pytest.approx(PRE_LO + 0.0, abs=0.01) or abs(f["entrada"] - f["tp"]) == pytest.approx(100.1 - PRE_LO)   # extremo opuesto del rango
    assert f["motivo"] == "hora"                            # sin SL ni TP: cierre forzado
    c = liq.columnas_trades(P, t).iloc[0]
    assert c["liq_nivel_tipo"] == "rango_previo" and c["liq_nivel_lado"] == "maximo"
    assert c["liq_nivel_precio"] == pytest.approx(PRE_HI) and c["liq_extremo_mecha"] == pytest.approx(100.3)
    assert c["liq_rango_atr"] == pytest.approx(0.6) and c["liq_min_apertura"] == 10 and c["liq_salida"] == "cierre_forzado"
    assert c["liq_rr_objetivo"] == pytest.approx((100.1 - PRE_LO) / d)


def test_compra_tras_barrer_el_minimo():
    df = _serie(COMPRA)
    P, r = _run(df, _cfg())
    f = r.trades.iloc[0]
    assert f["lado"] == 1 and f["i"] == _i(df, HOY, "09:35")
    assert f["dist"] == pytest.approx(99.1 - (98.9 - 0.04))
    assert f["tp"] - f["entrada"] == pytest.approx(PRE_HI - 99.1)


def test_barrida_demasiado_larga_es_ruptura():
    df = _serie({"09:35": (100.0, 100.9, 100.0, 100.1)})            # 0,7 sobre el nivel = 0,35 ATR > 0,30
    P, r = _run(df, _cfg())
    assert len(r.trades) == 0
    assert liq.embudo(P, r.trades, P.cruces)["larga"] == 1


def test_barrida_demasiado_corta_no_cuenta():
    df = _serie({"09:35": (100.0, 100.23, 100.0, 100.1)})           # 0,03 = 0,015 ATR < 0,03
    P, r = _run(df, _cfg())
    assert len(r.trades) == 0 and liq.embudo(P, r.trades, P.cruces)["corta"] == 1


def test_retorno_dentro_de_las_velas_permitidas():
    cam = {"09:35": (100.0, 100.3, 100.0, 100.25), "09:40": (100.25, 100.3, 100.2, 100.28), "09:45": (100.28, 100.3, 100.0, 100.1)}   # vuelve en la 3.ª vela
    P, r = _run(_serie(cam), _cfg())
    assert len(r.trades) == 1 and r.trades.iloc[0]["i"] == _i(_serie(cam), HOY, "09:45")
    P, r = _run(_serie(cam), _cfg(lq={"liq_velas_retorno": 2}))
    assert len(r.trades) == 0 and liq.embudo(P, r.trades, P.cruces)["sin_retorno"] == 1


def test_fuera_de_la_ventana_no_hay_barrida():
    P, r = _run(_serie({"10:35": (100.0, 100.3, 100.0, 100.1)}), _cfg())      # 65 minutos despues de la apertura: la ventana es de 60
    assert len(r.trades) == 0


def test_rr_insuficiente_se_descarta_y_se_cuenta():
    P, r = _run(_serie(VENTA), _cfg(lq={"liq_rr_min": 5.0}))               # el RR real es ~4,6
    assert len(r.trades) == 0
    e = liq.embudo(P, r.trades, P.cruces)
    assert e["rr"] == 1 and e["validas"] == 1


def test_tope_de_rr():
    P, r = _run(_serie(VENTA), _cfg(lq={"liq_rr_max": 3.0}))
    f = r.trades.iloc[0]
    assert abs(f["entrada"] - f["tp"]) / f["dist"] == pytest.approx(3.0)


def test_objetivos_mitad_y_rr_fijo():
    P, r = _run(_serie(VENTA), _cfg(lq={"liq_objetivo": "mitad_rango", "liq_rr_min": 1.0}))
    f = r.trades.iloc[0]
    assert f["entrada"] - f["tp"] == pytest.approx(100.1 - (PRE_HI + PRE_LO) / 2)
    P, r = _run(_serie(VENTA), _cfg(lq={"liq_objetivo": "rr", "liq_rr": 2.5}))
    f = r.trades.iloc[0]
    assert abs(f["entrada"] - f["tp"]) / f["dist"] == pytest.approx(2.5)


def test_tp_y_sl_con_la_misma_vela_cuenta_como_sl():
    cam = {**VENTA, "09:40": (100.1, 100.5, 98.0, 100.0)}           # toca el SL (100,34) y el TP (99,0) en la misma vela
    P, r = _run(_serie(cam), _cfg())
    f = r.trades.iloc[0]
    assert f["res"] == "SL" and bool(f["amb"]) and f["R"] == pytest.approx(-1.0, abs=0.05)


def test_tp_y_sl_salidas():
    P, r = _run(_serie({**VENTA, "09:40": (100.1, 100.1, 98.9, 99.0)}), _cfg())
    assert r.trades.iloc[0]["res"] == "TP" and liq.columnas_trades(P, r.trades).iloc[0]["liq_salida"] == "tp"
    P, r = _run(_serie({**VENTA, "09:40": (100.1, 100.6, 100.0, 100.5)}), _cfg())
    assert r.trades.iloc[0]["res"] == "SL" and liq.columnas_trades(P, r.trades).iloc[0]["liq_salida"] == "sl"


def test_dia_anterior_como_nivel():
    # el dia anterior de la historia tiene la sesion en 99..101: sobre 101 es barrida. el rango previo (100,2) tambien se supera: se usa el nivel pedido
    cam = {"09:35": (100.0, 101.1, 100.0, 100.5)}
    P, r = _run(_serie(cam), _cfg(lq={"liq_niveles": "dia_anterior"}))
    c = liq.columnas_trades(P, r.trades).iloc[0]
    assert c["liq_nivel_tipo"] == "dia_anterior" and c["liq_nivel_precio"] == pytest.approx(101.0)


def test_tamano_del_rango_en_atr():
    df = _serie(VENTA)
    P, r = _run(df, _cfg(lq={"liq_rango_max_atr": 0.5}))       # el rango mide 0,6 ATR
    assert len(r.trades) == 0 and liq.embudo(P, r.trades, P.cruces, lo=_i(df, HOY, "00:00"))["tamano"] == 1
    P, r = _run(_serie(VENTA), _cfg(lq={"liq_rango_min_atr": 0.5, "liq_rango_max_atr": 0.7}))
    assert len(r.trades) == 1


def test_dos_operaciones_por_dia_y_una_por_defecto():
    cam = {**VENTA, "09:40": (100.1, 100.1, 99.9, 100.0), "09:45": (100.0, 100.0, 98.9, 99.1)}     # venta, y despues una compra (el motor la deja si hay lugar)
    df = _serie({**cam, "09:50": (99.1, 99.1, 99.0, 99.0)})
    P, r = _run(df, _cfg(lq={"liq_max_ops_dia": 1}))
    assert len(r.trades) == 1
    P, r = _run(df, _cfg(lq={"liq_max_ops_dia": 2}))
    assert len(r.trades) >= 1


def test_dia_incompleto_se_salta_y_se_cuenta():
    df = _serie(VENTA, faltan=("09:30",))
    P, r = _run(df, _cfg())
    assert len(r.trades) == 0
    assert liq.embudo(P, r.trades, P.cruces, lo=_i(df, HOY, "00:00"))["sin_apertura"] == 1


def test_sin_historial_suficiente_no_opera():
    P, r = _run(_serie(VENTA, hist=HIST[:2]), _cfg())
    assert len(r.trades) == 0 and liq.embudo(P, r.trades, P.cruces)["sin_historial"] >= 1


def test_sin_mirar_el_futuro():
    df = _serie(VENTA)
    P_all = eng.preparar(df, _cfg())
    corte = _i(df, HOY, "09:40")
    P_cut = eng.preparar(df.iloc[:corte + 1], _cfg())
    assert P_cut.liq["sube"].tolist() == P_all.liq["sube"][:corte + 1].tolist()
    assert P_cut.liq["baja"].tolist() == P_all.liq["baja"][:corte + 1].tolist()
    # cambiar lo que pasa DESPUES de la señal no cambia la señal
    df2 = df.copy()
    df2.loc[df2.index > df.index[corte], ["High", "Low"]] = [150.0, 50.0]
    P2 = eng.preparar(df2, _cfg())
    assert np.array_equal(P2.liq["baja"][:corte + 1], P_all.liq["baja"][:corte + 1])
    # el ATR de hoy no usa el dia de hoy: una vela enorme hoy (despues de la señal) no cambia la distancia del SL
    assert P2.liq["dist"][corte - 1] == pytest.approx(P_all.liq["dist"][corte - 1], nan_ok=True)


@pytest.mark.parametrize("tz,ap,cierre,forz,hist,hoy", [
    ("America/New_York", "09:30", "16:00", "15:55", HIST, HOY),
    ("America/New_York", "09:30", "16:00", "15:55", ["2024-07-02", "2024-07-03", "2024-07-05", "2024-07-08", "2024-07-09", "2024-07-10"], "2024-07-11"),
    ("Europe/Berlin", "09:00", "17:30", "17:25", ["2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08", "2024-03-11", "2024-03-12"], "2024-03-13"),   # EEUU ya en verano, Europa todavia no
    ("Europe/Berlin", "09:00", "17:30", "17:25", ["2024-04-02", "2024-04-03", "2024-04-04", "2024-04-05", "2024-04-08", "2024-04-09"], "2024-04-10"),
    ("Asia/Tokyo", "09:00", "15:30", "15:25", HIST, HOY),
])
def test_la_apertura_local_se_encuentra_con_el_horario_de_verano(tz, ap, cierre, forz, hist, hoy):
    hhmm = lambda s: int(s[:2]) * 60 + int(s[3:])
    lqk = {"liq_tz": tz, "liq_apertura": hhmm(ap), "liq_rango_desde": hhmm(cierre), "liq_cierre_contado": hhmm(cierre), "liq_cierre_forzado": hhmm(forz)}
    barre = {"09:05" if ap == "09:00" else "09:35": (100.0, 100.3, 100.0, 100.1)}
    df = _serie(barre, hist=hist, hoy=hoy, tz=tz, ap=ap, cierre=cierre)
    P, r = _run(df, _cfg(lq=lqk))
    assert len(r.trades) == 1 and r.trades.iloc[0]["lado"] == -1
    assert r.trades.iloc[0]["motivo"] == "hora"
    # el cierre forzado es a la hora local, no del servidor
    loc = pd.DatetimeIndex(ses.servidor_a_utc(df.index, 2.0, True)).tz_localize("UTC").tz_convert(tz)
    assert loc[int(r.trades.iloc[0]["salida"])].strftime("%H:%M") == forz[:3] + f"{int(forz[3:]) - 5:02d}"


def test_validar():
    base = dict(servidor_offset_horas=2.0)
    for k, v in (("liq_tz", "Marte/Olimpo"), ("liq_niveles", "x"), ("liq_objetivo", "x"), ("liq_confirmacion", "estructura"), ("liq_velas_retorno", 0),
                 ("liq_barrida_max_atr", 0.01), ("liq_max_ops_dia", 0), ("liq_rr_max", 1.0)):
        with pytest.raises(ValueError):
            eng.Config(liquidez=liq.ConfigLiq(**{k: v}), **base).validar()
    with pytest.raises(ValueError):
        eng.Config(liquidez=liq.ConfigLiq(), servidor_offset_horas=None).validar()
    import ruptura
    with pytest.raises(ValueError):
        eng.Config(liquidez=liq.ConfigLiq(), ruptura=ruptura.ConfigRup(), **base).validar()


def test_presets():
    for k in ("nq", "dax", "nikkei"):
        liq.ConfigLiq.preset(k).validar(eng.Config(servidor_offset_horas=2.0))


def test_azar_equivalente():
    df = _serie(VENTA)
    cfg = _cfg()
    P, r = _run(df, cfg)
    n = len(P.c)
    base = liq.azar(P, cfg, 0, n, 1, 30, np.random.default_rng(1), r.trades, eng.simular, met.resumen)
    assert len(base) > 0 and np.isfinite(base).all()


def test_evaluar_completo_y_default_apagado_igual():
    df = _serie(VENTA)
    res = met.evaluar(df, _cfg(), azar_veces=10)
    assert "Todo" in res["tabla"].index
    cfg0 = eng.Config(sl_modo="precio", sl_valor=1.0, rr=2.0, servidor_offset_horas=2.0)
    assert cfg0.liquidez is None and eng.preparar(df, cfg0).liq is None
