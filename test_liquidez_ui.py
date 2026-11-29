"""Cableado de la página «Backtester Liquidez» y de la portada (comprobaciones de código: no se puede correr Streamlit en las pruebas)."""
import os

AQUI = os.path.dirname(os.path.abspath(__file__))


def _leer(n):
    return open(os.path.join(AQUI, n), encoding="utf-8").read()


def test_la_pagina_ejecuta_la_pantalla_comun_con_su_tipo():
    s = _leer("app_backtest_liquidez.py")
    assert '"TIPO_MEDIA": "liquidez"' in s and "app_backtest.py" in s


def test_app_registra_la_pagina_y_la_portada_la_muestra_junto_a_ema_y_ruptura():
    a = _leer("app.py")
    assert 'st.Page("app_backtest_liquidez.py", title="Backtester Liquidez"' in a and 'url_path="liquidez"' in a
    p = _leer("pagina_portada.py")
    assert '("liquidez", "Backtester Liquidez"' in p and '("ruptura", "Backtester Ruptura"' in p and '("ema", "Backtester EMA"' in p
    assert "repeat({-(-len(mods) // 2)},1fr)" in p                           # las filas de tarjetas crecen con la cantidad de módulos


def test_la_pantalla_arma_la_config_de_liquidez_y_la_comparte_con_ruptura_solo_donde_corresponde():
    s = _leer("app_backtest.py")
    assert 'ES_LIQ = TIPO == "liquidez"' in s and "ES_ESP = ES_RUP or ES_LIQ" in s
    assert "liquidez=(liq_mod.ConfigLiq(" in s and "if ES_LIQ else None))" in s
    assert "gbl.generar_mq5_liquidez(" in s
    # lo que no tiene sentido con las dos estrategias de horario se oculta en las dos
    assert "if not ES_ESP:\n                pb_on = " in s and "rv_on = False if ES_ESP else" in s
    # la ruptura sigue igual: su bloque propio y su generador
    assert "gbr.generar_mq5_ruptura(" in s and "ruptura=(rup_mod.ConfigRup(" in s and "if ES_RUP else None)," in s


def test_los_nombres_de_los_campos_son_los_de_la_especificacion():
    import dataclasses
    import liquidez as liq
    nombres = {f.name for f in dataclasses.fields(liq.ConfigLiq)}
    for k in ("liq_activo", "liq_tz", "liq_apertura", "liq_rango_desde", "liq_cierre_contado", "liq_niveles", "liq_rango_min_atr", "liq_rango_max_atr",
              "liq_ventana_min", "liq_barrida_min_atr", "liq_barrida_max_atr", "liq_velas_retorno", "liq_confirmacion", "liq_sl_margen_atr", "liq_objetivo",
              "liq_rr", "liq_rr_min", "liq_cierre_forzado", "liq_max_ops_dia", "liq_atr_periodo"):
        assert k in nombres, k
    d = liq.ConfigLiq()
    assert (d.liq_ventana_min, d.liq_barrida_min_atr, d.liq_barrida_max_atr, d.liq_velas_retorno, d.liq_confirmacion, d.liq_sl_margen_atr, d.liq_objetivo,
            d.liq_rr_min, d.liq_max_ops_dia, d.liq_atr_periodo) == (60, 0.03, 0.30, 3, "cierre", 0.02, "extremo_opuesto", 1.5, 1, 14)
    p = liq.PRESETS
    assert (p["nq"]["liq_tz"], p["nq"]["liq_apertura"], p["nq"]["liq_cierre_contado"], p["nq"]["liq_cierre_forzado"]) == ("America/New_York", 570, 960, 955)
    assert (p["dax"]["liq_tz"], p["dax"]["liq_apertura"], p["dax"]["liq_cierre_contado"], p["dax"]["liq_cierre_forzado"]) == ("Europe/Berlin", 540, 1050, 1045)
    assert (p["nikkei"]["liq_tz"], p["nikkei"]["liq_apertura"], p["nikkei"]["liq_cierre_contado"], p["nikkei"]["liq_cierre_forzado"]) == ("Asia/Tokyo", 540, 930, 925)


def test_la_config_de_la_pantalla_valida_con_el_motor():
    import engine as eng
    import liquidez as liq
    eng.Config(media_tipo="ema", sl_modo="precio", sl_valor=1.0, salida_modo="rr", servidor_offset_horas=2.0, servidor_dst_eeuu=True,
               liquidez=liq.ConfigLiq()).validar()
