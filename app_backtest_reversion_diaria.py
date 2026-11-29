"""Página «Backtester Reversión diaria»: reversión a la media DIARIA (estilo Larry Connors) para índices y oro.

Página propia: no usa app_backtest.py. La lógica está en reversion_diaria.py (velas diarias desde M5, simulador propio con gaps, swap,
lote por riesgo y reglas de cuenta), el informe en informe_reversion_diaria.py y el bot en generar_bot_reversion_diaria.py.
"""
import io
import os
import re
from dataclasses import replace
from datetime import date, time as _hora

import numpy as np
import pandas as pd
import streamlit as st

import config_io as cio
import data
import engine as eng
import generar_bot as gb
import guia_html
import informe_reversion_diaria as inf
import metrics as met
import reversion_diaria as rdm
import ui_estilo as vis
import ui_guardar as ug
import ui_helpers as ui
import veredicto as vd

TIPO = "reversion_diaria"
TITULO = "Backtester: reversión a la media diaria"
S = st.session_state

MT5_ERR = ""
try:
    import MetaTrader5  # noqa: F401
    MT5_OK = True
except Exception as _e:
    MT5_OK, MT5_ERR = False, f"{type(_e).__name__}: {_e}"

ETQ_MT5, ETQ_CSV, ETQ_SINT = "MT5 directo", "CSV exportado de MT5", "Datos sintéticos (demo)"
SPREADS = {"Spread de la vela": "vela", "Ceros → mediana": "mediana", "Valor fijo": "fijo", "Sin spread": "ninguno"}
MERCADOS = {"Nasdaq 100 (contado NY)": "nq", "Oro (corte 17:00 NY)": "oro", "Otro (a mano)": None}
SETUPS = {"RSI(2) diario bajo el umbral": "rsi", "IBS bajo el umbral": "ibs", "K cierres diarios bajistas seguidos": "bajistas"}
ENTRADAS = {"A la hora de decisión (cierre provisional)": "decision", "En la apertura de la sesión siguiente": "apertura"}
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Ninguno"]


@st.cache_data(show_spinner=False)
def _csv(contenido: bytes, point: float) -> pd.DataFrame:
    return data.cargar_csv(io.BytesIO(contenido), point)


@st.cache_data(show_spinner=False)
def _sintetico(n: int, semilla: int) -> pd.DataFrame:
    return rdm.sintetico_rd(n, semilla)


@st.cache_data(show_spinner=False)
def _mt5(simbolo: str, tf: str, desde: str, hasta: str):
    return data.cargar_mt5(simbolo, tf, desde, hasta)


@st.cache_data(ttl=300, show_spinner=False)
def _simbolos_mt5() -> list:
    return data.listar_simbolos_mt5()


def _elegir_simbolo() -> str:
    """Lista desplegable con los simbolos reales del servidor (se puede escribir para filtrar). Si no se puede listar, queda el campo de texto."""
    try:
        lista = sorted(set(_simbolos_mt5()), key=lambda x: x.lower())
    except Exception:
        lista = []
    if not lista:
        return W.text_input("Símbolo", "US100", key="rd_simbolo").strip()
    previo = str(st.session_state.get("rd_simbolo", "") or "")
    if previo and previo not in lista:
        lista = [previo] + lista                                    # una configuracion guardada con un simbolo que ya no esta: se conserva a la vista
    ini = next((k for k, x in enumerate(lista) if x.upper().startswith(("US100", "NAS100", "USTEC", "NDX"))), 0)
    return str(W.selectbox("Símbolo", lista, index=ini, key="rd_simbolo", help="Son los símbolos del servidor de MT5. Escribí para filtrar (100, NAS, GOLD, XAU...).")).strip()


def _hoy() -> date:
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
    except Exception:
        return date.today()


def _min(t) -> int:
    return int(t.hour) * 60 + int(t.minute)


