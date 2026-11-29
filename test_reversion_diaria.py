"""Tests de la reversion diaria (reversion_diaria.py): velas diarias, sin mirar el futuro, gap, swap, fin de semana, SL obligatorio, cuenta y paridad con el motor."""
from dataclasses import replace, fields

import numpy as np
import pandas as pd
import pytest

import engine as eng
import reversion_diaria as rdm
from reversion_diaria import ConfigRD

OFFSET = 7      # servidor = hora de Nueva York + 7 h (GMT+2 con horario de verano de EEUU)


def mk(n_dias=420, seed=1, drift=0.0006, vol=0.012, feriados=(), cierre_ant=(), sp=0.5, ini="2022-01-03", base=10000.0, hueco=()):
    """M5 de un indice de EEUU: 09:30-16:00 de NY (78 velas). feriados: fechas sin velas; cierre_ant: fechas que cierran 13:00; hueco: fechas a las que les falta una vela de la tarde."""
    rng = np.random.default_rng(seed)
    dias = pd.bdate_range(ini, periods=n_dias)
    fer = {pd.Timestamp(x) for x in feriados}
    ant = {pd.Timestamp(x) for x in cierre_ant}
    hue = {pd.Timestamp(x) for x in hueco}
    idx, O, H, L, C = [], [], [], [], []
    px = base
    for d in dias:
        if d in fer:
            continue
        px *= 1 + rng.normal(0, vol * 0.3)                           # gap de apertura
        nv = 78 if d not in ant else 42
        r = rng.normal(drift / 78, vol / np.sqrt(78), nv)
        cl = px * np.cumprod(1 + r)
        op = np.r_[px, cl[:-1]]
        hi = np.maximum(op, cl) * (1 + np.abs(rng.normal(0, 0.0004, nv)))
        lo = np.minimum(op, cl) * (1 - np.abs(rng.normal(0, 0.0004, nv)))
        t = pd.date_range(d + pd.Timedelta(hours=9, minutes=30), periods=nv, freq="5min")
        keep = np.ones(nv, dtype=bool)
        if d in hue:
            keep[70] = False
        idx += list(t[keep]); O += list(op[keep]); H += list(hi[keep]); L += list(lo[keep]); C += list(cl[keep])
        px = cl[-1]
    df = pd.DataFrame({"Open": O, "High": H, "Low": L, "Close": C, "Volume": 1, "Spread": sp}, index=pd.DatetimeIndex(idx) + pd.Timedelta(hours=OFFSET))
    return df


def cfg0(**k):
    return eng.Config(servidor_offset_horas=2, spread="vela", **k)


def rd0(**k):
    base = dict(rd_setup="bajistas", rd_k_bajistas=2, rd_sma_tend=20, rd_sma_salida=5, rd_vu_lote=1.0, rd_lotes=1.0, rd_dias_max=5)
    base.update(k)
    return ConfigRD(**base)


@pytest.fixture(scope="module")
def df():
    return mk()


# ---------------------------------------------------------------- velas diarias
def test_feriado_y_cierre_anticipado_no_generan_vela_incompleta():
    d = mk(120, seed=3, feriados=["2022-02-21"], cierre_ant=["2022-03-10"], hueco=["2022-03-15"])
    c, r = cfg0(), rd0()
    D, emb, per = rdm.velas_diarias(d, c, r)
    labs = [str(x) for x in D["lab"]]
    assert "2022-02-21" not in labs                     # feriado: sin velas
    assert "2022-03-10" not in labs                     # cierre anticipado: la sesion no llega a la decision
    assert "2022-03-15" not in labs                     # falta una vela antes de la decision: incompleto
    assert emb["incompletas"] + emb["sin_decision"] >= 2
    assert emb["sin_datos"] >= 1                        # el feriado se cuenta aparte
    assert len(D["C"]) == len(set(labs))
    assert (D["fin_i"] - D["ini_i"] >= 0).all() and per == 5
    # cada dia valido tiene sus 78 velas (completo) salvo el ultimo
    assert all(D["fin_i"][k] - D["ini_i"][k] + 1 == 78 for k in range(len(D["C"]) - 1))


