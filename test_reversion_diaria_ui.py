"""Cableado de la pagina «Backtester Reversion diaria», la portada y el menu (comprobaciones de codigo: no se puede correr Streamlit en las pruebas)."""
import os
import subprocess
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))


def _leer(n):
    return open(os.path.join(AQUI, n), encoding="utf-8").read()


def test_app_registra_la_pagina_y_la_portada_la_muestra():
    a = _leer("app.py")
    assert 'st.Page("app_backtest_reversion_diaria.py", title="Backtester Reversión diaria"' in a and 'url_path="reversion_diaria"' in a
    p = _leer("pagina_portada.py")
    assert '("reversion_diaria", "Backtester Reversión diaria"' in p and '("liquidez", "Backtester Liquidez"' in p and "def _reversion_diaria(" in p


def test_la_pagina_es_independiente_de_la_pantalla_comun_y_del_motor():
    s = _leer("app_backtest_reversion_diaria.py")
    assert "import reversion_diaria" in s and "informe_reversion_diaria" in s and "generar_bot_reversion_diaria" in s
    assert "generar_mq5_reversion_diaria(" in s and "guia_campos.md" in s
    assert "engine.simular(" not in s and "import reversion as" not in s


def test_los_modulos_existentes_no_se_tocan_para_esta_estrategia():
    for n in ("engine.py", "reversion.py", "metrics.py", "veredicto.py", "exportar_ia.py", "app_backtest.py"):
        assert "reversion_diaria" not in _leer(n), n


def test_la_guia_documenta_la_pagina():
    g = _leer("guia_campos.md")
    assert "## Backtester Reversión diaria" in g and "SL obligatorio" in g


def test_el_sl_no_tiene_interruptor_en_la_pagina():
    s = _leer("app_backtest_reversion_diaria.py")
    assert "rd_sl_k" in s and "rd_sl_on" not in s and "sl_activo" not in s