def _t(m: int) -> _hora:
    return _hora(int(m) // 60, int(m) % 60)


# ------------------------------------------------------------- guardar / cargar configuración (por clave de widget)
_REG = {}
_TIEMPOS = set()
if "rd_n_cfg" not in S:
    S["rd_n_cfg"] = 0
    S["rd_cfg_msg"] = None


class _W:
    """Igual que st (o un contenedor), pero cada campo con clave estable anotado en _REG para guardarlo."""
    def __init__(self, dg=st):
        self._dg = dg

    def __getattr__(self, n):
        f = getattr(self._dg, n)
        if n not in cio.TIPOS:
            return f

        def g(label, *a, key=None, **k):
            clave = key or "rd_" + cio.slug(label)
            if n == "time_input":
                _TIEMPOS.add(clave)
            v = f(label, *a, key=clave, **k)
            _REG[clave] = v
            return v
        return g


def _cargar(clave_up):
    f = S.get(clave_up)
    if f is None:
        return
    vals, err = cio.leer(f.getvalue(), TIPO)
    if err:
        S["rd_cfg_msg"] = ("error", err)
        return
    n = 0
    for k, v in vals.items():
        if k.startswith("rd_") and not k.startswith("rd_fuente"):
            if k in S.get("rd_tiempos", ()) and isinstance(v, str) and re.fullmatch(r"\d{1,2}:\d{2}", v):
                v = _hora(int(v.split(":")[0]), int(v.split(":")[1]))
            S[k] = v
            n += 1
    S["rd_n_cfg"] += 1
    S["rd_cfg_msg"] = ("ok", f"Configuración cargada ({n} campos). Los que no estaban en el archivo quedaron como de fábrica.")


def _sep():
    st.markdown('<div class="sep-filtro"></div>', unsafe_allow_html=True)


_nsub = {}


def _sub(g=""):
    _nsub[g] = _nsub.get(g, 0) + 1
    return st.container(key=f"sub_{g}{_nsub[g]}")


st.markdown(vis.css(), unsafe_allow_html=True)
W = _W()
datos, specs, avisos_datos = {}, {}, []

# ------------------------------------------------------------------ barra lateral
with st.sidebar:
    st.markdown('<div class="fte">Fuente de datos</div>', unsafe_allow_html=True)
    fuente = W.radio("Fuente de datos", [ETQ_MT5, ETQ_CSV, ETQ_SINT], index=1 if not MT5_OK else 0, label_visibility="collapsed", key="rd_fuente_datos")
    st.markdown('<div class="fte-fin"></div>', unsafe_allow_html=True)

    with st.expander("1. Instrumento y datos (velas M5)", expanded=False):
        activo = "SIMBOLO"
        try:
            if fuente == ETQ_MT5 and not MT5_OK:
                with _sub("d"):
                    st.warning("MT5 directo solo funciona corriendo la app en tu PC con Windows y el terminal abierto. Online usá un CSV exportado "
                               "con `exportar_mt5.py`." + (f"\n\nError al importar el módulo: `{MT5_ERR}`" if MT5_ERR else ""))
            elif fuente == ETQ_MT5:
                with _sub("d"):
                    activo = _elegir_simbolo()
                with _sub("d"):
                    desde = W.date_input("Desde", date(2018, 1, 1), key="rd_desde")
                    hasta = W.date_input("Hasta", _hoy(), key="rd_hasta")
                if activo and desde < hasta:
                    d_, sp_, vacios = _mt5(activo, "M5", str(desde), str(hasta))
                    datos[activo], specs[activo] = d_, sp_
                    if vacios:
                        avisos_datos.append(f"{activo}: {vacios} tramos de descarga vinieron vacíos.")
            elif fuente == ETQ_CSV:
                with _sub("d"):
                    archivos = st.file_uploader("Archivo CSV de velas M5 (un símbolo)", type=["csv", "txt"], accept_multiple_files=False)
                with _sub("d"):
                    point = W.number_input("Point del símbolo (solo si el CSV no trae columna 'point')", value=0.01, format="%.5f", key="rd_point")
                if archivos is not None:
                    activo = ui.simbolo_desde_archivo(archivos.name)
                    datos[activo] = _csv(archivos.getvalue(), point)
            else:
                with _sub("d"):
                    activo = "SINT-NQ"
                    datos[activo] = _sintetico(W.slider("Días de demo", 600, 3000, 1500, 100, key="rd_dias_demo"), 1)
                    st.caption("Serie inventada en el horario de Nueva York (servidor GMT+2). Solo para probar la pantalla.")
        except (data.ErrorDatos, ValueError, KeyError) as e:
            st.error(str(e))
            datos, specs = {}, {}
        with _sub("d"):
            offset = W.number_input("Desfase del servidor en invierno (GMT+N)", -12.0, 14.0, 2.0, 1.0, key="rd_offset",
                                    help="Hora de las velas del servidor respecto de UTC en invierno (GMT+2 → 2). Con la opción de abajo suma 1 hora durante el "
                                         "horario de verano de EE.UU. Es lo que ubica la sesión de la bolsa. Medilo con el mercado abierto.")
            dst = W.checkbox("El servidor suma 1 h con el horario de verano de EE.UU.", True, key="rd_dst")

    with st.expander("2. Mercado y sesión (hora local de la bolsa)", expanded=False):
        with _sub():
            merc = W.selectbox("Mercado", list(MERCADOS), key="rd_mercado",
                               help="Índices de EE.UU.: contado 09:30-16:00 de Nueva York. Oro: corte diario a las 17:00 de Nueva York. «Otro»: definí la sesión a mano.")
        pre = MERCADOS[merc]
        pp = rdm.PRESETS[pre] if pre else {"rd_inicio": 9 * 60 + 30, "rd_largo": 390, "rd_tolerancia": 1.0, "rd_tz": "America/New_York"}
        with _sub():
            tz = W.text_input("Zona horaria de la bolsa", pp["rd_tz"], key=f"rd_tz_{pre}")
            ini = W.time_input("Inicio de la sesión", _t(pp["rd_inicio"]), key=f"rd_ini_{pre}", step=300)
            largo = W.number_input("Largo de la sesión (minutos)", 60, 1440, int(pp["rd_largo"]), 30, key=f"rd_largo_{pre}")
        _sep()
        with _sub():
            antes = W.number_input("Decidir X minutos antes del cierre de la sesión", 5, 120, 10, 5, key="rd_antes",
                                   help="La señal se calcula con la vela M5 que cierra X minutos antes del fin de la sesión (10 = las 15:50 en un índice de EE.UU.) "
                                        "y se entra a ese precio. Nunca se usa el cierre final del día.")
            tol = W.slider("Velas mínimas para que el día cuente (%)", 80, 100, int(round(pp["rd_tolerancia"] * 100)), 1, key=f"rd_tol_{pre}",
                           help="Un día con menos velas que esa fracción de las esperadas (feriado, cierre anticipado, hueco) se salta y se cuenta aparte.") / 100.0

    with st.expander("3. Señal de entrada", expanded=False):
        with _sub():
            ent_modo = ENTRADAS[W.radio("Cuándo se entra", list(ENTRADAS), key="rd_entrada_modo",
                                        help="A la hora de decisión: se usa el cierre provisional del día y se entra a ese mismo precio (más el spread). "
                                             "En la apertura siguiente: la señal sale con el día ya cerrado y se entra en la primera vela de la sesión que sigue.")]
        _sep()
        with _sub():
            sma_t = W.slider("SMA de tendencia (largos: cierre por encima)", 100, 250, 200, 10, key="rd_sma_tend")
            cortos = W.checkbox("Operar también cortos (espejo)", False, key="rd_cortos", help="Apagado por defecto. Con cortos el filtro es cierre por debajo de la SMA y el setup se espeja.")
        _sep()
        with _sub():
            setup = SETUPS[W.radio("Setup (uno solo)", list(SETUPS), key="rd_setup")]
            rsi_u = W.slider("Umbral del RSI(2)", 2.0, 25.0, 10.0, 1.0, key="rd_rsi_umbral") if setup == "rsi" else 10.0
            ibs_u = W.slider("Umbral del IBS", 0.05, 0.5, 0.2, 0.05, key="rd_ibs_umbral") if setup == "ibs" else 0.2
            k_baj = int(W.number_input("Cierres bajistas seguidos (K)", 1, 10, 3, 1, key="rd_k_baj")) if setup == "bajistas" else 3
        _sep()
        with _sub():
            conf5 = W.checkbox("Confirmar con cierre por debajo de la SMA(5)", False, key="rd_conf5")

    with st.expander("4. Salidas y stop loss", expanded=False):
        with _sub():
            ex_sma = W.checkbox("Salir cuando el cierre supera la SMA de salida", True, key="rd_ex_sma")
            sma_s = int(W.selectbox("SMA de salida", [3, 5, 10], index=1, key="rd_sma_salida")) if ex_sma else 5
            ex_rsi = W.checkbox("Salir cuando el RSI(2) supera el umbral de salida", False, key="rd_ex_rsi")
            rsi_s = W.slider("Umbral del RSI(2) de salida", 55.0, 95.0, 70.0, 5.0, key="rd_rsi_salida") if ex_rsi else 70.0
            if not (ex_sma or ex_rsi):
                st.error("Elegí al menos una salida por señal.")
        _sep()
        with _sub():
            dias_max = int(W.slider("Máximo de días hábiles abierta", 3, 10, 5, 1, key="rd_dias_max"))
        _sep()
        with _sub():
            sl_k = W.slider("Stop loss: k × ATR(14) diario", 1.0, 3.0, 2.0, 0.1, key="rd_sl_k",
                            help="OBLIGATORIO: no se puede apagar. Se controla vela por vela, de día y de noche. Si una vela abre más allá del SL, sale a la apertura (gap).")
            st.caption("El SL no se puede desactivar.")
            tp_r = W.number_input("TP en R (0 = sin TP, como hace Connors)", 0.0, 20.0, 0.0, 0.5, key="rd_tp_r")
        _sep()
        with _sub():
            no_mant = W.checkbox("No mantener el fin de semana", True, key="rd_no_mantener",
                                 help="El último día de la semana se cierra a la hora de decisión y ese día no se abre ninguna operación.")

    with st.expander("5. Swap y lotes", expanded=False):
        with _sub():
            sw_l = W.number_input("Swap largo (US$ por lote por noche; negativo = cobra)", value=0.0, step=0.5, key="rd_swap_largo")
            sw_c = W.number_input("Swap corto (US$ por lote por noche)", value=0.0, step=0.5, key="rd_swap_corto")
            tri = DIAS.index(W.selectbox("Swap triple el día", DIAS, index=2, key="rd_triple"))
            roll = W.time_input("Hora del rollover (Nueva York)", _t(17 * 60), key="rd_rollover", step=300,
                                help="El swap se cobra por cada rollover Lun-Vie que la posición atraviesa; el día elegido cuenta triple.")
        _sep()
        vu_def = 1.0
        _sp = specs.get(activo)
        if _sp:
            vu_def = float(_sp["tick_value"]) / float(_sp["tick_size"])
        with _sub():
            vu = W.number_input("US$ por 1,00 de precio y por lote", 0.0001, None, float(vu_def), 0.5, key=f"rd_vu_{activo}",
                                help="Cuánto gana o pierde 1 lote cuando el precio se mueve 1,00. Se lee de MT5 si hay conexión; si no, cargalo a mano.")
            lmodo = W.radio("Lote", ["Fijo", "Riesgo fijo en US$"], key="rd_lote_modo")
            lotes = W.number_input("Lotes", 0.01, None, 1.0, 0.1, key="rd_lotes") if lmodo == "Fijo" else 1.0
            riesgo = W.number_input("Riesgo por operación (US$)", 1.0, None, 100.0, 10.0, key="rd_riesgo_usd") if lmodo != "Fijo" else 100.0
            lote_min = W.number_input("Lote mínimo del broker", 0.001, None, 0.01, 0.01, format="%.3f", key="rd_lote_min")
            lote_paso = W.number_input("Paso de lote del broker", 0.001, None, 0.01, 0.01, format="%.3f", key="rd_lote_paso")
            comis = W.number_input("Comisión por lote y operación (US$)", 0.0, None, 0.0, 0.5, key="rd_comision")

    with st.expander("6. Reglas de cuenta", expanded=False):
        with _sub():
            reglas = W.checkbox("Aplicar las reglas de la cuenta", False, key="rd_reglas",
                                help="Límites de pérdida diaria y total, protección del SL, riesgo máximo por operación y pausa tras una pérdida (mismas reglas que las otras páginas).")
        if reglas:
            with _sub():
                capital = W.number_input("Capital (US$)", 100.0, None, 100000.0, 1000.0, key="rd_capital")
                p_dia = W.number_input("Pérdida diaria máxima (%)", 0.0, 100.0, 5.0, 0.5, key="rd_perd_dia")
                m_dia = W.selectbox("Modo del límite diario", ["trailing", "estatico"], key="rd_modo_dia")
                p_tot = W.number_input("Pérdida total máxima (%)", 0.0, 100.0, 10.0, 0.5, key="rd_perd_tot")
                m_tot = W.selectbox("Modo del límite total", ["estatico", "trailing"], key="rd_modo_tot")
                colchon = W.number_input("Colchón de seguridad (%)", 0.0, 10.0, 0.5, 0.1, key="rd_colchon")
                prot = W.checkbox("Protección del SL (no abrir si el SL rompe un límite)", True, key="rd_proteger")
            with _sub():
                ro_on = W.checkbox("Riesgo máximo por operación", False, key="rd_riesgo_op_on")
                ro_pct = W.number_input("Máximo por operación (% del capital)", 0.01, 100.0, 1.0, 0.1, key="rd_riesgo_op_pct") if ro_on else 1.0
                pa_on = W.checkbox("Pausa tras una operación perdedora", False, key="rd_pausa_on")
                pa_min = W.number_input("Minutos sin operar", 1.0, None, 1440.0, 60.0, key="rd_pausa_min") if pa_on else 60.0
        else:
            capital, p_dia, m_dia, p_tot, m_tot, colchon, prot, ro_on, ro_pct, pa_on, pa_min = 0.0, 5.0, "trailing", 10.0, "estatico", 0.5, True, False, 1.0, False, 60.0

    with st.expander("7. Noticias", expanded=False):
        with _sub():
            noti_on = W.checkbox("No abrir cerca de una noticia de alto impacto", False, key="rd_noti_on",
                                 help="Detecta las noticias por velas grandes a las 8:30 / 10:00 / 14:00 / 14:30 de Nueva York. Solo bloquea entradas.")
            noti_min = W.number_input("Minutos antes y después", 1.0, 120.0, 6.0, 1.0, key="rd_noti_min") if noti_on else 6.0

    with st.expander("8. Costos", expanded=False):
        with _sub():
            spread = SPREADS[W.selectbox("Spread", list(SPREADS), key="rd_spread")]
            spread_fijo = W.number_input("Spread fijo (unid. de precio)", 0.0, None, 0.3, key="rd_spread_fijo") if spread == "fijo" else 0.0
        _sep()
        with _sub():
            costo_extra = W.number_input("Costo extra por operación (unid. de precio)", 0.0, None, 0.0, key="rd_costo_extra")

    with st.expander("9. Control de sobreajuste", expanded=False):
        oos = W.slider("Out-of-sample reservado (%)", 10, 50, 30, 5, key="rd_oos")
        azar_n = W.number_input("Repeticiones del azar", 20, 500, 100, 20, key="rd_azar_n")
        min_ops = W.number_input("Operaciones mínimas por celda de la grilla", 5, 200, 30, 5, key="rd_min_ops")

    st.markdown('<div class="fte">Configuración</div>', unsafe_allow_html=True)
    S["rd_tiempos"] = set(_TIEMPOS)
    _guardables = {k: v for k, v in _REG.items() if not k.startswith("rd_fuente") and isinstance(v, (bool, int, float, str, _hora))}
    _cfg_bytes = cio.a_bytes(TIPO, {**_guardables, "_ref_fecha": date.today().isoformat()})
    with st.container(key="cfg_guardar"):
        ug.render(vis.TEMAS[vis.TEMA], "ACPTester_config_REVERSION_DIARIA.json", _cfg_bytes)
    _k_up = f"rd_cfg_up_{S['rd_n_cfg']}"
    with st.container(key="cfg_cargar"):
        st.file_uploader("Cargar configuración", type=["json"], key=_k_up, on_change=_cargar, args=(_k_up,), label_visibility="collapsed")
    _m = S.get("rd_cfg_msg")
    if _m:
        (st.success if _m[0] == "ok" else st.error)(_m[1])
        S["rd_cfg_msg"] = None


def construir():
    """(Config, ConfigRD) con los valores de la barra lateral."""
    cfg = eng.Config(servidor_offset_horas=float(offset), servidor_dst_eeuu=bool(dst), spread=spread, spread_fijo=float(spread_fijo), costo_extra=float(costo_extra),
                     reglas_activas=bool(reglas), capital=float(capital), usd_por_unidad=float(vu * (lotes if lmodo == "Fijo" else 1.0)),
                     perd_dia_pct=float(p_dia), perd_dia_modo=m_dia, perd_tot_pct=float(p_tot), perd_tot_modo=m_tot, colchon_pct=float(colchon), proteger_sl=bool(prot),
                     riesgo_op_activo=bool(ro_on), riesgo_op_pct=float(ro_pct), pausa_activa=bool(pa_on), pausa_min=float(pa_min),
                     noticias_activo=bool(noti_on), noticias_min=float(noti_min), noticias_cerrar_r=None, lote_min=float(lote_min), lote_paso=float(lote_paso))
    rd = rdm.ConfigRD(rd_tz=tz, rd_inicio=_min(ini), rd_largo=int(largo), rd_antes_min=int(antes), rd_tolerancia=float(tol), rd_entrada=ent_modo,
                      rd_setup=setup, rd_rsi_umbral=float(rsi_u), rd_ibs_umbral=float(ibs_u), rd_k_bajistas=int(k_baj), rd_sma_tend=int(sma_t), rd_conf_sma5=bool(conf5),
                      rd_cortos=bool(cortos), rd_salida_sma=bool(ex_sma), rd_sma_salida=int(sma_s), rd_salida_rsi=bool(ex_rsi), rd_rsi_salida=float(rsi_s),
                      rd_dias_max=int(dias_max), rd_sl_k=float(sl_k), rd_tp_r=float(tp_r), rd_no_mantener=bool(no_mant), rd_swap_largo=float(sw_l), rd_swap_corto=float(sw_c),
                      rd_triple_dia=int(tri) if tri < 5 else -1, rd_roll_min=_min(roll), rd_lote_modo="fijo" if lmodo == "Fijo" else "riesgo", rd_lotes=float(lotes),
                      rd_riesgo_usd=float(riesgo), rd_vu_lote=float(vu), rd_comision_lote=float(comis))
    return cfg, rd


def html(x):
    st.html(x)


# ------------------------------------------------------------------ cuerpo
if not datos:
    html(vis.banda_titulo(TITULO, "Compra pullbacks de corto plazo dentro de una tendencia alcista y sale con el rebote: un día a la vez.", []))
    html(vis.tarjeta("Para empezar", "<div class='note' style='font-size:.9rem'>Cargá velas M5 en la barra lateral (el CSV exportado de MT5 sirve online). "
                     "Para probar la pantalla sin datos reales, elegí <b>Datos sintéticos (demo)</b>.</div>"))
    st.stop()
for av in avisos_datos:
    st.warning(av)
df = datos[activo]
cal = data.calidad(df)
S.setdefault("rd_contador", met.ContadorPruebas())
html(vis.banda_titulo(TITULO, "Mide si el rebote tras la caída tiene ventaja demostrable. Con pocas operaciones por año, el veredicto suele quedar «no concluyente»: es lo honesto.",
                      [("Símbolo", activo), ("Pruebas en la sesión", S["rd_contador"].n)]))
k1, k2, k3, k4 = st.columns(4)
with k1:
    html(vis.kpi("Velas analizadas", vis.n(cal["velas"], 0), "velas M5", vis.VIOLETA))
with k2:
    html(vis.kpi("Rango real", cal["primera"][:10], "hasta " + cal["ultima"][:10], vis.INDIGO))
with k3:
    html(vis.kpi("Spread en 0", f"{vis.n(cal['spread_cero_pct'], 1)}%", "de las velas (spread no registrado)", vis.ROSA if cal["spread_cero_pct"] > 20 else vis.INDIGO))
with k4:
    html(vis.kpi("Mayor hueco", f"{vis.n(cal['mayor_hueco_dias'], 1)} d", f"{cal['huecos_mas_de_4d']} huecos de más de 4 días", vis.ROSA if cal["huecos_mas_de_4d"] else vis.INDIGO))

st.write("")
with st.container(key="fila_bt"):
    b1, b2, b3, b4 = st.columns(4)
slot_descarga = b4.empty()
correr = b1.button("Correr backtest", type="primary")
grilla_btn = b2.button("Grilla de robustez (81 pruebas)", help="Corre sola las 81 combinaciones (umbral, SMA de tendencia, SMA de salida, k del SL) y marca las zonas estables. Cada una cuenta como una prueba.")
if correr:
    try:
        cfg, rd = construir()
        with ui.cargando("Calculando..."):
            r = rdm.evaluar_rd(df, cfg, rd, oos / 100, int(azar_n), 42, S["rd_contador"])
            meses = max((df.index[-1] - df.index[0]).days / 30.44, 1.0)
            ver = vd.evaluar_veredicto(r, cfg, meses, usd_por_R=None, capital=float(capital) if reglas else 0.0, limite_pct=float(p_tot) or 10.0, pruebas=S["rd_contador"].n)
        S["rd_res"] = (r, cfg, rd, activo, {"tf": "M5", "desde": str(df.index[0])[:10], "hasta": str(df.index[-1])[:10]}, ver)
        S["rd_grilla"] = None
    except (ValueError, data.ErrorDatos) as e:
        st.error(str(e))
if grilla_btn:
    try:
        cfg, rd = construir()
        barra = st.progress(0.0, text="Corriendo 81 combinaciones...")
        g = rdm.grilla_rd(df, cfg, rd, oos / 100, S["rd_contador"], int(min_ops), lambda f: barra.progress(min(f, 1.0)))
        barra.empty()
        S["rd_grilla"] = (g, rd)
    except (ValueError, data.ErrorDatos) as e:
        st.error(str(e))

paq = S.get("rd_res")


def _descarga():
    if not paq:
        slot_descarga.button("Descargar análisis (IA)", disabled=True, use_container_width=True, key="dl_ia_off", help="Corré el backtest para poder descargar el análisis.")
        return
    r_, cfg_, rd_, act_, meta_, ver_ = paq
    try:
        g_ = (S.get("rd_grilla") or (None,))[0]
        md, ops, rs = inf.informe(r_, cfg_, rd_, act_, meta_, ver_, g_)
        z = inf.zip_informe(md, ops, rs)
    except Exception as e:
        slot_descarga.button("Descargar análisis (IA)", disabled=True, use_container_width=True, key="dl_ia_err", help=f"No se pudo armar el informe: {e}")
        return
    slot_descarga.download_button("Descargar análisis (IA)", z, file_name=f"ACPTester_REVERSION_DIARIA_{act_}_{date.today():%Y%m%d}.zip", mime="application/zip",
                                  use_container_width=True, key="dl_ia", help="ZIP con la estrategia, los parámetros y todos los resultados, más las operaciones una por una.")


# ------------------------------------------------------------- bot (barra lateral)
with st.sidebar:
    with _sub():
        st.markdown('<div class="fte">Bot para MT5</div>', unsafe_allow_html=True)
        try:
            import generar_bot_reversion_diaria as gbrd
            _cfg_b, _rd_b = construir()
            _nom = W.text_input("Nombre del bot", "", key="rd_nombre_bot", max_chars=40, help="Nombre del archivo .mq5. Vacío: automático.")
            _ver_b = paq[5] if (paq and paq[1] == _cfg_b and paq[2] == _rd_b and paq[3] == activo) else None
            _mot = "Con datos sintéticos no se genera bot." if fuente == ETQ_SINT else gb.motivo_rechazo(_ver_b, "M5")
            if _mot:
                with st.container(key="bot_gen"):
                    st.button("⚙️ Generar bot (.mq5)", disabled=True, use_container_width=True)
                st.caption(_mot)
            else:
                _mq5 = gbrd.generar_mq5_reversion_diaria(_cfg_b, _rd_b, activo, "M5", _ver_b, capital=float(capital), limite_pct=float(p_tot) or 10.0, nombre=_nom,
                                                         lote_min=float(lote_min), lote_paso=float(lote_paso))
                with st.container(key="bot_gen"):
                    st.download_button("⚙️ Generar bot (.mq5)", _mq5.encode("utf-8"), file_name=gb.nombre_archivo(activo, "M5", _nom), mime="text/plain", use_container_width=True)
                st.caption("Veredicto del backtest: " + _ver_b["titulo"] + ". El bot arma las velas diarias desde las velas M5 del gráfico igual que el backtest, opera solo y con parámetros "
                           "fijos. Compilalo en MetaEditor (F7) y probalo en demo. Activá las notificaciones push en MT5.")
        except (ValueError, RuntimeError, OSError, ImportError) as e:
            st.caption("No se puede generar el bot: " + str(e))
    _sep()
    with _sub():
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "guia_campos.md"), encoding="utf-8") as f_:
                _guia = guia_html.convertir(f_.read(), "Guía de cada campo", TITULO)
            with st.container(key="guia_dl"):
                st.download_button("📖 Guía de cada campo", _guia.encode("utf-8"), file_name="Guia_de_cada_campo.html", mime="text/html", use_container_width=True, key="dl_guia")
        except OSError:
            st.caption("No se encontró guia_campos.md junto a la app.")

