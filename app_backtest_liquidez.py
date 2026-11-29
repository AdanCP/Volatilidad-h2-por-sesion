"""Página «Backtester Liquidez»: toma de liquidez (liquidity sweep) en la apertura de una bolsa.

No duplica código: define el tipo de estrategia y ejecuta app_backtest.py, que se adapta a TIPO_MEDIA (como las páginas de SMA y Ruptura).
"""
import os
import runpy

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_backtest.py"),
               init_globals={"TIPO_MEDIA": "liquidez"}, run_name="__main__")