def test_dia_final_y_provisional_distintos(df):
    D, _, _ = rdm.velas_diarias(df, cfg0(), rd0())
    assert (D["dec_i"] < D["fin_i"]).all()
    assert (D["pH"] <= D["H"] + 1e-9).all() and (D["pL"] >= D["L"] - 1e-9).all()
    # el cierre provisional es el cierre de la vela de las 15:50 (la que abre 15:45)
    loc = (df.index - pd.Timedelta(hours=OFFSET))
    assert all(loc[i].strftime("%H:%M") == "15:45" for i in D["dec_i"][:20])


# ---------------------------------------------------------------- sin mirar el futuro
@pytest.mark.parametrize("setup", ["rsi", "ibs", "bajistas"])
def test_sin_lookahead(df, setup):
    c, r = cfg0(), rd0(rd_setup=setup, rd_conf_sma5=True, rd_salida_rsi=True, rd_cortos=True)
    D, _, _ = rdm.velas_diarias(df, c, r)
    sig = rdm.indicadores(D, r)
    K = len(D["C"])
    for k in (60, 150, 233, K - 2):
        corte = int(D["dec_i"][k]) + 1                      # se borra TODO lo posterior a la vela de decision
        d2 = df.iloc[:corte]
        D2, _, _ = rdm.velas_diarias(d2, c, r)
        assert len(D2["C"]) == k + 1
        s2 = rdm.indicadores(D2, r)
        for clave, v in sig.items():
            a, b = np.asarray(v)[k], np.asarray(s2[clave])[k]
            assert (np.isnan(a) and np.isnan(b)) or a == pytest.approx(b), (clave, k)


def test_sin_lookahead_toda_la_serie_hasta_k(df):
    """Los indicadores de los dias anteriores tampoco cambian al borrar el futuro."""
    c, r = cfg0(), rd0(rd_salida_rsi=True)
    D, _, _ = rdm.velas_diarias(df, c, r)
    sig = rdm.indicadores(D, r)
    k = 200
    D2, _, _ = rdm.velas_diarias(df.iloc[:int(D["dec_i"][k]) + 1], c, r)
    s2 = rdm.indicadores(D2, r)
    for clave in ("sma_tend", "rsi", "atr", "ent_l"):
        a, b = np.asarray(sig[clave])[:k + 1], np.asarray(s2[clave])
        assert np.allclose(a, b, equal_nan=True)


def test_entrada_en_cierre_de_la_vela_de_decision_no_en_el_cierre_final(df):
    c, r = cfg0(), rd0()
    PD = rdm.preparar_rd(df, c, r)
    tr, cont, _ = rdm.simular_rd(PD, c, r)
    assert len(tr) > 5
    D = PD.D
    dec = set(int(x) for x in D["dec_i"])
    for _, t in tr.iterrows():
        assert int(t["i"]) in dec and int(t["señal"]) == int(t["i"])
        j = int(t["i"])
        assert t["entrada"] == pytest.approx(PD.c[j] + PD.sp[j] if t["lado"] == 1 else PD.c[j])


# ---------------------------------------------------------------- gap
def test_stop_y_tp_gap_sale_a_la_apertura():
    class P: pass
    PD = P()
    PD.o = np.array([100., 99., 90., 91.]); PD.h = np.array([101., 100., 92., 95.]); PD.l = np.array([99., 97., 88., 90.]); PD.sp = np.zeros(4)
    r = rdm._stop_y_tp(PD, 1, 3, 1, 100.0, 95.0, None)
    assert r[0] == 2 and r[1] == 90.0 and r[2] == "gap" and r[3] is True          # abre en 90, el SL era 95: sale a 90
    PD.o = np.array([100., 99., 96., 91.]); PD.l = np.array([99., 97., 94., 90.])
    r = rdm._stop_y_tp(PD, 1, 3, 1, 100.0, 95.0, None)
    assert r[1] == 95.0 and r[2] == "sl" and not r[3]                              # abre arriba y toca el SL adentro de la vela: sale en el SL
    # corto: se dispara con el ask (high + spread) y el gap sale al open + spread
    PD.o = np.array([100., 101., 112., 111.]); PD.h = np.array([101., 102., 113., 112.]); PD.l = np.array([99., 100., 110., 109.]); PD.sp = np.full(4, 0.5)
    r = rdm._stop_y_tp(PD, 1, 3, -1, 100.0, 105.0, None)
    assert r[0] == 2 and r[1] == 112.5 and r[2] == "gap"