_descarga()

if not paq:
    html(vis.tarjeta("Cómo leerlo", "<div class='note' style='font-size:.9rem'>Elegí los parámetros en la barra lateral y tocá <b>Correr backtest</b>. "
                     "Verás el veredicto, los tramos in-sample / out-of-sample, la comparación contra el azar, los gaps, el swap y las reglas de cuenta.</div>"))
    st.stop()

r, cfg_u, rd_u, act_u, meta_u, ver = paq
t, tr = r["tabla"], r["trades"]
tt, ti, to = t.loc["Todo"], t.loc["In-sample"], t.loc["Out-of-sample"]
html(vis.veredicto_caja("Veredicto", ver["titulo"], f"<div>{ver['siguiente_paso']}</div>", ver["nivel"]))
for a in r["avisos"]:
    st.warning(a)

c1, c2, c3, c4 = st.columns(4)
with c1:
    html(vis.kpi("Operaciones", vis.n(tt["resueltas"], 0), f"{int(to['resueltas'])} en out-of-sample", vis.VIOLETA))
with c2:
    html(vis.kpi("Expectativa", vis.n(tt["exp_R"], 3, True) + " R", f"out-of-sample {vis.n(to['exp_R'], 3, True)} R", vis.AZUL if tt["exp_R"] > 0 else vis.ROSA))
with c3:
    html(vis.kpi("Caída máxima", vis.n(tt["maxDD_R"], 1) + " R", f"R total {vis.n(tt['R_total'], 1, True)}", vis.INDIGO))
with c4:
    html(vis.kpi("Mejor que el azar", "–" if tt["mejor_que_%azar"] != tt["mejor_que_%azar"] else f"{vis.n(tt['mejor_que_%azar'], 0)}%", "de las entradas al azar (mismo SL y días de permanencia)", vis.INDIGO))

html(vis.titulo_seccion("Resultados por tramo", "Todo / In-sample / Out-of-sample (exp_R es neto: spread, costo extra, comisión y swap)"))
cols = [c for c in ("resueltas", "TP", "SL", "abiertas", "exp_R", "exp_R_sinswap", "R_total", "maxDD_R", "racha_SL", "azar_exp_R", "mejor_que_%azar", "cruces", "tomados", "ignoradas") if c in t.columns]
html(vis.tabla_df(t[cols], dec=3, nombre_indice="Tramo"))

cerr = tr[tr["res"] != "ABIERTA"] if len(tr) else tr
colA, colB = st.columns(2)
with colA:
    if len(cerr):
        acum = list(cerr["R"].cumsum())
        pos_oos = int((cerr["i"] < r["corte"]).sum())
        html(vis.tarjeta("Equity acumulada (R)", vis.curva_equity(acum, str(cerr["fecha_entrada"].iloc[0])[:10], str(cerr["fecha_salida"].iloc[-1])[:10], pos_oos=pos_oos),
                         "La línea vertical marca donde empieza el out-of-sample.", min_alto=400))
    else:
        html(vis.tarjeta("Equity acumulada (R)", "<div class='note'>Sin operaciones.</div>", min_alto=400))