def test_gap_en_la_simulacion(df):
    """Se fuerza una apertura bajo el SL en una operacion real y la salida es a esa apertura; el informe cuenta el gap y la perdida extra."""
    c, r = cfg0(), rd0(rd_dias_max=6, rd_salida_sma=False, rd_salida_rsi=True, rd_rsi_salida=99.9)
    PD = rdm.preparar_rd(df, c, r)
    tr, _, _ = rdm.simular_rd(PD, c, r)
    t = tr[(tr["ev"] >= 3) & (tr["lado"] == 1)].iloc[0]
    i, sl = int(t["i"]), float(t["sl"])
    j = int(PD.D["ini_i"][t["k0"] + 2])                      # primera vela de la sesion dos dias despues
    d2 = df.copy()
    k = d2.columns.get_loc
    nuevo_o = sl - 7.0
    d2.iat[j, k("Open")] = nuevo_o
    for col in ("High", "Low", "Close"):
        d2.iat[j, k(col)] = min(d2.iat[j, k(col)], nuevo_o - 1.0) if col != "High" else max(nuevo_o, min(d2.iat[j, k("High")], nuevo_o + 1.0))
    d2.iat[j, k("Low")] = nuevo_o - 1.0
    PD2 = rdm.preparar_rd(d2, c, r)
    tr2, _, _ = rdm.simular_rd(PD2, c, r)
    t2 = tr2[tr2["i"] == i].iloc[0]
    assert t2["motivo"] == "gap" and bool(t2["gap"]) and int(t2["salida"]) == j
    assert t2["precio_salida"] == pytest.approx(nuevo_o)
    assert t2["gap_extra_R"] == pytest.approx((sl - nuevo_o) / t2["dist"])
    m = rdm.metricas_propias(tr2, PD2)
    assert m["gap_n"] >= 1 and m["gap_extra_R"] > 0 and m["gap_extra_usd"] > 0


# ---------------------------------------------------------------- swap
def _wm(fecha, hhmm):
    return int(pd.Timestamp(f"{fecha} {hhmm}").to_datetime64().astype("datetime64[m]").astype(np.int64))


def test_swap_noches_y_miercoles_triple():
    r = rd0()
    # lunes 16:00 -> jueves 16:00 de NY: rollovers de lun, mar y mie (triple) = 3 noches, 5 ponderadas
    assert rdm._noches(None, r, _wm("2024-03-04", "16:00"), _wm("2024-03-07", "16:00"), 1) == (3, 5)
    # martes 16:00 -> miercoles 16:00: una noche
    assert rdm._noches(None, r, _wm("2024-03-05", "16:00"), _wm("2024-03-06", "16:00"), 1) == (1, 1)
    # entrar despues del rollover no cuenta esa noche
    assert rdm._noches(None, r, _wm("2024-03-05", "17:30"), _wm("2024-03-06", "16:00"), 1) == (0, 0)
    # jueves -> lunes (fin de semana): rollover del jueves y del viernes, sabado y domingo no
    assert rdm._noches(None, r, _wm("2024-03-07", "16:00"), _wm("2024-03-11", "16:00"), 1) == (2, 2)
    # sin triple
    assert rdm._noches(None, replace(r, rd_triple_dia=-1), _wm("2024-03-04", "16:00"), _wm("2024-03-07", "16:00"), 1) == (3, 3)
    # triple el jueves
    assert rdm._noches(None, replace(r, rd_triple_dia=3), _wm("2024-03-04", "16:00"), _wm("2024-03-08", "16:00"), 1) == (4, 6)


def test_swap_en_la_simulacion(df):
    c = cfg0()
    r0 = rd0(rd_lotes=2.0)
    PD = rdm.preparar_rd(df, c, r0)
    tr0, _, _ = rdm.simular_rd(PD, c, r0)
    r1 = replace(r0, rd_swap_largo=-3.0)
    tr1, _, _ = rdm.simular_rd(PD, c, r1)
    assert len(tr0) == len(tr1) and (tr0["i"].to_numpy() == tr1["i"].to_numpy()).all()
    assert (tr1["noches"] == tr1["noches"]).all() and tr1["noches"].sum() > 0
    esperado = 2.0 * -3.0 * tr1["noches_pond"]
    assert np.allclose(tr1["swap_usd"], esperado)
    assert np.allclose(tr1["pnl_usd"] - tr0["pnl_usd"], esperado)
    assert (tr0["swap_usd"] == 0).all()
    m = rdm.metricas_propias(tr1, PD)
    assert m["swap_total"] == pytest.approx(tr1["swap_usd"].sum()) and m["noches"] == tr1["noches"].sum()
    # el swap entra al R neto
    assert np.allclose(tr1["R"] - tr1["R_sinswap"], esperado / (tr1["dist"] * 2.0 * r0.rd_vu_lote))


# ---------------------------------------------------------------- fin de semana
def _semana(tr, idx):
    fe = idx[tr["i"].to_numpy()] - pd.Timedelta(hours=OFFSET)
    fs = idx[tr["salida"].to_numpy()] - pd.Timedelta(hours=OFFSET)
    return [(a.isocalendar()[:2], b.isocalendar()[:2]) for a, b in zip(fe, fs)]


def test_no_mantener_finde_nunca_hay_posicion_viernes_lunes(df):
    c = cfg0()
    r = rd0(rd_dias_max=9, rd_salida_sma=False, rd_salida_rsi=True, rd_rsi_salida=99.9, rd_no_mantener=True)
    PD = rdm.preparar_rd(df, c, r)
    tr, cont, _ = rdm.simular_rd(PD, c, r)
    assert len(tr) > 10
    assert all(a == b for a, b in _semana(tr, PD.indice))               # entra y sale en la misma semana
    wd_ent = (PD.indice[tr["i"].to_numpy()] - pd.Timedelta(hours=OFFSET)).weekday
    assert (wd_ent != 4).all()                                           # el viernes no se abre
    assert (tr["motivo"] == "finde").any() and cont["saltadas_finde"] > 0
    # ningun momento con posicion abierta cruza viernes -> lunes
    for _, t in tr.iterrows():
        f_in = PD.indice[int(t["i"])]; f_out = PD.indice[int(t["salida"])]
        assert not ((f_out - f_in) >= pd.Timedelta(days=3) and f_in.dayofweek >= f_out.dayofweek)


def test_con_mantener_si_cruza_el_finde(df):
    c = cfg0()
    r = rd0(rd_dias_max=9, rd_salida_sma=False, rd_salida_rsi=True, rd_rsi_salida=99.9, rd_no_mantener=False)
    PD = rdm.preparar_rd(df, c, r)
    tr, _, _ = rdm.simular_rd(PD, c, r)
    assert any(a != b for a, b in _semana(tr, PD.indice))


def test_feriado_de_viernes_tambien_cierra_el_jueves():
    d = mk(200, seed=5, feriados=["2022-03-18", "2022-04-15"])
    c = cfg0()
    r = rd0(rd_dias_max=9, rd_salida_sma=False, rd_salida_rsi=True, rd_rsi_salida=99.9)
    PD = rdm.preparar_rd(d, c, r)
    tr, _, _ = rdm.simular_rd(PD, c, r)
    assert all(a == b for a, b in _semana(tr, PD.indice))


# ---------------------------------------------------------------- SL obligatorio
def test_sl_siempre_existe_y_no_se_puede_apagar(df):
    assert not any("sl" in f.name and ("activo" in f.name or "apagar" in f.name) for f in fields(ConfigRD))
    for mal in (0.0, -1.0):
        with pytest.raises(ValueError, match="obligatorio"):
            rdm.preparar_rd(df, cfg0(), rd0(rd_sl_k=mal))
    c, r = cfg0(), rd0()
    tr, _, _ = rdm.simular_rd(rdm.preparar_rd(df, c, r), c, r)
    assert len(tr) > 5 and np.isfinite(tr["sl"]).all() and (tr["dist"] > 0).all()
    assert ((tr["lado"] * (tr["entrada"] - tr["sl"])) > 0).all()
    # ninguna perdida baja de -1R por mucho salvo gaps
    sin_gap = tr[~tr["gap"] & (tr["motivo"] == "sl")]
    assert (sin_gap["R_bruto"] >= -1.0 - 1e-9).all()