with colB:
    e = r["embudo"]
    cn = r["contadores"]
    pasos = [("Sesiones con velas", e["sesiones"]), ("Días válidos", e["validas"]), ("Señales", cn["señales"]), ("Operaciones tomadas", cn["tomadas"]), ("Cerradas con resultado", int(tt["resueltas"]))]
    html(vis.tarjeta("Embudo de días y señales", vis.embudo(pasos),
                     f"Incompletos (cierre anticipado, huecos): {e['incompletas'] + e['sin_decision']}. Feriados o días sin datos: {e['sin_datos']}. Se saltan y no cuentan como día.", min_alto=400))

pr = r["propias"]["Todo"]
html(vis.titulo_seccion("Gaps, swap y tiempo abierta", "Métricas propias de la estrategia (tramo «Todo»)"))
g1, g2, g3, g4 = st.columns(4)
with g1:
    html(vis.kpi("Días promedio abierta", "–" if pr["dias_prom"] != pr["dias_prom"] else vis.n(pr["dias_prom"], 2), f"{vis.n(pr['pct_tiempo'], 1)}% de las velas con posición", vis.VIOLETA))
with g2:
    html(vis.kpi("Cerradas por gap", vis.n(pr["gap_n"], 0), f"{vis.n(pr['gap_extra_R'], 2)} R de pérdida de más (≈ US${vis.n(pr['gap_extra_usd'], 0)})", vis.ROSA if pr["gap_n"] else vis.INDIGO))