def test_distancia_del_sl_es_k_por_atr_diario(df):
    c, r = cfg0(), rd0(rd_sl_k=2.5)
    PD = rdm.preparar_rd(df, c, r)
    sig = rdm.indicadores(PD.D, r)
    tr, _, _ = rdm.simular_rd(PD, c, r, sig=sig)
    for _, t in tr.head(30).iterrows():
        assert t["dist"] == pytest.approx(2.5 * sig["atr"][int(t["k0"])])


# ---------------------------------------------------------------- paridad con el motor en casos simples
def test_paridad_con_engine_en_operaciones_cerradas_por_sl(df):
    c = cfg0()
    r = rd0(rd_sl_k=1.0, rd_dias_max=9, rd_salida_sma=False, rd_salida_rsi=True, rd_rsi_salida=99.9, rd_no_mantener=False)
    PD = rdm.preparar_rd(df, c, r)
    tr, _, _ = rdm.simular_rd(PD, c, r)
    sl = tr[(tr["motivo"] == "sl") & (~tr["gap"])]
    assert len(sl) >= 3
    for _, t in sl.head(8).iterrows():
        ce = replace(c, sl_modo="precio", sl_valor=float(t["dist"]), rr=50.0, costo_extra=0.0)
        P = eng.preparar(df, ce)
        e, _ = eng.simular(P, [(int(t["señal"]), int(t["lado"]))], 50.0, 0.0)
        assert len(e) == 1
        e = e.iloc[0]
        assert int(e["salida"]) == int(t["salida"]) and e["res"] == "SL"
        assert float(e["entrada"]) == pytest.approx(float(t["entrada"]))
        assert float(e["R"]) == pytest.approx(float(t["R_bruto"]))


# ---------------------------------------------------------------- lotes y cuenta
def test_lote_por_riesgo_y_minimo(df):
    c = cfg0(lote_paso=0.01, lote_min=0.01)
    r = rd0(rd_lote_modo="riesgo", rd_riesgo_usd=500.0, rd_vu_lote=10.0)
    tr, cont, _ = rdm.simular_rd(rdm.preparar_rd(df, c, r), c, r)
    assert len(tr) > 5
    esperado = np.floor(500.0 / (tr["dist"] * 10.0) / 0.01 + 1e-9) * 0.01
    assert np.allclose(tr["lotes"], esperado)
    assert np.allclose(tr["R_bruto"] * tr["dist"] * 10.0 * tr["lotes"], tr["R_bruto"] * tr["dist"] * 10.0 * tr["lotes"])
    # riesgo tan chico que el lote queda bajo el minimo: no se opera y se cuenta
    r2 = replace(r, rd_riesgo_usd=0.001)
    tr2, cont2, _ = rdm.simular_rd(rdm.preparar_rd(df, c, r2), c, r2)
    assert len(tr2) == 0 and cont2["saltadas_lote_min"] > 0


def test_reglas_de_cuenta_limite_y_proteccion(df):
    r = rd0(rd_vu_lote=1.0, rd_lotes=5.0)
    base = cfg0()
    tr0, _, _ = rdm.simular_rd(rdm.preparar_rd(df, base, r), base, r)
    c = cfg0(reglas_activas=True, capital=10000.0, usd_por_unidad=5.0, perd_dia_pct=1.0, perd_tot_pct=3.0, proteger_sl=True)
    tr, cont, cuenta = rdm.simular_rd(rdm.preparar_rd(df, c, r), c, r)
    assert cuenta["saltadas_proteccion"] > 0 or cuenta["saltadas_riesgo"] > 0 or cuenta["quemada"] or cuenta["forzadas"] > 0
    assert len(tr) < len(tr0)
    # riesgo maximo por operacion
    c2 = cfg0(reglas_activas=True, capital=100000.0, usd_por_unidad=5.0, riesgo_op_activo=True, riesgo_op_pct=0.0001, perd_dia_pct=0, perd_tot_pct=0)
    tr2, _, cu2 = rdm.simular_rd(rdm.preparar_rd(df, c2, r), c2, r)
    assert len(tr2) == 0 and cu2["saltadas_riesgo"] > 0