with g3:
    html(vis.kpi("Noches abiertas", vis.n(pr["noches"], 0), f"swap total US${vis.n(pr['swap_total'], 2)}", vis.INDIGO))
with g4:
    html(vis.kpi("Swap por operación", "–" if pr["swap_por_op"] != pr["swap_por_op"] else f"US${vis.n(pr['swap_por_op'], 2)}", "si es 0, cargá el swap del broker en el menú 5", vis.INDIGO))
mot = pr.get("por_motivo", {})
nombres = {"senal": "Por señal de salida", "tiempo": "Por tiempo máximo", "sl": "Por stop loss", "gap": "Por gap (a la apertura)", "finde": "Por cierre de fin de semana", "tp": "Por TP", "limite": "Por límite de la cuenta"}
if mot:
    html(vis.tarjeta("Cómo se cerraron las operaciones", vis.barras_divergentes([(nombres.get(k, k), float(v), vis.INDIGO) for k, v in mot.items()], dec=0)))

if len(r["por_anio"]):
    html(vis.titulo_seccion("Resultados por año", "Operaciones, expectativa y R total"))
    html(vis.tabla_df(r["por_anio"][["operaciones", "WR_resultado", "exp_R", "R_total"]], dec=3, nombre_indice="Año"))

if r.get("cuenta"):
    cu = r["cuenta"]
    html(vis.titulo_seccion("Reglas de la cuenta", "Qué hicieron los límites y controles (tramo «Todo»)"))
    h1, h2, h3, h4 = st.columns(4)
    with h1:
        html(vis.kpi("Balance final", f"US${vis.n(cu['balance_final'], 0)}", f"mínimo US${vis.n(cu['balance_min'], 0)}", vis.INDIGO))
    with h2:
        html(vis.kpi("Peor día", f"US${vis.n(cu['peor_dia_usd'], 0)}", f"{cu['dias_bloqueados']} días bloqueados", vis.ROSA if cu["dias_bloqueados"] else vis.INDIGO))
    with h3:
        html(vis.kpi("Señales salteadas", vis.n(cu["saltadas_dia"] + cu["saltadas_pausa"] + cu["saltadas_riesgo"] + cu["saltadas_proteccion"], 0), "por límite diario, pausa, riesgo o protección", vis.VIOLETA))
    with h4:
        html(vis.kpi("Cuenta quemada", "Sí" if cu["quemada"] else "No", f"cierres forzados por el límite: {cu['forzadas']}", vis.ROSA if cu["quemada"] else vis.AZUL))
if r["descartes"]:
    st.caption("Señales no tomadas: " + ", ".join(f"{k.replace('saltadas_', '').replace('_', ' ')}: {v}" for k, v in r["descartes"].items()))

gr = S.get("rd_grilla")
if gr:
    g, rd_g = gr
    est = g[g["estable"]]
    html(vis.titulo_seccion("Grilla de robustez", f"81 combinaciones (cada una cuenta como una prueba). Zonas estables: {len(est)}. Importa la zona, no el mejor valor aislado."))
    if len(est):
        html(vis.tarjeta("Celdas estables", vis.tabla_df(est.sort_values("exp_R_OOS", ascending=False).drop(columns=["estable"]), dec=3, max_filas=40),
                         "Ganan in-sample y out-of-sample y la mayoría de sus vecinas (un paso en un eje) también."))
    else:
        html(vis.tarjeta("Sin zonas estables", "<div class='note'>Ninguna combinación gana en ambos tramos con vecinas que también ganen. Es un resultado, no un error.</div>"))
    with st.expander("Ver las 81 combinaciones"):
        html(vis.tabla_df(g.sort_values("exp_R_OOS", ascending=False), dec=3, max_filas=81, max_alto=520))