def test_reglas_no_soportadas_avisan(df):
    for campo in ("pausa_gan_activa", "retiro_activo", "be_activo", "parcial_activo"):
        c = cfg0(**{campo: True})
        with pytest.raises(ValueError, match="no soporta"):
            rdm.preparar_rd(df, c, rd0())


def test_sin_desfase_del_servidor_falla(df):
    with pytest.raises(ValueError, match="desfase"):
        rdm.preparar_rd(df, eng.Config(servidor_offset_horas=None), rd0())


# ---------------------------------------------------------------- salidas
def test_salida_por_tiempo_y_por_señal(df):
    c = cfg0()
    r = rd0(rd_dias_max=3, rd_salida_sma=False, rd_salida_rsi=True, rd_rsi_salida=99.9, rd_no_mantener=False)
    PD = rdm.preparar_rd(df, c, r)
    tr, _, _ = rdm.simular_rd(PD, c, r)
    t = tr[tr["motivo"] == "tiempo"]
    assert len(t) > 0 and (t["dias"] >= 3).all() and (t["dias"] <= 5).all()
    r2 = rd0(rd_dias_max=9, rd_no_mantener=False)
    tr2, _, _ = rdm.simular_rd(PD, c, r2)
    assert (tr2["motivo"] == "senal").any()


def test_modo_apertura_entra_en_la_apertura_siguiente(df):
    c = cfg0()
    r = rd0(rd_entrada="apertura")
    PD = rdm.preparar_rd(df, c, r)
    tr, _, _ = rdm.simular_rd(PD, c, r)
    assert len(tr) > 3
    ini = set(int(x) for x in PD.D["ini_i"])
    for _, t in tr.iterrows():
        assert int(t["i"]) in ini
        j = int(t["i"])
        assert t["entrada"] == pytest.approx(PD.o[j] + PD.sp[j] if t["lado"] == 1 else PD.o[j])
        assert int(t["señal"]) < int(t["i"])


def test_cortos_apagados_y_espejo(df):
    c = cfg0()
    PD = rdm.preparar_rd(df, c, rd0())
    tr, _, _ = rdm.simular_rd(PD, c, rd0())
    assert (tr["lado"] == 1).all()
    r2 = rd0(rd_cortos=True)
    tr2, _, _ = rdm.simular_rd(PD, c, r2)
    assert (tr2["lado"] == -1).any()


# ---------------------------------------------------------------- evaluar, azar, grilla
def test_evaluar_y_azar(df):
    c, r = cfg0(), rd0()
    res = rdm.evaluar_rd(df, c, r, azar_veces=20)
    t = res["tabla"]
    assert list(t.index) == ["Todo", "In-sample", "Out-of-sample"]
    assert t.loc["Todo", "resueltas"] > 5
    assert not np.isnan(t.loc["Todo", "azar_exp_R"]) and 0 <= t.loc["Todo", "mejor_que_%azar"] <= 100
    assert res["embudo"]["validas"] > 300 and "propias" in res and res["propias"]["Todo"]["dias_prom"] > 0
    assert not res["por_anio"].empty


def test_evaluar_es_determinista(df):
    c, r = cfg0(), rd0()
    a = rdm.evaluar_rd(df, c, r, azar_veces=10)
    b = rdm.evaluar_rd(df, c, r, azar_veces=10)
    assert a["tabla"].equals(b["tabla"]) and a["trades"].equals(b["trades"])


def test_grilla_81_corridas_y_contador(df):
    import metrics as met
    cont = met.ContadorPruebas()
    T = rdm.grilla_rd(df, cfg0(), rd0(), contador=cont, min_ops=5)
    assert len(T) == 81 and cont.n == 81
    assert {"umbral", "sma_tend", "sma_salida", "sl_k", "operaciones", "exp_R_IS", "exp_R_OOS", "maxDD_R", "años_negativos", "estable"} <= set(T.columns)
    assert set(T["sma_tend"]) == {100, 150, 200} and set(T["sma_salida"]) == {3, 5, 10} and set(T["sl_k"]) == {1.5, 2.0, 3.0}
    # una celda estable exige vecinas buenas: nunca marca una celda aislada
    est = T[T["estable"]]
    assert (est["vecinas_ok_%"] >= 60).all() and (est["exp_R_IS"] > 0).all() and (est["exp_R_OOS"] > 0).all()
