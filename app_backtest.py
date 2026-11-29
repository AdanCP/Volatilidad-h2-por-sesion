"""Interfaz Streamlit del backtester de cruce de medias (EMA o SMA) con filtros opcionales.

La misma pantalla sirve para dos paginas: la de EMA (app_backtest.py) y la de SMA (app_backtest_sma.py, que define
TIPO_MEDIA = "sma" antes de ejecutar este archivo). La de SMA suma el modo "precio cruza una sola media".

Usa solo los módulos del backtester (data, engine, metrics, ui_helpers). No toca app.py ni los bots.

Fuentes de datos:
  - MT5 directo: solo corriendo la app EN TU PC con Windows, con el terminal abierto
    (pip install MetaTrader5 y streamlit run app_backtest.py). Elegís símbolos por familia.
  - CSV exportado de MT5: sirve online (Render). Generalos con exportar_mt5.py; podés subir
    varios archivos, uno por símbolo.
  - Datos sintéticos: solo para probar la interfaz.
"""
import io
import os
from datetime import date, time as _hora

import numpy as np
import pandas as pd
import streamlit as st

import data
import engine as eng
import config_io as cio
import exportar_ia as xia
import generar_bot as gb
import generar_bot_ruptura as gbr
import generar_bot_liquidez as gbl
import metrics as met
import noticias as noticias_mod
import retiros as ret
import reversion as rev_mod
import ruptura as rup_mod
import liquidez as liq_mod
from dataclasses import replace as replace_cfg
import ui_estilo as vis
import veredicto as vd
import ui_helpers as ui
import pdf_pantalla
import guia_html
import streamlit.components.v1 as components
import sessions as sesmod
import ui_guardar as ug

TIPO = globals().get("TIPO_MEDIA", "ema")       # "sma" lo define app_backtest_sma.py antes de ejecutar este archivo
ES_SMA = TIPO == "sma"
ES_LIQ = TIPO == "liquidez"                      # «Backtester Liquidez»: toma de liquidez en la apertura (app_backtest_liquidez.py)
ES_RUP = TIPO == "ruptura"                       # «Backtester Ruptura»: ruptura del rango de apertura de Nueva York (app_backtest_ruptura.py)
ES_ESP = ES_RUP or ES_LIQ                       # estrategias que no usan medias (ruptura y liquidez): sin pullback, reentrada, salida por cruce ni reversión
MEDIA = TIPO.upper()                            # "EMA" o "SMA", para los textos
_PFX = "" if TIPO == "ema" else TIPO + "_"


class _Estado:
    """Estado de ESTA página: las dos páginas de backtester no comparten resultados. El contador de pruebas sí es único."""
    def _k(self, k):
        return k if k == "contador" else _PFX + k

    def setdefault(self, k, v):
        return st.session_state.setdefault(self._k(k), v)

    def get(self, k, d=None):
        return st.session_state.get(self._k(k), d)

    def __getattr__(self, k):
        return st.session_state[self._k(k)]

    def __setattr__(self, k, v):
        st.session_state[self._k(k)] = v


estado = _Estado()

MT5_ERR = ""
try:
    import MetaTrader5  # noqa: F401
    MT5_OK = True
except Exception as _e:        # no solo ImportError: un numpy incompatible o una DLL que falta también lo impiden
    MT5_OK = False
    MT5_ERR = f"{type(_e).__name__}: {_e}"

SPREADS = {"Spread de la vela": "vela", "Ceros → mediana": "mediana",
           "Valor fijo": "fijo", "Sin spread": "ninguno"}
DIRECCIONES = {"Largos y cortos": "ambas", "Solo largos": "largos", "Solo cortos": "cortos"}
ALTO_ANILLOS = 284        # alto (px) de las cuatro tarjetas de la fila de anillos, para que queden alineadas
ALTO_FILA = 400          # alto mínimo (px) de las tarjetas «Expectativa por año» y «Embudo», para que queden iguales
SESIONES = ["Tokio", "Londres", "Nueva York"]
COLS_TABLA = ["resueltas", "TP", "SL", "abiertas", "ambiguas", "%TP", "%equilibrio", "exp_R",
              "R_total", "maxDD_R", "racha_SL", "azar_exp_R", "mejor_que_%azar",
              "cruces", "tomados", "ignoradas"]
SL_ATR, SL_PCT, SL_USD = "Múltiplo de ATR", "% del precio", "Dólares fijos"
SL_EMA_CRUCE, SL_EMA_PRECIO = "Distancia al cruce de medias", "Distancia a la media"
SL_EMA = SL_EMA_CRUCE
TP_RR, TP_USD = "Ratio R:R", "Dólares fijos"
ETQ_MT5 = "MT5 directo"
_ETQ_MT5_VIEJAS = ("MT5 directo (FTMO)", "MT5 directo (solo en tu PC con Windows)")   # etiquetas de versiones anteriores
ETQ_CSV = "CSV exportado de MT5"
ETQ_SINT = "Datos sintéticos (demo)"


@st.cache_data(show_spinner=False)
def _csv(contenido: bytes, point: float) -> pd.DataFrame:
    return data.cargar_csv(io.BytesIO(contenido), point)


@st.cache_data(show_spinner=False)
def _sintetico(n: int, tendencia: float, semilla: int) -> pd.DataFrame:
    return data.sintetico(n=n, tendencia=tendencia, seed=semilla)


def _hoy() -> date:
    """El día en que se ejecuta (hora de Argentina: en Render el reloj del servidor va en UTC y se adelantaría un día)."""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
    except Exception:                       # Windows sin tzdata: se usa el reloj de la PC
        return date.today()


@st.cache_data(show_spinner=False)
def _mt5(simbolo: str, tf: str, desde: str, hasta: str):
    return data.cargar_mt5(simbolo, tf, desde, hasta)


@st.cache_data(ttl=300, show_spinner=False)
def _simbolos_mt5() -> list:
    return data.listar_simbolos_mt5()


TITULO_PAGINA = ("Backtester: ruptura del rango de apertura" if ES_RUP else
                 "Backtester: toma de liquidez en la apertura" if ES_LIQ else
                 "Backtester: SMA con filtros" if ES_SMA else "Backtester: cruce de EMAs con filtros")
estado.setdefault("contador", met.ContadorPruebas())
estado.setdefault("res", None)
estado.setdefault("comp", None)
estado.setdefault("abl", None)
estado.setdefault("vista", "bt")      # pantalla: bt = backtest, abl = ablación, comp = comparación

estado.setdefault("cfg_cargada", {})   # valores de la configuración cargada desde archivo (clave del campo -> valor)
estado.setdefault("cfg_n", 0)          # cambia con cada carga: renueva el selector de archivo
estado.setdefault("cfg_wk", {})        # clave del campo -> clave interna del widget (para limpiar al cargar)
estado.setdefault("cfg_msg", None)

# ------------------------------------------------- guardar / cargar configuración
# Los campos de las secciones 3 a 7 pasan por _W: cada uno recibe una clave estable (derivada de su título), se anota su
# valor en _REG para guardarlo, y si hay una configuración cargada se usa su valor como valor inicial.
_CARGADA = estado.get("cfg_cargada") or {}
_REG, _WK, _VISTOS = {}, {}, {}


def _wk(clave):
    """Clave interna del widget. Lleva el número de carga: al cargar una configuración cambia, y Streamlit trata a todos
    los campos como nuevos (con el valor del archivo como valor inicial)."""
    return f"cfg{estado.cfg_n}_{_PFX}{clave}"


def _sv(clave):
    """Valor actual de un campo; si todavía no se dibujó (recién cargada una configuración), el cargado."""
    return st.session_state.get(_wk(clave), _CARGADA.get(clave))


def _clave_unica(label):
    base = cio.slug(label)
    _VISTOS[base] = _VISTOS.get(base, 0) + 1
    return base if _VISTOS[base] == 1 else f"{base}_{_VISTOS[base]}"


def _envolver(dg, tipo):
    f = getattr(dg, tipo)

    def g(label, *a, **k):
        clave = k.get("key") or _clave_unica(label)
        wk = _wk(clave)
        k0 = {**k, "key": wk}
        a1, k1, cambio = a, k0, False
        if clave in _CARGADA:
            a1, k1 = cio.con_valor(tipo, a, k0, _CARGADA[clave])
            cambio = (tuple(a1), k1) != (tuple(a), k0)
        try:
            val = f(label, *a1, **k1)
        except Exception:                       # un valor guardado que ya no encaja: se usa el de fábrica
            if not cambio:
                raise
            val = f(label, *a, **k0)
        _REG[clave], _WK[clave] = val, wk
        return val
    return g


class _W:
    """Igual que st (o una columna), pero con los campos de configuración envueltos."""
    def __init__(self, dg):
        self._dg = dg

    def __getattr__(self, n):
        return _envolver(self._dg, n) if n in cio.TIPOS else getattr(self._dg, n)


_PARES_HORA = [(cio.slug(f"{n_}: desde (hora Argentina)"), cio.slug(f"{n_}: hasta (hora Argentina)"), z_)
               for n_, (z_, _i, _f) in sesmod.SESIONES_LOCAL.items()]
_PARES_HORA += [(cio.slug("No abrir operaciones el viernes desde (hora Argentina)"), "_sin_segunda_hora", "America/New_York")]
_PARES_HORA += [(cio.slug(f"{n_}: recorte desde (hora Argentina)"), cio.slug(f"{n_}: recorte hasta (hora Argentina)"), z_)
                for n_, (z_, _i, _f) in sesmod.SESIONES_LOCAL.items()]

_PARES_HORA += [(f"rv_{cio.slug(n_)}_desde", f"rv_{cio.slug(n_)}_hasta", z_) for n_, (z_, _i, _f) in sesmod.SESIONES_LOCAL.items()]
_PARES_HORA += [(f"rv_{cio.slug(n_)}_rec_desde", f"rv_{cio.slug(n_)}_rec_hasta", z_) for n_, (z_, _i, _f) in sesmod.SESIONES_LOCAL.items()]


def _cargar_cfg(clave_up):
    f = st.session_state.get(clave_up)
    if f is None:
        return
    vals, err = cio.leer(f.getvalue(), TIPO)
    if err:
        estado.cfg_msg = ("error", err)
        return
    if "sesiones_permitidas" in vals:         # configuraciones viejas: el selector de sesiones pasó a una casilla por sesión
        _elegidas = vals.pop("sesiones_permitidas")
        if isinstance(_elegidas, list):
            for _n_ in SESIONES:
                vals.setdefault(f"sesion_{cio.slug(_n_)}", _n_ in _elegidas)
    vals = sesmod.rebasar_horas(vals, _PARES_HORA, date.today())      # las horas Argentina se reajustan al horario de verano de hoy
    vals.pop("fuente_de_datos", None)       # la fuente de datos no es parte de la estrategia: al cargar siempre queda MT5 (lo guardado puede ser CSV)
    estado.cfg_cargada = vals
    estado.cfg_n = estado.cfg_n + 1
    estado.cfg_msg = ("ok", f"Configuración cargada ({len(vals)} campos). Los que no estaban en el archivo quedaron como de fábrica.")


st.markdown(vis.css(), unsafe_allow_html=True)

# ------------------------------------------------------------------ datos
_SENT = {"Ambos": "ambos", "Mismo sentido": "mismo", "Sentido contrario": "contrario"}
_AYUDA_SENT = ("A qué señales frena la pausa, según el sentido de la operación que cerró. Ambos: a todas (compras y ventas). "
               "Mismo sentido: solo a las del mismo lado (si cerró una compra, espera antes de otra compra). Sentido contrario: "
               "solo a las del lado opuesto (si cerró una compra, espera antes de una venta). Cada operación cerrada arranca su "
               "propio reloj.")


def _sep_filtro():
    """Línea divisoria entre filtros (menú 4) y entre reglas de gestión de riesgo (menú 7); solo estilo."""
    st.markdown('<div class="sep-filtro"></div>', unsafe_allow_html=True)



_sub_n = {}


def _sub(grupo=""):
    """Contenedor de un submenú (Stop Loss, Take Profit, cada filtro, cada regla...). Sin estilo propio: los menús anchos
    (menu_ancho.py) lo dibujan como una tarjeta; con los menús anchos apagados casi no se nota. «grupo» da una numeración propia
    (las tarjetas de «Instrumento» y «Datos» aparecen o no según los datos y no deben correr el número de las demás)."""
    _sub_n[grupo] = _sub_n.get(grupo, 0) + 1
    return st.container(key=f"sub_{grupo}{_sub_n[grupo]}")


_FILTRO_ABIERTO = "filtro_abierto"


def _clave_abierto(grupo):
    """Cada menú de filtros tiene su propio acordeón: abrir un filtro de un menú no cierra el de otro."""
    return f"{_FILTRO_ABIERTO}_{grupo}"


def _acc_alternar(clave, grupo):
    """Abre los parámetros de un filtro (y cierra el que estaba abierto en su menú) o los cierra si ya estaban abiertos."""
    k = _clave_abierto(grupo)
    st.session_state[k] = None if st.session_state.get(k) == clave else clave


def _acc_cab(clave, lista, grupo):
    """Botón para mostrar u ocultar los parámetros de un filtro activo. Al activarlo se abre solo (y se cierra el anterior
    de su menú). Los parámetros siguen dibujados cuando están ocultos, así que no pierden su valor."""
    lista.append(clave)
    previo = f"_acc_prev_{clave}"
    if not st.session_state.get(previo, False):
        st.session_state[_clave_abierto(grupo)] = clave
    st.session_state[previo] = True
    st.button("⚙ Parámetros", key=f"acc_btn_{clave}", on_click=_acc_alternar, args=(clave, grupo), use_container_width=True)


def _acc_cab_opc(clave, lista, grupo):
    """Botón de parámetros de una función opcional (cierre parcial, breakeven, cierre por tiempo, reentrada): se ve siempre, como el
    de SL y TP. Adentro del panel (contenedor acc_<clave>) va la casilla «Activar…» y, si está activa, los parámetros."""
    lista.append(clave)
    st.button("⚙ Parámetros", key=f"acc_btn_{clave}", on_click=_acc_alternar, args=(clave, grupo), use_container_width=True)


def _acc_estado(clave, activo):
    """Estilo del botón de una función opcional: rosa → violeta si está activa, violeta translúcido si está apagada (solo estilo)."""
    btn = f'[data-testid="stSidebar"] .st-key-acc_btn_{clave} [data-testid="stButton"] button'
    css = btn + f' p::after{{content:" · {"activo" if activo else "apagado"}";font-size:.78em;font-weight:600;opacity:.85;}}'
    if not activo:
        css += btn + "{background:rgba(255,255,255,.14) !important;border:1px solid rgba(255,255,255,.30) !important;box-shadow:none !important;}"
    st.markdown("<style>" + css + "</style>", unsafe_allow_html=True)


def _acc_css(lista, activos, grupo, claves):
    """Oculta los parámetros de los filtros del menú que no son el abierto y limpia la marca de los que se desactivaron."""
    for c in claves:
        if c not in activos:
            st.session_state[f"_acc_prev_{c}"] = False
    k = _clave_abierto(grupo)
    ab = st.session_state.get(k)
    if ab not in lista:
        ab = None
        st.session_state[k] = None
    ocultar = [f".st-key-acc_{c}" for c in lista if c != ab]
    if ocultar:
        st.markdown("<style>" + ",".join(ocultar) + "{display:none !important;}</style>", unsafe_allow_html=True)



with st.sidebar:
    # La fuente es la base de todo: va fuera de los menús, como un título, debajo del modo oscuro.
    st.markdown('<div class="fte">Fuente de datos</div>', unsafe_allow_html=True)
    fuente = _W(st).radio("Fuente de datos", [ETQ_MT5, ETQ_CSV, ETQ_SINT], index=0,
                      label_visibility="collapsed")
    st.markdown('<div class="fte-fin"></div>', unsafe_allow_html=True)
    exp_instr = st.expander("1. Instrumento a operar", expanded=False)
    exp_datos = st.expander("2. Datos: período y temporalidad", expanded=False)
    datos, specs, avisos_datos = {}, {}, []
    simbolos, tf, desde, hasta = [], None, None, None
    with exp_instr:
        try:
            if fuente == ETQ_MT5 and not MT5_OK:
                st.warning("MT5 directo solo funciona corriendo la app **en tu PC con Windows**, con el "
                           "terminal de MT5 abierto y con sesión iniciada:\n\n"
                           "1. `pip install MetaTrader5`\n2. `streamlit run app_backtest.py`\n\n"
                           + (f"Error al importar el módulo: `{MT5_ERR}`\n\n" if MT5_ERR else "") +
                           "En Render (online) no existe terminal de MT5. Online usá **CSV exportado**: "
                           "generalo en tu PC con `exportar_mt5.py`.")
            elif fuente == ETQ_MT5:
                todos = sorted(_simbolos_mt5())
                grupos, faltan = ui.agrupar_hallados(data.detectar_simbolos(todos))
                st.caption(f"El terminal informa {len(todos)} símbolos.")
                if faltan:
                    st.caption("No detectados automáticamente: " + ", ".join(faltan))
                elegidos = []
                for familia, items in grupos.items():
                    opciones = [nombre for _, nombre in items]
                    with _sub("d"):                 # una tarjeta por familia; la lista arranca vacía: se elige el instrumento a mano
                        elegidos += _W(st).multiselect(familia, opciones, [])
                # Cualquier símbolo del servidor (escribí para buscar: US30, GER40, EURUSD...)
                with _sub("d"):
                    elegidos += _W(st).multiselect("Cualquier otro símbolo del servidor (escribí para buscar)",
                                               [s for s in todos if s not in elegidos], [])
                with _sub("d"):
                    otros = _W(st).text_input("O escribilos a mano (separados por coma)", "")
                simbolos = ui.unir_simbolos(elegidos, otros)
            elif fuente == ETQ_CSV:
                with _sub("d"):
                    archivos = st.file_uploader("Archivos CSV (uno por símbolo)", type=["csv", "txt"],
                                                accept_multiple_files=True)
                with _sub("d"):
                    point = _W(st).number_input("Point del símbolo (solo si el CSV no trae columna 'point')",
                                            value=0.01, format="%.5f")
                for archivo in archivos or []:
                    datos[ui.simbolo_desde_archivo(archivo.name)] = _csv(archivo.getvalue(), point)
            else:
                with _sub("d"):
                    tend = _W(st).slider("Tendencia (0 = azar puro)", 0.0, 1.0, 0.0, 0.1)
                with _sub("d"):
                    n_series = _W(st).slider("Cantidad de series de demo", 1, 4, 1)
                for k in range(n_series):
                    datos[f"SINT{k + 1}"] = _sintetico(30000, tend, k + 1)
        except (data.ErrorDatos, ValueError, KeyError) as e:
            st.error(str(e))
            datos, specs = {}, {}

    with exp_datos:
        try:
            if fuente == ETQ_MT5 and MT5_OK:
                with _sub("d"):
                    tf = _W(st).selectbox("Temporalidad", ["D1", "H4", "H1", "M30", "M15", "M5", "M1"], index=2)
                with _sub("d"):
                    c1, c2 = st.columns(2)
                    desde = _W(c1).date_input("Desde", date(2020, 1, 1))
                    hasta = _W(c2).date_input("Hasta", _hoy())
                if desde >= hasta:
                    st.error("La fecha 'desde' debe ser anterior a 'hasta'.")
                elif not simbolos:
                    st.info("Elegí al menos un símbolo en «Instrumento a operar».")
                else:
                    barra = st.progress(0.0)
                    for k, simbolo in enumerate(simbolos):
                        try:
                            d_, sp_, vacios = _mt5(simbolo, tf, str(desde), str(hasta))
                            datos[simbolo], specs[simbolo] = d_, sp_
                            if vacios:
                                avisos_datos.append(f"{simbolo}: {vacios} tramos de descarga vinieron vacíos.")
                            if len(d_) and (d_.index[0].date() - desde).days > 30:
                                avisos_datos.append(
                                    f"{simbolo}: pediste desde {desde:%d/%m/%Y}, pero MT5 solo tiene historia {tf} desde "
                                    f"{d_.index[0]:%d/%m/%Y}. El servidor o el terminal no guardan más atrás. "
                                    "Para más historia usá una temporalidad mayor "
                                    "(H1 o D1) o subí 'Max bars in chart' en MT5 (Herramientas → Opciones → Gráficos).")
                        except data.ErrorDatos as e:
                            avisos_datos.append(f"{simbolo}: {e}")
                        barra.progress((k + 1) / len(simbolos))
                    barra.empty()
        except (data.ErrorDatos, ValueError, KeyError) as e:
            st.error(str(e))
            datos, specs = {}, {}

        hora_corr_txt, excluidas_txt, salto_txt = None, None, None
        if datos:
            # --- hora del historial: algunos servidores guardan la historia con la hora corrida (p. ej. 1 h antes de un cambio de huso)
            _saltos = {s_: data.detectar_salto_horario(d_) for s_, d_ in datos.items()}
            _hay_saltos = {s_: v_ for s_, v_ in _saltos.items() if v_}
            with _sub("d"):
                corr_on = _W(st).checkbox("Corregir la hora del historial", key="hora_corr_on",
                                          help="Resta horas a las velas anteriores a una fecha. Sirve cuando el servidor devuelve la historia con la "
                                               "hora corrida (por ejemplo 1 hora adelantada antes de un cambio de huso): las sesiones, el corte "
                                               "del día y las reglas de cuenta se aplican a la hora equivocada. Se aplica al cargar, antes de los "
                                               "indicadores; el archivo original no se toca. Apagada por defecto.")
                if corr_on:
                    c1_ = c2_ = st                      # una debajo de otra: en la barra lateral, dos columnas cortan la fecha
                    _h1 = _W(c1_).number_input("Horas a restar", -12.0, 12.0, 1.0, 1.0, key="hora_corr_h1")
                    _f1 = _W(c2_).date_input("A las velas anteriores a", date(2025, 3, 9), key="hora_corr_f1")
                    _tramos = [(str(_f1), _h1)]
                    if _W(st).checkbox("Agregar un segundo tramo (se acumula)", key="hora_corr_2"):
                        c3_ = c4_ = st
                        _h2 = _W(c3_).number_input("Horas a restar (2.º tramo)", -12.0, 12.0, 1.0, 1.0, key="hora_corr_h2")
                        _f2 = _W(c4_).date_input("A las velas anteriores a (2.º tramo)", date(2022, 1, 1), key="hora_corr_f2")
                        _tramos.append((str(_f2), _h2))
                    _info_corr = {}
                    for s_ in list(datos):
                        datos[s_], _info_corr[s_] = data.corregir_hora(datos[s_], _tramos)
                    _q = next(iter(_info_corr.values()))
                    hora_corr_txt = ("restar " + " y ".join(f"{h_:g} h antes del {f_}" for f_, h_ in _q["tramos"])
                                     + f" ({_q['velas_corridas']} velas corridas, {_q['duplicadas_quitadas']} duplicadas quitadas)")
                    _quedan = {s_: data.detectar_salto_horario(d_) for s_, d_ in datos.items()}
                    if any(_quedan.values()):
                        _s0 = next(v_ for v_ in _quedan.values() if v_)[0]
                        st.warning(f"Con la corrección todavía se detecta un salto de huso cerca del {_s0['fecha']:%d/%m/%Y} "
                                   f"(la apertura semanal pasa de las {_s0['de']:02d}:00 a las {_s0['a']:02d}:00). Revisá las fechas y las horas.")
                    else:
                        st.caption("Con la corrección ya no se detecta ningún salto de huso en el historial.")
                elif _hay_saltos:
                    _s0 = next(iter(_hay_saltos.values()))
                    if len(_s0) >= 3:
                        st.info("La apertura semanal cambia de hora varias veces, como en un servidor que no sigue el horario de EE.UU. "
                                "No se propone ninguna corrección.")
                    else:
                        _c0 = _s0[0]
                        salto_txt = f"{_c0['fecha']:%Y-%m-%d} (apertura semanal de las {_c0['de']:02d}:00 a las {_c0['a']:02d}:00)"
                        st.warning(f"El historial parece cambiar de huso horario cerca del {_c0['fecha']:%d/%m/%Y}: la apertura semanal del mercado "
                                   f"pasa de las {_c0['de']:02d}:00 a las {_c0['a']:02d}:00 ({_c0['horas']:+d} h). Si es así, las sesiones y los "
                                   f"cortes quedan corridos antes de esa fecha. Probá «Corregir la hora del historial» "
                                   f"(restar {-_c0['horas']:g} h a las velas anteriores a esa fecha) y comparalo.")
            # --- calidad de las velas: avisa y, si se pide, excluye las corruptas
            _sosp = {s_: data.velas_sospechosas(d_) for s_, d_ in datos.items()}
            _con_sosp = {s_: v_ for s_, v_ in _sosp.items() if v_["sospechosas"]}
            with _sub("d"):
                if _con_sosp:
                    for s_, v_ in _con_sosp.items():
                        _det = "; ".join(f"{a_['anio']}: {a_['velas']} velas ({a_['pct_del_anio']:g}% del año), siempre en el minuto :{a_['minuto']:02d}"
                                         for a_ in v_["anios"])
                        st.warning(f"{s_}: {v_['sospechosas']} velas sospechosas (resumen de una hora o un día: volumen y rango muy por encima de lo "
                                   f"normal, siempre en el mismo minuto). {_det}. Inflan el ADX y el ATR y distorsionan el backtest. "
                                   + ("Si afectan a muchas velas de un año, conviene empezar el backtest después de ese año en vez de sacarlas una "
                                      "por una." if any(a_["pct_del_anio"] > 3 for a_ in v_["anios"]) else ""))
                    if _W(st).checkbox("Excluir las velas sospechosas", key="excluir_sosp",
                                       help="Las saca del historial. Apagado por defecto. Si son pocas, es razonable; si son muchas (una de cada "
                                            "doce velas, por ejemplo) la serie queda irregular y es mejor recortar el período."):
                        datos = {s_: data.excluir_velas(d_, _sosp[s_]["mascara"]) for s_, d_ in datos.items()}
                        excluidas_txt = ", ".join(f"{s_}: {v_['sospechosas']}" for s_, v_ in _con_sosp.items())
                for s_, d_ in datos.items():
                    for z_ in data.velas_sospechosas(d_)["spread0_minutos"][:1]:
                        st.caption(f"{s_}: el spread vale 0 de forma concentrada en el minuto :{z_['minuto']:02d} ({z_['anio']}, "
                                   f"{z_['pct_spread_cero']:g}% de esas velas): spread no registrado en esas velas.")
            with _sub("d"):
                regla = _W(st).selectbox("Remuestrear a", ["No", "15min", "30min", "1h", "4h", "1D"])
            if regla != "No":
                datos = {s: data.resamplear(d_, regla) for s, d_ in datos.items()}
            primero = next(iter(datos.values()))
            if fuente != ETQ_MT5:       # con MT5 el período ya lo define "Desde / Hasta"
                with _sub("d"):
                    rango = _W(st).date_input("Recortar período", (primero.index[0].date(), primero.index[-1].date()))
                if isinstance(rango, tuple) and len(rango) == 2:
                    datos = {s: d_.loc[str(rango[0]):str(rango[1])] for s, d_ in datos.items()}
            datos = {s: d_ for s, d_ in datos.items() if len(d_)}
        elif fuente != ETQ_MT5 or not MT5_OK:
            st.caption("Cargá archivos o datos de demo en «Instrumento a operar».")

    with st.expander("3. Señal y gestión", expanded=False):
        with _sub():
            _acc_lista, _acc_activos = [], {"sl", "tp"}      # acordeón como el de los filtros: un solo bloque abierto a la vez
            st.session_state.setdefault(_clave_abierto("sg"), None)           # todas las tarjetas arrancan cerradas
            st.session_state["_acc_prev_sl"] = st.session_state["_acc_prev_tp"] = True      # siempre activos: no se abren solos
            st.markdown("**Dirección**" if ES_ESP else "**Señal de entrada**",
                        help="Qué lados opera la estrategia." if ES_ESP else "Cómo se genera la señal (medias y períodos) y hacia qué lado se opera.")
            _acc_cab_opc("senal", _acc_lista, "sg")           # los campos van adentro del panel: la tarjeta cerrada mide lo mismo que las demás
            with st.container(key="acc_senal"):
                modo_senal, media_unica = "cruce", 50
                if ES_ESP:
                    ema_c, ema_l = 20, 50
                else:
                    if ES_SMA:
                        modo_senal = {"Cruce de dos SMA": "cruce", "Precio cruza una SMA": "precio"}[_W(st).radio(
                            "Señal", ["Cruce de dos SMA", "Precio cruza una SMA"],
                            help="Cruce de dos SMA: la corta cruza a la larga. Precio cruza una SMA: el cierre de la vela pasa de un lado "
                                 "al otro de la media (alcista si pasa a estar encima). En los dos casos se entra al cierre de esa vela.")]
                    if modo_senal == "precio":
                        media_unica = _W(st).number_input("Período de la SMA", 2, 1000, 50)
                        ema_c, ema_l = 20, 50                   # no intervienen en este modo
                    else:
                        c1, c2 = st.columns(2)
                        ema_c = _W(c1).number_input(f"{MEDIA} corta", 2, 500, 20 if ES_SMA else 13)
                        ema_l = _W(c2).number_input(f"{MEDIA} larga", 3, 1000, 50 if ES_SMA else 34)
                direccion = DIRECCIONES[_W(st).selectbox("Dirección", list(DIRECCIONES))]
        _sep_filtro()
        with _sub():
            pb_on, pb_pct, pb_ema, pb_velas = False, 50, "corta", 10
            if not ES_ESP:
                pb_on = _W(st).checkbox(f"Entrar en pullback a la {MEDIA} (opcional)",
                                    help="Apagado: se entra al cierre de la vela del cruce, como siempre. Encendido: el cruce sigue "
                                         f"siendo la señal, pero la entrada se hace cuando el precio retrocede hacia la {MEDIA}.")
                pb_pct, pb_ema, pb_velas = 50, "corta", 10
                if pb_on:
                    _acc_activos.add("pb")
                    _acc_cab("pb", _acc_lista, "sg")
                    with st.container(key="acc_pb"):
                        pb_pct = _W(st).number_input(f"Retroceso hacia la {MEDIA} (%)", 0, 100, 50, 5,
                                                 help="0 = entrar al cierre (igual que sin pullback). 100 = entrar recién cuando el precio "
                                                      f"toca la {MEDIA}. Se mide sobre la distancia entre el extremo posterior al cruce y la {MEDIA}.")
                        if modo_senal == "cruce":
                            pb_ema = {"Corta": "corta", "Larga": "larga"}[_W(st).radio(f"{MEDIA} de referencia", ["Corta", "Larga"], horizontal=True)]
                        pb_velas = _W(st).number_input("Caducidad (velas)", 1, 200, 10,
                                                   help="Si en estas velas el precio no hizo el retroceso, la orden se cancela. También "
                                                        "se cancela si aparece un cruce en sentido contrario.")
                        st.caption("Con pullback, el filtro de sesión se evalúa cuando se ejecuta la entrada.")
        _sep_filtro()
        if ES_RUP:
            # ---- Ruptura del rango de apertura de una bolsa (NY, Londres o Tokio): los horarios se guardan en hora local de la bolsa
            with _sub():
                _hoy_r = date.today()
                st.markdown("**Bolsa**", help="Elige en qué plaza se mide el rango de apertura. Cada una usa su hora local y su propio horario de verano "
                            "(Nueva York y Londres cambian de hora en fechas distintas; Tokio no cambia). Al cambiar de bolsa se cargan sus horarios por "
                            "defecto, que podés editar. La bolsa no se asocia sola al símbolo: elegí la que corresponda al instrumento.")
                _acc_cab_opc("rbol", _acc_lista, "sg")
                with st.container(key="acc_rbol"):
                    _BOL_ETQ = {"Nueva York (NASDAQ, S&P, Dow)": "ny", "Londres (GER40, FTSE)": "londres", "Tokio (Nikkei 225)": "tokio"}
                    rup_bolsa = _BOL_ETQ[_W(st).radio("Bolsa", list(_BOL_ETQ), label_visibility="collapsed", key="rup_bolsa")]
                    _bo = rup_mod.BOLSAS[rup_bolsa]
                    _zona_b, _nom_b = _bo["zona"], _bo["nombre"]
                    def _art_txt(min_loc):
                        try:
                            from datetime import datetime
                            from zoneinfo import ZoneInfo
                            _z_ar = ZoneInfo(sesmod.ZONA_AR)
                            _dt = datetime(_hoy_r.year, _hoy_r.month, _hoy_r.day, int(min_loc) // 60 % 24, int(min_loc) % 60, tzinfo=ZoneInfo(_zona_b)).astimezone(_z_ar)
                            _dia = "" if _dt.date() == _hoy_r else (" (día anterior)" if _dt.date() < _hoy_r else " (día siguiente)")
                            return f"{_dt:%H:%M}{_dia}"
                        except Exception:
                            return "?"
                    def _hm(t_):
                        return t_.hour * 60 + t_.minute
                    st.markdown("**Rango de apertura**", help="El rango es el máximo y el mínimo de las velas que abren entre el inicio y el fin del rango "
                                "(hora local de la bolsa elegida). Con velas M5 y 15 minutos desde las 9:30 se arma con las velas de las 9:30, 9:35 y 9:40. Si falta alguna de esas "
                                "velas (feriado, cierre anticipado, hueco en los datos), ese día no se opera y queda contado en el embudo.")
                    _c1, _c2 = st.columns(2)
                    rup_ap = _hm(_W(_c1).time_input(f"Inicio (hora de {_bo['corto']})", _hora(_bo["apertura"] // 60, _bo["apertura"] % 60), step=300, key=("rup_apertura" if rup_bolsa == "ny" else f"rup_apertura_{rup_bolsa}")))
                    rup_dur = int(_W(_c2).selectbox("Duración (min)", [5, 10, 15, 30, 45, 60], index=2, key="rup_duracion"))
                    st.caption(f"Rango {rup_mod.hhmm(rup_ap)} a {rup_mod.hhmm(rup_ap + rup_dur)} de {_nom_b} = {_art_txt(rup_ap)} a {_art_txt(rup_ap + rup_dur)} "
                               "hora Argentina hoy. Se corre solo con el horario de verano de cada plaza: la diferencia con Argentina cambia unas semanas al año.")
                    rup_offset = float(_W(st).number_input("Desfase del servidor en invierno (GMT+2 → 2)", -12.0, 14.0, 2.0, 1.0, key="rup_offset",
                                                           help="Medilo con el mercado abierto (hora de «Observación de mercado» menos GMT). Con el desfase se ubica "
                                                                "la apertura de la bolsa elegida en la hora del servidor. En esta página es el único desfase: lo usan también "
                                                                "el filtro de sesión, las reglas de la cuenta y las noticias."))
                    rup_dst = bool(_W(st).checkbox("El servidor cambia de hora con EE.UU.", True, key="rup_dst"))
            _sep_filtro()
            with _sub():
                st.markdown("**Entrada**", help="Desde el fin del rango, si una vela CIERRA por encima del máximo se compra y si CIERRA por debajo del mínimo se vende. "
                            "Se entra al cierre de esa vela. Una ruptura que rechaza un filtro no gasta la entrada del día: se espera a la siguiente vela que cierre "
                            "fuera del rango y pase los filtros.")
                _acc_cab_opc("rent", _acc_lista, "sg")
                with st.container(key="acc_rent"):
                    rup_ent = int(_W(st).radio("Entradas por día", [1, 2], horizontal=True, key="rup_entradas",
                                               help="Con 2, la segunda entrada se hace solo hacia el lado contrario de la primera y solo si la primera cerró por su "
                                                    "stop loss original (no por breakeven, hora, tiempo, parcial u orden límite)."))
            _sep_filtro()
            with _sub():
                st.markdown("**Stop Loss (SL)**", help="Se mide desde el precio de entrada. Mitad del rango: SL en el punto medio del rango. Lado opuesto: SL en el "
                            "otro extremo del rango. Múltiplo de ATR: distancia de ATR por el múltiplo (el período es el de más abajo).")
                _acc_cab_opc("rsl", _acc_lista, "sg")
                with st.container(key="acc_rsl"):
                    _RUP_SL = {"Mitad del rango": "mitad", "Lado opuesto del rango": "opuesto", "Múltiplo de ATR": "atr"}
                    rup_sl = _RUP_SL[_W(st).radio("SL en", list(_RUP_SL), label_visibility="collapsed", key="rup_sl")]
                    rup_sl_atr = 1.0
                    if rup_sl == "atr":
                        rup_sl_atr = float(_W(st).number_input("Múltiplo de ATR", 0.1, 50.0, 1.0, 0.1, key="rup_sl_atr"))
            _sep_filtro()
            with _sub():
                st.markdown("**Take Profit (TP)**", help="Objetivo fijo: RR sobre la distancia real al SL de esa operación (con SL a la mitad del rango, el TP queda "
                            "a RR veces esa distancia).")
                _acc_cab_opc("rtp", _acc_lista, "sg")
                with st.container(key="acc_rtp"):
                    rr = float(_W(st).number_input("RR (1:x)", 0.1, 50.0, 2.0, 0.5, key="rup_rr"))
            _sep_filtro()
            with _sub():
                st.markdown(f"**Horario (hora de {_nom_b})**", help="La última entrada se mide por el CIERRE de la vela de la señal (esa vela tiene que cerrar "
                            "a la hora indicada o antes). A la hora del cierre forzado se cierra todo a mercado. Se guardan en la hora local de la bolsa.")
                _acc_cab_opc("rhor", _acc_lista, "sg")
                with st.container(key="acc_rhor"):
                    _c1, _c2 = st.columns(2)
                    rup_ult = _hm(_W(_c1).time_input("Última entrada", _hora(_bo["ultima"] // 60, _bo["ultima"] % 60), step=300, key=("rup_ultima" if rup_bolsa == "ny" else f"rup_ultima_{rup_bolsa}")))
                    rup_cie = _hm(_W(_c2).time_input("Cierre forzado", _hora(_bo["cierre"] // 60, _bo["cierre"] % 60), step=300, key=("rup_cierre" if rup_bolsa == "ny" else f"rup_cierre_{rup_bolsa}")))
                    st.caption(f"Última entrada {rup_mod.hhmm(rup_ult)} de {_nom_b} = {_art_txt(rup_ult)} y cierre forzado {rup_mod.hhmm(rup_cie)} = {_art_txt(rup_cie)} hora Argentina hoy.")
                if not rup_ap + rup_dur <= rup_ult:
                    st.error("La última entrada tiene que ser posterior al fin del rango.")
                elif not rup_ult < rup_cie:
                    st.error("El cierre forzado tiene que ser posterior a la última entrada.")
            _sep_filtro()
            with _sub():
                st.markdown("**Filtro de tamaño del rango (opcional)**", help="Opera solo si el rango mide entre X e Y veces el promedio de los rangos de apertura de "
                            "los últimos N días válidos. Usa solo días anteriores. Si todavía no hay N días de historia, ese día se descarta y se cuenta aparte.")
                rup_tam_on = bool(_W(st).checkbox("Activar el filtro de tamaño", key="rup_tam_on"))
                rup_tam_min, rup_tam_max, rup_tam_n = 0.5, 1.5, 20
                if rup_tam_on:
                    _acc_activos.add("rtam")
                    _acc_cab("rtam", _acc_lista, "sg")
                    with st.container(key="acc_rtam"):
                        _c1, _c2, _c3 = st.columns(3)
                        rup_tam_min = float(_W(_c1).number_input("Mínimo (×)", 0.0, 50.0, 0.5, 0.1, key="rup_tam_min"))
                        rup_tam_max = float(_W(_c2).number_input("Máximo (×)", 0.1, 50.0, 1.5, 0.1, key="rup_tam_max"))
                        rup_tam_n = int(_W(_c3).number_input("Días", 1, 500, 20, 1, key="rup_tam_n"))
                        if not rup_tam_max > rup_tam_min:
                            st.error("El máximo tiene que ser mayor que el mínimo.")
            _sep_filtro()
            with _sub():
                modo_senal, media_unica, ema_c, ema_l = "cruce", 50, 20, 50
                salida_modo, tp_modo, sl_usd, tp_usd = "rr", TP_RR, 0.0, 0.0
                sl_modo, sl_valor = (SL_ATR if rup_sl == "atr" else SL_PCT), 1.0
                sl_ema_ref, sl_ema_unidad = "cruce", "precio"
                st.caption("En esta página no se usan el pullback, la reentrada por tendencia, la salida por cruce contrario ni el SL anclado a una media: "
                           "no tienen sentido con la ruptura.")
        elif ES_LIQ:
            # ---- Toma de liquidez en la apertura: horarios en hora local de la bolsa; los presets cargan los de cada mercado y se pueden editar
            with _sub():
                _hoy_l = date.today()
                st.markdown("**Mercado**", help="Elige el mercado: se cargan sus horarios por defecto (zona horaria, apertura, cierre del contado y cierre forzado), "
                            "que podés editar. Todos los horarios son hora local de la bolsa y se corren solos con su horario de verano (Nueva York y Europa cambian "
                            "en fechas distintas; Japón no cambia). El mercado no se asocia solo al símbolo: elegí el que corresponda al instrumento.")
                _acc_cab_opc("lmer", _acc_lista, "sg")
                with st.container(key="acc_lmer"):
                    _MERC = {v["nombre"]: k for k, v in liq_mod.PRESETS.items()}
                    liq_mkt = _MERC[_W(st).radio("Mercado", list(_MERC), label_visibility="collapsed", key="liq_mercado")]
                    _pm = liq_mod.PRESETS[liq_mkt]
                    liq_tz = _pm["liq_tz"]
                    def _art_l(min_loc):
                        try:
                            from datetime import datetime
                            from zoneinfo import ZoneInfo
                            _dt = datetime(_hoy_l.year, _hoy_l.month, _hoy_l.day, int(min_loc) // 60 % 24, int(min_loc) % 60, tzinfo=ZoneInfo(liq_tz)).astimezone(ZoneInfo(sesmod.ZONA_AR))
                            _dia = "" if _dt.date() == _hoy_l else (" (día anterior)" if _dt.date() < _hoy_l else " (día siguiente)")
                            return f"{_dt:%H:%M}{_dia}"
                        except Exception:
                            return "?"
                    _hm = lambda t_: t_.hour * 60 + t_.minute
                    _c1, _c2 = st.columns(2)
                    liq_ap = _hm(_W(_c1).time_input("Apertura del contado", _hora(_pm["liq_apertura"] // 60, _pm["liq_apertura"] % 60), step=300, key=f"liq_apertura_{liq_mkt}"))
                    liq_cc = _hm(_W(_c2).time_input("Cierre del contado", _hora(_pm["liq_cierre_contado"] // 60, _pm["liq_cierre_contado"] % 60), step=300, key=f"liq_cierre_contado_{liq_mkt}"))
                    _c1, _c2 = st.columns(2)
                    liq_desde = _hm(_W(_c1).time_input("Rango previo desde", _hora(_pm["liq_rango_desde"] // 60, _pm["liq_rango_desde"] % 60), step=300, key=f"liq_rango_desde_{liq_mkt}",
                                                       help="Donde empieza el rango previo: por defecto, el cierre del contado del día hábil anterior (si es antes de la apertura, es del mismo día). "
                                                            "Termina en la apertura."))
                    liq_cf = _hm(_W(_c2).time_input("Cierre forzado", _hora(_pm["liq_cierre_forzado"] // 60, _pm["liq_cierre_forzado"] % 60), step=300, key=f"liq_cierre_forzado_{liq_mkt}",
                                                    help="A esta hora (hora local de la bolsa) se cierra todo a mercado. Tiene que estar entre la apertura y el cierre del contado."))
                    st.caption(f"Apertura {liq_mod.hhmm(liq_ap)} = {_art_l(liq_ap)} · cierre del contado {liq_mod.hhmm(liq_cc)} = {_art_l(liq_cc)} · cierre forzado "
                               f"{liq_mod.hhmm(liq_cf)} = {_art_l(liq_cf)} hora Argentina hoy ({liq_tz}). La diferencia con Argentina cambia unas semanas al año.")
                    rup_offset = float(_W(st).number_input("Desfase del servidor en invierno (GMT+2 → 2)", -12.0, 14.0, 2.0, 1.0, key="rup_offset",
                                                           help="Medilo con el mercado abierto (hora de «Observación de mercado» menos GMT). Con el desfase se ubica la apertura "
                                                                "en la hora del servidor. En esta página es el único desfase: lo usan también el filtro de sesión, las reglas de la cuenta y las noticias."))
                    rup_dst = bool(_W(st).checkbox("El servidor cambia de hora con EE.UU.", True, key="rup_dst"))
                if not liq_ap < liq_cc:
                    st.error("El cierre del contado tiene que ser posterior a la apertura.")
                elif not liq_ap < liq_cf <= liq_cc:
                    st.error("El cierre forzado tiene que estar entre la apertura y el cierre del contado.")
            _sep_filtro()
            with _sub():
                st.markdown("**Niveles**", help="Qué nivel se barre. Rango previo: máximo y mínimo desde el cierre del contado anterior hasta la apertura. Día anterior: máximo y "
                            "mínimo de la sesión de contado completa de ayer. Ambos: los cuatro niveles. El ATR diario sale solo de sesiones de contado ya cerradas.")
                _acc_cab_opc("lniv", _acc_lista, "sg")
                with st.container(key="acc_lniv"):
                    _NIV = {"Rango previo": "rango_previo", "Día anterior": "dia_anterior", "Ambos": "ambos"}
                    liq_niv = _NIV[_W(st).radio("Niveles", list(_NIV), horizontal=True, label_visibility="collapsed", key="liq_niveles")]
                    _c1, _c2, _c3 = st.columns(3)
                    liq_atrp = int(_W(_c1).number_input("ATR diario (sesiones)", 1, 200, 14, 1, key="liq_atr_periodo"))
                    liq_rmin = float(_W(_c2).number_input("Rango mín. (ATR)", 0.0, 50.0, 0.0, 0.05, key="liq_rango_min",
                                                          help="Tamaño del rango del nivel, en ATR diarios. 0 = sin mínimo."))
                    liq_rmax = float(_W(_c3).number_input("Rango máx. (ATR)", 0.0, 50.0, 0.0, 0.05, key="liq_rango_max",
                                                          help="0 = sin máximo. Los rangos fuera de tamaño se descartan y se cuentan en el embudo."))
            _sep_filtro()
            with _sub():
                st.markdown("**Barrida**", help="Dentro de la ventana tras la apertura, el precio supera un nivel (el extremo de la mecha) por al menos el mínimo y no más del máximo "
                            "(si se pasa más, es una ruptura y se descarta). Dentro de N velas, contadas desde la primera que supera el nivel, una vela tiene que CERRAR de vuelta "
                            "adentro: se entra a su cierre en contra de la barrida (barrida del máximo = venta; del mínimo = compra).")
                _acc_cab_opc("lbar", _acc_lista, "sg")
                with st.container(key="acc_lbar"):
                    _c1, _c2 = st.columns(2)
                    liq_vent = int(_W(_c1).number_input("Ventana (min tras la apertura)", 1, 600, 60, 5, key="liq_ventana"))
                    liq_vret = int(_W(_c2).number_input("Velas para volver adentro", 1, 50, 3, 1, key="liq_velas_retorno"))
                    _c1, _c2 = st.columns(2)
                    liq_bmin = float(_W(_c1).number_input("Barrida mín. (ATR)", 0.0, 5.0, 0.03, 0.01, format="%.3f", key="liq_barrida_min"))
                    liq_bmax = float(_W(_c2).number_input("Barrida máx. (ATR)", 0.01, 5.0, 0.30, 0.01, format="%.3f", key="liq_barrida_max"))
                    if not liq_bmax > liq_bmin:
                        st.error("La barrida máxima tiene que ser mayor que la mínima.")
                    st.caption("La confirmación es por cierre de vela dentro del nivel. La confirmación por cambio de estructura todavía no está.")
            _sep_filtro()
            with _sub():
                st.markdown("**Stop Loss (SL)**", help="El SL va más allá del extremo de la mecha de la barrida, más un margen en ATR diarios.")
                _acc_cab_opc("lsl", _acc_lista, "sg")
                with st.container(key="acc_lsl"):
                    liq_slm = float(_W(st).number_input("Margen más allá de la mecha (ATR)", 0.0, 5.0, 0.02, 0.01, format="%.3f", key="liq_sl_margen"))
            _sep_filtro()
            with _sub():
                st.markdown("**Take Profit (TP)**", help="Extremo opuesto: el otro extremo del mismo rango (con el día anterior, el otro extremo de ayer). Mitad del rango: el punto "
                            "medio. RR fijo: el RR indicado. Se descarta la operación si su RR queda por debajo del mínimo; el tope evita objetivos lejanísimos (0 = sin tope).")
                _acc_cab_opc("ltp", _acc_lista, "sg")
                with st.container(key="acc_ltp"):
                    _OBJ = {"Extremo opuesto": "extremo_opuesto", "Mitad del rango": "mitad_rango", "RR fijo": "rr"}
                    liq_obj = _OBJ[_W(st).radio("Objetivo", list(_OBJ), horizontal=True, label_visibility="collapsed", key="liq_objetivo")]
                    liq_rrv = 2.0
                    if liq_obj == "rr":
                        liq_rrv = float(_W(st).number_input("RR (1:x)", 1.0, 10.0, 2.0, 0.5, key="liq_rr"))
                    _c1, _c2 = st.columns(2)
                    liq_rrmin = float(_W(_c1).number_input("RR mínimo", 0.0, 50.0, 1.5, 0.1, key="liq_rr_min"))
                    liq_rrmax = float(_W(_c2).number_input("RR máximo (0 = sin tope)", 0.0, 50.0, 0.0, 0.5, key="liq_rr_max"))
                    if liq_rrmax and liq_rrmax < liq_rrmin:
                        st.error("El RR máximo no puede ser menor que el mínimo.")
                rr = float(max(1.0, min(10.0, liq_rrv)))
            _sep_filtro()
            with _sub():
                st.markdown("**Operaciones por día**", help="Máximo de operaciones por día de mercado (de cualquier lado). La primera barrida válida del día es la que cuenta; "
                            "si hay una posición abierta, las señales siguientes se ignoran.")
                _acc_cab_opc("lops", _acc_lista, "sg")
                with st.container(key="acc_lops"):
                    liq_ops = int(_W(st).number_input("Máximo por día", 1, 10, 1, 1, key="liq_max_ops"))
            _sep_filtro()
            with _sub():
                modo_senal, media_unica, ema_c, ema_l = "cruce", 50, 20, 50
                salida_modo, tp_modo, sl_usd, tp_usd = "rr", TP_RR, 0.0, 0.0
                sl_modo, sl_valor = SL_PCT, 1.0
                sl_ema_ref, sl_ema_unidad = "cruce", "precio"
                st.caption("En esta página no se usan el pullback, la reentrada por tendencia, la salida por cruce contrario ni el SL anclado a una media: "
                           "no tienen sentido con la toma de liquidez. El breakeven, las pausas, los retiros y las reglas de la cuenta funcionan igual.")
        else:
            with _sub():
                _sal_cruce = modo_senal == "cruce"
                _op_sal = "Cuando las medias se cruzan en sentido contrario" if _sal_cruce else "Cuando el precio cambia de lado de la media"
                _k_sal = f"salida_tp_{modo_senal}"
            _sep_filtro()
            # Primero va el Stop Loss y después el Take Profit; la salida elegida se lee de session_state (el radio se dibuja más abajo).
            with _sub():
                salida_modo = "senal" if str(_sv(_k_sal)).startswith("Cuando") else "rr"
                SL_EMA = SL_EMA_PRECIO if modo_senal == "precio" else SL_EMA_CRUCE        # el nombre depende de la señal
                _ayuda_sl = (f"{SL_EMA}: el SL queda fijo en el nivel "
                                            + ("de la media" if modo_senal == "precio" else "del cruce de las dos medias (el punto medio entre ambas en la vela de la señal)")
                                            + " más o menos una distancia en pips o en dólares de precio. Los otros modos miden el SL desde el precio de entrada.")
                st.markdown("**Stop Loss (SL)**", help=_ayuda_sl)
                _acc_cab("sl", _acc_lista, "sg")
                with st.container(key="acc_sl"):
                    sl_modo = _W(st).radio("Stop Loss (SL) en", [SL_ATR, SL_PCT, SL_USD, SL_EMA], label_visibility="collapsed")
                    sl_ema_ref, sl_ema_unidad = ("larga" if modo_senal == "precio" else "cruce"), "precio"   # en modo precio hay una sola media
                    sl_usd = tp_usd = 0.0
                    tp_modo = TP_RR
                    if sl_modo == SL_EMA:
                        if modo_senal == "precio":
                            st.caption(f"Media de referencia: la {MEDIA} de {int(media_unica)} períodos.")
                        else:
                            st.caption(f"Referencia: el cruce de las {MEDIA} {int(ema_c)}/{int(ema_l)} (punto medio de las dos en la vela de la señal).")
                        sl_ema_unidad = {"Pips": "pips", "Dólares (precio)": "precio", "% del precio": "pct"}[_W(st).radio(
                            "Distancia en", ["Pips", "Dólares (precio)", "% del precio"], horizontal=True,
                            help="Pips: 1 pip = 10 puntos = 10 × tick_size del símbolo (en el oro 0,10; en EURUSD 0,0001). "
                                 "Dólares (precio): la distancia en el precio del activo (en el oro, 3 = el precio se mueve 3,00). "
                                 "% del precio: un porcentaje del nivel de referencia (0,15 % de 2.350 son 3,53).")]
                        if sl_ema_unidad == "pct":
                            sl_valor = _W(st).number_input("Distancia a la media (% del precio)", 0.0, 100.0, 0.15, 0.05, format="%.3f")
                        else:
                            sl_valor = _W(st).number_input("Distancia a la media (pips)" if sl_ema_unidad == "pips" else "Distancia a la media (dólares de precio)",
                                                           0.0, 1_000_000.0, 30.0 if sl_ema_unidad == "pips" else 3.0, 1.0 if sl_ema_unidad == "pips" else 0.5)
                        st.caption(("El SL queda fijo en el nivel del cruce" if modo_senal == "cruce" else "El SL queda fijo en la media")
                                   + " menos la distancia (compras) o más la distancia (ventas), tomado en la vela de la señal. "
                                   "Si al entrar ese nivel quedó del lado equivocado del precio, la señal no se opera.")
                    elif sl_modo == SL_USD:
                        sl_usd = _W(st).number_input("Stop Loss (US$ por operación)", 1.0, 10_000_000.0, 100.0, 10.0)
                        sl_valor = sl_usd
                    else:
                        sl_valor = _W(st).number_input("Valor del SL", 0.01, 100.0, 1.5 if sl_modo == SL_ATR else 0.5, 0.1)

            _sep_filtro()
            with _sub():
                _OP_RR, _OP_USD = "Objetivo fijo: RR (1:x)", "Objetivo fijo: US$ por operación"
                _opciones = [_OP_RR] + ([_OP_USD] if sl_modo == SL_USD else []) + [_op_sal]   # el TP en US$ pide el SL en dólares fijos
                if st.session_state.get(_wk(_k_sal)) not in _opciones:
                    st.session_state.pop(_wk(_k_sal), None)
                _ayuda_tp = ("Objetivo fijo: TP a una distancia fija del SL (en múltiplos del riesgo, RR, o en US$ por operación; el de US$ "
                         "necesita el SL en dólares fijos). " + (
                        f"Cruce contrario: no hay TP; la operación se cierra al cierre de la primera vela en que la {MEDIA} corta queda del "
                        f"otro lado de la larga (un largo sale cuando la corta pasa por debajo de la larga, un corto cuando pasa por "
                        f"encima). " if _sal_cruce else
                        "Cambio de lado: no hay TP; se cierra al cierre de la primera vela que queda del otro lado de la media (un largo "
                        "sale cuando una vela cierra por debajo, un corto cuando cierra por encima). ")
                    + "El SL sigue activo y se revisa antes en cada vela.")
                st.markdown("**Take Profit (TP)**", help=_ayuda_tp)
                _acc_cab("tp", _acc_lista, "sg")
                with st.container(key="acc_tp"):
                    salida_txt = _W(st).radio("Take Profit (TP) en", _opciones, key=_k_sal, label_visibility="collapsed")
                    salida_modo = "senal" if salida_txt == _op_sal else "rr"
                    if salida_modo == "senal":
                        rr = 2.0                                  # el RR no interviene
                        st.caption("Sin TP fijo: la operación dura hasta que las medias se cruzan al revés o toca el SL." if _sal_cruce else
                                   "Sin TP fijo: la operación dura hasta que una vela cierra del otro lado de la media o toca el SL.")
                    elif salida_txt == _OP_USD:
                        tp_modo = TP_USD
                        tp_usd = _W(st).number_input("Take Profit (US$ por operación)", 1.0, 10_000_000.0, 200.0, 10.0)
                        rr = tp_usd / sl_usd
                        st.caption(f"Relación TP/SL: {rr:.2f}")
                    else:
                        rr = _W(st).number_input("RR (1:x)", 0.1 if sl_modo == SL_EMA else 1.0, 50.0 if sl_modo == SL_EMA else 10.0, 2.0, 0.5)
                        if sl_modo != SL_USD:
                            st.caption("El TP en US$ por operación está disponible con el SL en dólares fijos.")
        _sep_filtro()
        with _sub():
            st.markdown("**Cierre parcial (opcional)**",
                        help="Una sola vez por operación, cuando el precio a favor llega al nivel que elijas, se cierra una parte "
                             "de la posición y el resto sigue hasta el TP o el SL. Opcionalmente, al cobrar el parcial el SL del "
                             "resto sube a la entrada más un nivel. Convive con el breakeven (queda el SL más favorable). "
                             "Si en la misma vela el precio toca el SL y el nivel del parcial, cuenta primero el SL.")
            _acc_cab_opc("parcial", _acc_lista, "sg")
            _PAR_NIV = {"Múltiplos de R": "r", "% del camino al TP": "pct_tp"}
            parcial_modo, parcial_valor, parcial_pct, parcial_mover, parcial_sl = "r", 1.5, 50.0, True, 0.05
            with st.container(key="acc_parcial"):
                parcial_on = _W(st).checkbox("Activar el cierre parcial", key="cierre_parcial")
                _acc_estado("parcial", parcial_on)
                if parcial_on:
                    _ops_par = [k_ for k_, v_ in _PAR_NIV.items() if v_ != "pct_tp" or salida_modo == "rr"]     # sin TP no hay % del camino al TP
                    if st.session_state.get(_wk("parcial_nivel_modo")) not in _ops_par:
                        st.session_state.pop(_wk("parcial_nivel_modo"), None)
                    parcial_modo = _PAR_NIV[_W(st).radio("Se cierra la parte cuando la operación gana", _ops_par, key="parcial_nivel_modo",
                                                         help="Múltiplos de R: 1 R es la distancia del SL. % del camino al TP: solo con TP fijo.")]
                    if parcial_modo == "r":
                        parcial_valor = _W(st).number_input("Nivel del parcial (múltiplos de R)", 0.1, 50.0, 1.5, 0.1, key="parcial_nivel_valor_r")
                    else:
                        parcial_valor = _W(st).number_input("Nivel del parcial (% del camino al TP)", 1.0, 99.0, 50.0, 5.0, key="parcial_nivel_valor_pct")
                    if salida_modo == "senal":
                        st.caption("Con salida por señal no hay TP, así que no se puede usar el % del camino al TP.")
                    parcial_pct = _W(st).number_input("Porcentaje de la posición que se cierra (%)", 1.0, 99.0, 50.0, 5.0, key="parcial_pct",
                                                      help="Se redondea al paso de volumen del símbolo (0,01 lotes). Si no se puede partir el lote, "
                                                           "no hay parcial; si lo que queda es menos que el lote mínimo, se cierra todo.")
                    _lt = float(_sv("lotes") or 0.10)
                    _fr = eng.fraccion_parcial(eng.Config(parcial_activo=True, parcial_pct=float(parcial_pct), lotes=_lt))
                    if _fr <= 0:
                        st.caption(f"Con {_lt:.2f} lotes no se puede cerrar esa parte (el paso es 0,01): el parcial no se aplica.")
                    elif _fr >= 1:
                        st.caption(f"Con {_lt:.2f} lotes lo que queda sería menos que el lote mínimo: el parcial cierra toda la posición.")
                    else:
                        _cer = round(_lt * _fr, 2)
                        st.caption(f"Con {_lt:.2f} lotes se cierran {_cer:.2f} y quedan {_lt - _cer:.2f} ({_fr * 100:.1f} % de la posición).")
                    parcial_mover = _W(st).checkbox("Al cobrar el parcial, mover el SL del resto", key="parcial_mover_sl", value=True)
                    parcial_sl = _W(st).number_input("Nivel del SL del resto (R sobre la entrada)", 0.0, 50.0, 0.05, 0.05, key="parcial_sl_nivel",
                                                     disabled=not parcial_mover)
        _sep_filtro()
        with _sub():
            st.markdown("**Breakeven (opcional)**",
                        help="Apenas el precio llega al nivel de activación (sin esperar al cierre de la vela) el SL se mueve a la "
                             "entrada más el nivel que elijas (0 = justo en la entrada; nunca menos que 0). Si el precio vuelve, "
                             "la operación cierra ahí. Ese cierre no cuenta como ganada ni perdida, no corta rachas ni dispara las "
                             "pausas, pero su resultado en R y en dinero sí entra a la expectativa y al balance.")
            _acc_cab_opc("be", _acc_lista, "sg")
            _BE_ACT = {"Múltiplos de R": "r", "US$ fijos": "usd", "% del camino al TP": "pct_tp"}
            _BE_NIV = {"Múltiplos de R sobre la entrada": "r", "US$ fijos sobre la entrada": "usd"}
            be_act_modo, be_act_valor, be_niv_modo, be_niv_valor = "r", 1.0, "r", 0.0
            with st.container(key="acc_be"):
                be_on = _W(st).checkbox("Activar el breakeven", key=cio.slug("Mover el SL a breakeven (opcional)"))
                _acc_estado("be", be_on)
                if be_on:
                    _ops_be = [k_ for k_, v_ in _BE_ACT.items() if v_ != "pct_tp" or salida_modo == "rr"]     # sin TP no hay % del camino al TP
                    if st.session_state.get(_wk("be_act_modo")) not in _ops_be:
                        st.session_state.pop(_wk("be_act_modo"), None)
                    be_act_modo = _BE_ACT[_W(st).radio("Se activa cuando la operación gana", _ops_be, key="be_act_modo", disabled=not be_on,
                                                       help="Múltiplos de R: 1 R es la distancia del SL. US$ fijos: ganancia flotante en dólares con los lotes "
                                                            "elegidos (se convierte a precio por símbolo, como el SL en US\\$). % del camino al TP: "
                                                            "solo con TP fijo.")]
                    if be_act_modo == "r":
                        be_act_valor = _W(st).number_input("Activación (múltiplos de R)", 0.1, 50.0, 1.0, 0.1, disabled=not be_on)
                    elif be_act_modo == "usd":
                        be_act_valor = _W(st).number_input("Activación (US$ de ganancia)", 1.0, 10_000_000.0, 100.0, 10.0, disabled=not be_on)
                    else:
                        be_act_valor = _W(st).number_input("Activación (% del camino al TP)", 1.0, 99.0, 50.0, 5.0, disabled=not be_on)
                    if salida_modo == "senal":
                        st.caption("Con salida por señal no hay TP, así que no se puede activar en % del camino al TP.")
                    be_niv_modo = _BE_NIV[_W(st).radio("Se mueve el SL a", list(_BE_NIV), key="be_niv_modo", disabled=not be_on)]
                    if be_niv_modo == "r":
                        be_niv_valor = _W(st).number_input("Nivel del SL (R sobre la entrada)", 0.0, 50.0, 0.0, 0.1, disabled=not be_on)
                    else:
                        be_niv_valor = _W(st).number_input("Nivel del SL (US$ sobre la entrada)", 0.0, 10_000_000.0, 0.0, 5.0, disabled=not be_on)
                    st.caption("En cuanto el precio llega al nivel de activación se mueve el SL, sin esperar al cierre de la vela. "
                               "0 = el SL queda justo en el precio de entrada.")
            if be_on and be_act_modo == "r" and be_niv_modo == "r" and be_niv_valor >= be_act_valor:
                st.error("El nivel del SL tiene que ser menor que la activación.")
        _sep_filtro()
        with _sub():
            st.markdown("**Cierre por tiempo (opcional)**",
                        help="Si la operación sigue abierta N velas después de la entrada y en ese momento va perdiendo lo indicado o peor, "
                             "se cierra a mercado al cierre de esa vela. Si va mejor, sigue como siempre (SL, TP, breakeven, etc.). Se evalúa "
                             "una sola vez por operación. Si dentro de esa vela se toca el SL o el TP, mandan ellos. Si el breakeven ya se "
                             "activó, no se aplica. Con cierre parcial, se aplica al resto. Las velas son las reales del archivo: los fines de "
                             "semana y los huecos no cuentan. Cuenta como una operación cerrada normal (ganada o perdida según su resultado).")
            _acc_cab_opc("ts", _acc_lista, "sg")
            tstop_velas, tstop_r = 24, -0.25
            with st.container(key="acc_ts"):
                tstop_on = _W(st).checkbox("Activar el cierre por tiempo", key="tstop_on")
                _acc_estado("ts", tstop_on)
                if tstop_on:
                    _TFMIN_ = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
                    tstop_velas = int(_W(st).number_input("Velas después de la entrada", 1, 5000, 24, 1, key="tstop_velas"))
                    _tf_ = globals().get("tf") or ""                       # la temporalidad solo se elige con MT5 directo; con CSV se detecta de los datos
                    _min_ = tstop_velas * _TFMIN_.get(_tf_, 0)
                    if _min_:
                        st.caption(f"{tstop_velas} velas {_tf_} = " + (f"{_min_ // 60} h" + (f" {_min_ % 60} min" if _min_ % 60 else "") if _min_ >= 60 else f"{_min_} min") + ".")
                    tstop_r = float(_W(st).number_input("Cerrar si va en (R) o peor", -50.0, 50.0, -0.25, 0.05, key="tstop_r",
                                                        help="Negativo: va perdiendo ese R o más (−0,25 = un cuarto del riesgo). 0: cerrar si no está en "
                                                             "ganancia. Positivo: cerrar si todavía no ganó ese R."))
                    st.caption("Se evalúa una sola vez, al cierre de esa vela; la operación se cierra a mercado con su spread. "
                               "No se aplica si el breakeven ya se activó.")
            re_nivel, re_modo, re_max, re_velas = "larga", "confirmacion", 1, 60
            re_adx_on, re_adx_min, re_di, re_cre_on, re_cre_n = True, 25.0, True, False, 3
            re_sl_ui, re_sl_val, re_rr_on, re_rr_val, re_lote_on, re_lote_val = "igual", 0.0, False, 1.0, True, 1.0
            reent_on = False
        if not ES_ESP:
            _sep_filtro()
            with _sub():
                st.markdown("**Reentrada (opcional)**",
                            help="En una tendencia fuerte el siguiente cruce tarda y se pierde gran parte del movimiento. Con la reentrada, "
                                 "después de una operación de esa tendencia que cerró en ganancia (R mayor que 0) se vuelve a entrar cuando "
                                 "el precio retrocede a la media. La tendencia dura hasta el cruce contrario. Se repite la misma entrada: "
                                 "mismo SL, TP, breakeven, cierre parcial y filtros (salvo que le pongas SL, TP o lotaje propios). Una sola posición a la vez. La reentrada exige además "
                                 "una confirmación de ADX (más abajo).")
                _acc_cab_opc("re", _acc_lista, "sg")
                re_nivel, re_modo, re_max, re_velas = "larga", "confirmacion", 1, 60
                re_adx_on, re_adx_min, re_di, re_cre_on, re_cre_n = True, 25.0, True, False, 3
                re_sl_ui, re_sl_val, re_rr_on, re_rr_val, re_lote_on, re_lote_val = "igual", 0.0, False, 1.0, True, 1.0
                with st.container(key="acc_re"):
                    reent_on = _W(st).checkbox("Activar la reentrada", key="reentrada_on")
                    _acc_estado("re", reent_on)
                    if reent_on:
                        if modo_senal == "cruce":
                            re_nivel = {f"{MEDIA} larga": "larga", f"{MEDIA} corta": "corta"}[_W(st).radio(
                                "Retroceso hasta la", [f"{MEDIA} larga", f"{MEDIA} corta"], key="re_nivel", horizontal=True)]
                        else:
                            st.caption("Retroceso hasta la media del modo «precio» (hay una sola).")
                        _RE_MODOS = {"Confirmación: toca la media y cierra a favor": "confirmacion", "Orden límite en la media": "limite"}
                        re_modo = _RE_MODOS[_W(st).radio("Cómo entrar", list(_RE_MODOS), key="re_modo",
                                                         help="Confirmación: la vela toca la media y cierra del lado de la tendencia; se entra al cierre. "
                                                              "Orden límite: se entra en la media, con el valor que tenía al cierre de la vela anterior "
                                                              "(más barato, pero entra también en retrocesos que siguen de largo).")]
                        re_max = int(_W(st).radio("Reentradas por tendencia", [1, 2], key="re_max", horizontal=True,
                                                  help="Con 2, la segunda se hace solo si la primera también cerró en ganancia."))
                        re_velas = _W(st).number_input("Caducidad (velas desde el cruce)", 1, 5000, 60, 10, key="re_velas",
                                                       help="Pasadas estas velas desde el cruce ya no se reentra, aunque la tendencia siga.")
                        st.markdown("**SL y TP de la reentrada**")
                        _RE_SL = {"Igual que la entrada": "igual", "Múltiplo de ATR": "atr", "Dólares fijos": "usd"}
                        re_sl_ui = _RE_SL[_W(st).radio("SL de la reentrada", list(_RE_SL), key="re_sl_modo",
                                                       help="Con un SL propio la reentrada puede ser una operación más corta. El lotaje se recalcula "
                                                            "solo para arriesgar los mismos US$ que la entrada por cruce (un SL más corto = más lotes; "
                                                            "uno más largo = menos). Nunca arriesga más que la entrada.")]
                        if re_sl_ui == "atr":
                            re_sl_val = _W(st).number_input("SL de la reentrada (múltiplo de ATR)", 0.1, 20.0, 1.0, 0.1, key="re_sl_atr")
                        elif re_sl_ui == "usd":
                            re_sl_val = _W(st).number_input("SL de la reentrada (US$ con el lote de la entrada)", 1.0, 10_000_000.0, 50.0, 10.0,
                                                            key="re_sl_usd")
                        re_rr_on = _W(st).checkbox("TP propio (R:R)", key="re_rr_on",
                                                   help="Apagado: el mismo R:R que la entrada. Prendido: un objetivo propio, por ejemplo 1:1 "
                                                        "para una operación más corta. No se usa si la salida es por señal.")
                        if re_rr_on:
                            re_rr_val = _W(st).number_input("R:R de la reentrada", 0.1, 50.0, 1.0, 0.1, key="re_rr")
                        if re_sl_ui != "igual":
                            re_lote_on = _W(st).checkbox("Limitar el lotaje de la reentrada", value=True, key="re_lote_on",
                                                         help="Con un SL corto el lote recalculado puede ser muy grande: el spread pesa más, el "
                                                              "deslizamiento se multiplica y puede chocar con el máximo de la cuenta. Si el lote "
                                                              "calculado supera el tope, esa reentrada NO se hace.")
                            re_lote_val = _W(st).number_input("Lotaje máximo de la reentrada", 0.01, 1000.0, 1.0, 0.1, key="re_lote_max",
                                                              disabled=not re_lote_on)
                            st.caption("El lote se redondea hacia abajo al paso del símbolo; si queda por debajo del mínimo, no se reentra.")
                        st.markdown("**Confirmación de ADX**")
                        re_adx_on = _W(st).checkbox("ADX mínimo", value=True, key="re_adx_on")
                        re_adx_min = _W(st).number_input("ADX mínimo para reentrar", 1.0, 100.0, 25.0, 1.0, key="re_adx_min", disabled=not re_adx_on)
                        re_di = _W(st).checkbox("DI a favor de la operación", value=True, key="re_di",
                                                help="Para una compra, +DI por encima de −DI; para una venta, al revés. El ADX solo mide la fuerza, "
                                                     "no la dirección.")
                        re_cre_on = _W(st).checkbox("ADX creciente", key="re_cre_on",
                                                    help="El ADX tiene que ser mayor que el de hace N velas. En un retroceso el ADX suele aflojar: "
                                                         "exigirlo puede dejar afuera buenas reentradas.")
                        re_cre_n = _W(st).number_input("Velas para comparar el ADX", 1, 50, 3, 1, key="re_cre_n", disabled=not re_cre_on)
                        st.caption("Los filtros del cruce (sesión, SMA, ADX general, etc.) se vuelven a evaluar en cada reentrada. "
                                   "Solo se reentra después de una operación cerrada con R mayor que 0.")
        _sep_filtro()
        # El ATR solo interviene si el SL va en múltiplos de ATR o si algún filtro lo usa (los filtros se definen más abajo:
        # sus valores ya están en session_state al comienzo de cada ejecución).
        with _sub():
            usa_atr = (sl_modo == SL_ATR or bool(_sv("f_atr"))
                       or (bool(_sv("f_sma")) and float((_sv("f_sma_dist") or 0) or 0) > 0)
                       or (bool(_sv("f_vwap")) and float((_sv("f_vwap_dist") or 0) or 0) > 0))
            st.markdown("**Período ATR (compartido)**",
                        help="Es un solo valor para toda la estrategia: lo usan el SL en múltiplos de ATR, el filtro ATR y la distancia mínima a la SMA o al VWAP.")
            _acc_cab_opc("atr", _acc_lista, "sg")
            with st.container(key="acc_atr"):
                atr_per = _W(st).number_input("Período ATR (compartido)", 2, 200, 14, disabled=not usa_atr,
                                          help="Es un solo valor para toda la estrategia: lo usan el SL en múltiplos de ATR, el filtro ATR y la distancia mínima a la SMA o al VWAP.")
                if not usa_atr:
                    st.caption("Desactivado: con SL en dólares o en % del precio y sin filtros que usen ATR, este valor no interviene.")
        _acc_css(_acc_lista, _acc_activos, "sg", ("pb", "rtam"))

    with st.expander("4. Filtros de estructura y contexto", expanded=False):
        with _sub():
            _acc_lista, _acc_activos = [], set()
            sma_on = _W(st).checkbox("Filtro SMA", key="f_sma")
            if sma_on:
                _acc_activos.add("sma")
                _acc_cab("sma", _acc_lista, "ctx")
                with st.container(key="acc_sma"):
                    sma_per = _W(st).number_input("Período SMA", 2, 1000, 200)
                    sma_dist = _W(st).number_input("Distancia mínima al cierre (múltiplos de ATR, 0 = sin)", 0.0, value=0.0, step=0.1, key="f_sma_dist")
                    sma_pend = _W(st).number_input("Pendiente a favor: N velas (0 = sin)", 0, 500, 0)
            else:
                sma_per, sma_dist, sma_pend = 200, 0.0, 0
        _sep_filtro()
        with _sub():
            tm_on = _W(st).checkbox("Filtro de tendencia mayor", key="f_tm",
                                    help="Opera solo a favor de la tendencia de una o dos temporalidades mayores: compras con el cierre de esa temporalidad sobre su SMA, "
                                         "ventas con el cierre debajo. Se usa siempre la última vela mayor ya cerrada (no mira el futuro). Adentro elegís cuáles usar: "
                                         "una sola o las dos (si están las dos, se exigen las dos).")
            _TFS_TM = list(eng.TF_MINUTOS)
            _tmv = {"tm1": (False, "H1", 200), "tm2": (False, "H4", 200)}
            if tm_on:
                _acc_activos.add("tm")
                _acc_cab("tm", _acc_lista, "ctx")
                with st.container(key="acc_tm"):
                    for _k, _n, _tf0 in (("tm1", 1, "H1"), ("tm2", 2, "H4")):
                        _on = _W(st).checkbox(f"Tendencia mayor {_n}", key=f"f_{_k}")
                        _tf, _per = _tf0, 200
                        if _on:
                            _tf = _W(st).selectbox(f"Temporalidad de la tendencia mayor {_n}", _TFS_TM, index=_TFS_TM.index(_tf0),
                                                   help="Tiene que ser mayor a la de las velas con las que operás. Con M5, lo más útil suele ser H1 y H4.")
                            _per = _W(st).number_input(f"Período de la SMA de la tendencia mayor {_n}", 2, 2000, 200,
                                                       help="200 es el estándar. Cuidado con el arranque del historial: la SMA necesita ese número de velas mayores "
                                                            "para existir (200 velas H4 son más de un mes) y hasta entonces no se opera.")
                        _tmv[_k] = (bool(_on), _tf, int(_per))
                    if not any(v[0] for v in _tmv.values()):
                        st.caption("Activá al menos una de las dos tendencias para que el filtro actúe.")
        _sep_filtro()
        with _sub():
            vwap_on = _W(st).checkbox("Filtro VWAP (diario)", key="f_vwap")
            if vwap_on:
                _acc_activos.add("vwap")
                _acc_cab("vwap", _acc_lista, "ctx")
                with st.container(key="acc_vwap"):
                    vwap_dist = _W(st).number_input("Distancia mínima al VWAP (múltiplos de ATR, 0 = sin)", 0.0, value=0.5, step=0.1, key="f_vwap_dist",
                                                help="Regla práctica habitual: exigir al menos 0,5 ATR de distancia para no operar en la zona de ruido pegada al VWAP.")
                    vwap_min = _W(st).number_input("Minutos mínimos desde el inicio del día", 0, 1440, 30, 5,
                                               help="No se filtra en los primeros minutos del día: al abrir el VWAP es casi igual al precio. "
                                                    "Práctica habitual: ignorar la primera media hora.")
                    st.caption("VWAP del día (precio típico × volumen de ticks), reiniciado en cada día del servidor. "
                               "Largos solo con el cierre sobre el VWAP; cortos solo debajo. Necesita velas menores a D1.")
            else:
                vwap_dist, vwap_min = 0.5, 30
        _sep_filtro()
        with _sub():
            _VP_REGLAS = {"A. Sesgo por POC": "poc",
                          "B. Fuera del área de valor": "fuera",
                          "C. Dentro del área de valor": "dentro"}
            _VP_EXPLICA = {"poc": "Compras con el cierre sobre el POC y ventas con el cierre bajo el POC.",
                           "fuera": "Compras solo con el cierre sobre el VAH y ventas solo con el cierre bajo el VAL. Dentro del área de valor no se opera.",
                           "dentro": "Opera solo con el cierre entre el VAL y el VAH (compras y ventas). Fuera del área de valor no se opera."}
            vp_on = _W(st).checkbox("Filtro Volume Profile", key="f_vp",
                                    help="Arma el perfil de volumen (volumen de ticks por nivel de precio) de los últimos días completos ya cerrados y lo congela durante todo el día. "
                                         "De ahí salen tres niveles: el POC (precio con más volumen), y el VAL y el VAH (piso y techo del área donde se negoció el 70 % del volumen). "
                                         "Adentro elegís la regla que usa esos niveles para dejar pasar o descartar cada señal.")
            vp_regla, vp_dias, vp_esc = "poc", 1, 1.0
            if vp_on:
                _acc_activos.add("vp")
                _acc_cab("vp", _acc_lista, "ctx")
                with st.container(key="acc_vp"):
                    _vp_et = _W(st).selectbox("Regla del Volume Profile", list(_VP_REGLAS),
                                              help="A: sesgo, a favor del lado del POC. B: continuación, solo con el precio ya fuera del área de valor (deja pasar pocas señales). "
                                                  "C: rango, solo con el precio dentro del área de valor.")
                    vp_regla = _VP_REGLAS[_vp_et]
                    st.caption(_VP_EXPLICA[vp_regla])
                    vp_dias = _W(st).number_input("Días de perfil", 1, 60, 1, key="f_vp_dias",
                                                  help="1 = el día anterior completo (día CE(S)T, con las tres sesiones). Con más, se junta el volumen de los últimos N días con datos como si fueran uno solo; el fin de semana no cuenta.")
                    vp_esc = _W(st).number_input("Escalón de precio (en unidades de precio)", 0.01, 1000.0, 1.0, 0.25, key="f_vp_esc",
                                                 help="Alto de cada nivel del perfil, en unidades de precio. En el oro, 1 (un dólar) da entre 30 y 80 niveles por día. Más chico = perfil más ruidoso; más grande = menos detalle.")
                    st.caption("Volumen de ticks de todo el día anterior, sin importar el filtro de sesión. Los niveles son fijos durante el día. "
                               "Los días con menos de 6 horas de velas (domingos, feriados) no cuentan, y sin esos días de historial previo las señales se descartan. "
                               "El corte del día usa el desfase del servidor (el del filtro de sesión o el de «8. Reglas de la cuenta»).")
        _acc_css(_acc_lista, _acc_activos, "ctx", ("sma", "tm", "vwap", "vp"))

    with st.expander("5. Filtros de dinámica, régimen y volatilidad", expanded=False):
        with _sub():
            _acc_lista, _acc_activos = [], set()
            adx_on = _W(st).checkbox("Filtro ADX")
            if adx_on:
                _acc_activos.add("adx")
                _acc_cab("adx", _acc_lista, "reg")
                with st.container(key="acc_adx"):
                    adx_per = _W(st).number_input("Período ADX", 2, 100, 14)
                    adx_min = _W(st).number_input("ADX mínimo", 0.0, 100.0, 20.0)
                    adx_max = _W(st).number_input("ADX máximo (0 = sin)", 0.0, 100.0, 0.0)
                    adx_cre = _W(st).number_input("ADX creciente: N velas (0 = sin)", 0, 200, 0)
            else:
                adx_per, adx_min, adx_max, adx_cre = 14, 20.0, 0.0, 0
        _sep_filtro()
        with _sub():
            rango_on = _W(st).checkbox("Filtro de rango (ratio de eficiencia)", key="f_rango",
                                   help="Mide cuánto avanzó el precio en las últimas N velas respecto de todo lo que se movió: 1 = tendencia "
                                        "limpia, 0 = va y viene sin avanzar (rango). Si el ratio es menor al mínimo, la señal no se opera.")
            if rango_on:
                _acc_activos.add("rango")
                _acc_cab("rango", _acc_lista, "reg")
                with st.container(key="acc_rango"):
                    rango_vent = _W(st).number_input("Ventana (velas)", 2, 500, 20, key="rango_vent")
                    rango_min = _W(st).number_input("Ratio mínimo (0 a 1)", 0.0, 1.0, 0.30, 0.05, format="%.2f", key="rango_min")
                    st.caption("Valor de partida: ventana 20, mínimo 0,30. Más alto = más exigente (opera menos). "
                               "Se parece al ADX: probá uno u otro con la ablación antes de usar los dos.")
            else:
                rango_vent, rango_min = 20, 0.30
        _sep_filtro()
        with _sub():
            atr_on = _W(st).checkbox("Filtro ATR", key="f_atr")
            if atr_on:
                _acc_activos.add("atr")
                _acc_cab("atr", _acc_lista, "reg")
                with st.container(key="acc_atr"):
                    atr_min = _W(st).number_input("ATR mínimo (% del precio, 0 = sin)", 0.0, value=0.0, step=0.01, format="%.3f")
                    atr_max = _W(st).number_input("ATR máximo (% del precio, 0 = sin)", 0.0, value=0.0, step=0.01, format="%.3f")
                    rel_on = _W(st).checkbox("Modo relativo (ATR / promedio de N velas)")
                    if rel_on:
                        rel_n = _W(st).number_input("N velas", 5, 500, 100)
                        rel_min = _W(st).number_input("Relativo mínimo", 0.0, value=0.8, step=0.1)
                        rel_max = _W(st).number_input("Relativo máximo", 0.0, value=2.0, step=0.1)
                    else:
                        rel_n, rel_min, rel_max = 0, 0.0, 0.0
            else:
                atr_min = atr_max = rel_n = rel_min = rel_max = 0
        _acc_css(_acc_lista, _acc_activos, "reg", ("adx", "rango", "atr"))

    with st.expander("6. Filtro de sesión", expanded=False):
        with _sub():
            ses_on = _W(st).checkbox("Filtro de sesión y horario", key="filtro_de_sesion",
                                 help="Sin marcar, el bot opera 24/5: toma cruces a cualquier hora en que el mercado esté "
                                      "abierto, sin filtro y sin necesitar el desfase del servidor. Marcado, solo toma cruces dentro de las "
                                      "sesiones elegidas (Tokio, Londres, Nueva York) y, si querés, dentro de un rango horario "
                                      "de cada una, en hora Argentina. Las tres sesiones juntas dejan afuera unas 4 a 5 horas por día "
                                      "(después del cierre de Nueva York y antes de Tokio, y entre Tokio y Londres).")
            if not ses_on:
                st.caption("Sin marcar: 24/5, todo el mercado.")
        if not ses_on:
            for _n_ in SESIONES:
                st.session_state[f"_acc_prev_{cio.slug(_n_)}"] = False
        horarios_ses, cortes_ses = None, None
        _sin_pausa, _cortes = [], {}
        if ses_on:
            sesiones, _acc_lista, _acc_activos = [], [], set()
            _hoy = date.today()
            _rangos, _nombre_plaza = {}, {"Tokio": "Tokio", "Londres": "Londres", "Nueva York": "Nueva York"}
            for _nom in SESIONES:
                _sep_filtro()
                with _sub():
                    _id_ses = cio.slug(_nom)
                    if _W(st).checkbox(_nom, value=True, key=f"sesion_{_id_ses}", help=(
                            f"Marcada, el bot toma cruces dentro de la sesión de {_nom}. Adentro podés limitar su horario, sacarle la pausa de "
                            "mediodía o recortarle un tramo, siempre en hora Argentina.")):
                        sesiones.append(_nom)
                        _acc_activos.add(_id_ses)
                        _acc_cab(_id_ses, _acc_lista, "ses")
                        with st.container(key=f"acc_{_id_ses}"):
                            _ini_a, _fin_a = sesmod.ventana_art(_nom, _hoy)
                            _lim = _W(st).checkbox(f"Limitar horario de {_nom} (hora Argentina)", key=f"limitar_horario_de_{cio.slug(_nom)}", help=(
                                "Por defecto la sesión se mide completa. Al marcarlo elegís el rango en hora Argentina; arranca cuando abre la "
                                "bolsa de esa plaza. Se guarda como hora de esa plaza, así que sigue el horario de verano solo."))
                            if _lim:
                                _c1, _c2 = st.columns(2)
                                _d = _W(_c1).time_input("Desde", _hora(int(_ini_a), int(round((_ini_a % 1) * 60))), step=900,
                                                        key=cio.slug(f"{_nom}: desde (hora Argentina)"))
                                _h = _W(_c2).time_input("Hasta", _hora(int(_fin_a), int(round((_fin_a % 1) * 60))), step=900,
                                                        key=cio.slug(f"{_nom}: hasta (hora Argentina)"))
                                _rangos[_nom] = (_d.hour + _d.minute / 60.0, _h.hour + _h.minute / 60.0)
                                try:
                                    _zona = sesmod.SESIONES_LOCAL[_nom][0]
                                    _l1, _l2 = (sesmod.art_a_local(x, _zona, _hoy) for x in _rangos[_nom])
                                    st.caption(f"= {_l1 // 1:02.0f}:{round((_l1 % 1) * 60):02d} a {_l2 // 1:02.0f}:{round((_l2 % 1) * 60):02d} hora local de "
                                               f"{_nom}. " + ("Tokio no cambia de horario." if _nom == "Tokio" else "Se corre solo con el horario de verano."))
                                except Exception:
                                    pass
                            else:
                                st.caption(f"{_nom} completa: {_ini_a // 1:02.0f}:{round((_ini_a % 1) * 60):02d} a "
                                           f"{_fin_a // 1:02.0f}:{round((_fin_a % 1) * 60):02d} hora Argentina (hoy).")
                            _pa, _pb = sesmod.pausa_art(_nom, _hoy)
                            _hm = lambda x: f"{int(round(x * 60)) % 1440 // 60:02d}:{int(round(x * 60)) % 60:02d}"
                            if _W(st).checkbox(f"Excluir pausa de mediodía de {_nom}", key=f"excluir_pausa_de_{cio.slug(_nom)}", help=(
                                    "Opera la sesión salvo en su pausa de mediodía. Se excluyen las velas que abren desde el inicio de la pausa "
                                    "hasta antes del fin (en M5 con la pausa de 11:30 a 12:30, de la vela 11:30 a la 12:25). Solo bloquea "
                                    "entradas nuevas: lo que ya está abierto sigue. La pausa es fija y se guarda en hora de esa plaza, "
                                    "así que sigue el horario de verano sola.")):
                                _sin_pausa.append(_nom)
                                _z = sesmod.PAUSAS_LOCAL[_nom][0]
                                st.caption(f"Sin pausa: {_hm(_pa)} a {_hm(_pb)} hora Argentina (hoy) = "
                                           f"{_hm(sesmod.PAUSAS_LOCAL[_nom][1])} a {_hm(sesmod.PAUSAS_LOCAL[_nom][2])} hora local de {_nom}. "
                                           + ("Tokio no cambia de horario." if _nom == "Tokio" else "Se corre sola con el horario de verano."))
                            if _W(st).checkbox(f"Recortar un horario de {_nom} (hora Argentina)", key=f"recortar_un_horario_de_{cio.slug(_nom)}", help=(
                                    "Le descuenta a la sesión un tramo que elijas, en hora Argentina, además de la pausa de mediodía y del rango si "
                                    "los usás. Bloquea entradas nuevas en las velas que abren desde el inicio hasta antes del fin del tramo; lo "
                                    "que ya está abierto sigue. Si el inicio es mayor que el fin, el tramo cruza la medianoche. Se guarda como "
                                    "hora de esa plaza, así que sigue el horario de verano solo.")):
                                _fx = lambda x: _hora(int(x % 24), int(round((x % 1) * 60)))
                                _k1, _k2 = st.columns(2)
                                _cd = _W(_k1).time_input("Desde", _fx(_fin_a - 1.0), step=900, key=cio.slug(f"{_nom}: recorte desde (hora Argentina)"))
                                _ch = _W(_k2).time_input("Hasta", _fx(_fin_a), step=900, key=cio.slug(f"{_nom}: recorte hasta (hora Argentina)"))
                                _cortes[_nom] = (_cd.hour + _cd.minute / 60.0, _ch.hour + _ch.minute / 60.0)
                                try:
                                    _zc = sesmod.SESIONES_LOCAL[_nom][0]
                                    _c1, _c2 = (sesmod.art_a_local(x, _zc, _hoy) for x in _cortes[_nom])
                                    st.caption(f"= {_hm(_c1)} a {_hm(_c2)} hora local de {_nom}. "
                                               + ("Tokio no cambia de horario." if _nom == "Tokio" else "Se corre solo con el horario de verano."))
                                    _hor_n = sesmod.horarios_con_rangos({_nom: _rangos[_nom]}, _hoy) if _nom in _rangos else None
                                    if not sesmod.corte_toca_sesion(_nom, (_c1, _c2), _hor_n):
                                        st.warning(f"Ese tramo cae fuera de lo que opera {_nom} (con el rango elegido): no cambia nada.")
                                except Exception:
                                    pass
            try:
                horarios_ses = sesmod.horarios_con_rangos(_rangos, _hoy) if _rangos else None
            except ValueError as e:
                st.error(str(e))
            try:
                cortes_ses = sesmod.cortes_con_rangos(_cortes, _hoy) if _cortes else None
            except ValueError as e:
                st.error(str(e))
            _sep_filtro()
            with _sub():
                st.markdown("**Desfase del servidor**",
                            help="La diferencia entre la hora del servidor de MT5 y GMT. Con ella se ubican las sesiones en la hora del servidor. "
                                 "Medila con el mercado abierto.")
                _acc_cab_opc("srv", _acc_lista, "ses")
                with st.container(key="acc_srv"):
                    if ES_ESP:
                        offset, dst = rup_offset, rup_dst
                        st.caption("El desfase del servidor es el del menú 3 (el mismo para toda la página).")
                    else:
                        offset = _W(st).number_input("Desfase del servidor en invierno (GMT+2 → 2)", -12.0, 14.0, 2.0, 1.0)
                        dst = _W(st).checkbox("El servidor cambia de hora con EE.UU.", True)
                    st.caption("Confirmá el desfase midiéndolo con el mercado abierto. Los horarios de "
                               "las sesiones se mueven con el horario de verano de cada plaza. En BTC el "
                               "filtro se desactiva solo (opera 24/7).")
            _acc_css(_acc_lista, _acc_activos, "ses", tuple(cio.slug(n_) for n_ in SESIONES))
        else:
            sesiones, offset, dst = list(SESIONES), None, True

    with st.expander("7. Lotaje y dinero", expanded=False):
        with _sub():
            lotes = _W(st).number_input("Lotes", 0.01, 1000.0, 0.10, 0.01, format="%.2f")
            tick_size_man, tick_value_man = 0.01, 1.0
            if any(s not in specs for s in datos):
                tick_size_man = _W(st).number_input("tick_size del símbolo", 0.00001, value=0.01, format="%.5f")
                tick_value_man = _W(st).number_input("tick_value (US$ por tick con 1 lote)", 0.00001, value=1.0, format="%.5f")
                st.caption("Sin MT5 directo no se conocen estos datos: los valores por defecto son los del oro. "
                           "En MT5: clic derecho en el símbolo → Especificación.")
            else:
                st.caption("tick_size, tick_value y el paso de lote se leen de cada símbolo en MT5.")
                for _s_, _sp_ in specs.items():
                    if _sp_.get("tick_value_corregido"):
                        st.warning(f"{_s_}: el servidor informa un valor del tick que no cuadra con el contrato "
                                   f"({_sp_['tick_value_informado']:g} contra {_sp_['tick_value']:g} por tick con 1 lote). "
                                   f"Se usa el tamaño del contrato ({_sp_['contrato']:g}), que es lo que el servidor usa para calcular el resultado real.")
        _sep_filtro()
        with _sub():
            vpu_forzar = _W(st).checkbox("Forzar el valor por 1,00 de precio", key="vpu_forzar",
                                         help="Para cuando el servidor informa mal el valor del tick y la corrección automática no alcanza. "
                                              "Es el dinero que mueve 1 lote por cada 1,00 de precio (el oro con contrato de 100 onzas: 100). "
                                              "Manda sobre lo que lee de MT5 o lo que cargaste arriba, y también se usa en el bot.")
            vpu_forzado = _W(st).number_input("US$ por cada 1,00 de precio con 1 lote", 0.0001, 100_000_000.0, 100.0, 1.0, key="vpu_forzado",
                                              disabled=not vpu_forzar)
        _sep_filtro()
        with _sub():
            comision = _W(st).number_input("Comisión por lote (US$)", 0.0, value=0.0)
        _sep_filtro()
        with _sub():
            capital = _W(st).number_input("Capital de la cuenta (US$)", 0.0, 100_000_000.0, 100_000.0, 1000.0)
            st.caption("Capital inicial: sobre él se calculan los límites de pérdida y se estima, en la conclusión final, "
                       "el riesgo de tocarlos.")
        _sep_filtro()
        with _sub():
            retiro_on = _W(st).checkbox("Retirar al llegar al objetivo",
                                    help="La cuenta retira TODA la ganancia del ciclo cuando llega al objetivo y el balance vuelve al capital "
                                         "inicial. «Cuenta quemada» pasa a contar los retiros: sin el colchón de lo ganado, una mala racha "
                                         "puede quemarla. El piso trailing se mantiene en el máximo anterior y el retiro no cuenta como "
                                         "pérdida del día. Solo el backtest: el bot opera con el balance real y los retiros los hacés vos.")
            retiro_pct = _W(st).number_input("Objetivo por retiro (% del capital inicial)", 0.5, 100.0, 5.0, 0.5, disabled=not retiro_on)

    with st.expander("8. Reglas de la cuenta", expanded=False):
        with _sub():
            reglas_on = _W(st).checkbox("Aplicar reglas de cuenta en el backtest", value=True,
                                    help="Tildado: el backtest simula la cuenta en orden cronológico y respeta los límites y controles de "
                                         "abajo (las operaciones bloqueadas no cuentan). Destildado: funciona como hasta ahora, sin "
                                         "cuenta. Los valores quedan cargados y el bot de MT5 los usa igual.")
            MODOS_DIA = ["Trailing", "Estático"]
            MODOS_TOT = ["Estático", "Trailing"]
        _sep_filtro()
        with _sub():
            perd_dia = _W(st).number_input("Pérdida diaria máx. (%)", 0.0, 100.0, 5.0, 0.5)
            modo_dia = {MODOS_DIA[0]: "trailing", MODOS_DIA[1]: "estatico"}[_W(st).radio(
                "Modo diario", MODOS_DIA, horizontal=True,
                help="Trailing: el límite es un % del balance con el que empezó el día y se recalcula cada día. "
                     "Estático: un monto fijo en dólares (el % del capital inicial) que se resta del balance de inicio del día.")]
            st.caption("0 = sin límite. Se vigila el equity (incluye lo flotante). Valor habitual en las prop firms: 5% del capital.")
        _sep_filtro()
        with _sub():
            perd_tot = _W(st).number_input("Pérdida total máx. (%)", 0.0, 100.0, 10.0, 0.5)
            modo_tot = {MODOS_TOT[0]: "estatico", MODOS_TOT[1]: "trailing"}[_W(st).radio(
                "Modo total", MODOS_TOT, horizontal=True,
                help="Estático: el piso es fijo (capital inicial menos el %). Trailing: el piso sube con "
                     "el balance máximo alcanzado y nunca baja.")]
            st.caption("0 = sin límite. Valor habitual en las prop firms: 10% del capital inicial, con el piso fijo.")
        _sep_filtro()
        with _sub():
            colchon = _W(st).number_input("Colchón antes del límite (%)", 0.0, 50.0, 1.0, 0.5)
            st.caption("Se resta a los dos límites: el bot y el backtest frenan ese margen antes del límite real, para cubrir "
                       "saltos de precio y slippage. Con 5% y colchón 1%, frena en 4%.")
            _ef_d = max(perd_dia - colchon, 0.0) if perd_dia > 0 else 0.0
            _ef_t = max(perd_tot - colchon, 0.0) if perd_tot > 0 else 0.0
            if (0 < perd_dia <= colchon) or (0 < perd_tot <= colchon):
                st.error("El colchón tiene que ser menor que los límites.")
            else:
                _txt_d = (f"diario {_ef_d:g} % (US$ {_ef_d / 100 * capital:,.0f})".replace(",", ".") if _ef_d else "diario: sin límite")
                _txt_t = (f"total {_ef_t:g} %" + (f" (piso US$ {capital * (1 - _ef_t / 100):,.0f})".replace(",", ".")
                                                  if modo_tot == "estatico" else " (desde el máximo)") if _ef_t else "total: sin límite")
                st.info(f"**Límites efectivos** (los usan el backtest y el bot)\n\n- {_txt_d}\n- {_txt_t}")
        _sep_filtro()
        with _sub():
            proteger = _W(st).checkbox("No abrir si el SL, perdiendo al máximo, rompe un límite", value=True,
                                   help="Evita que una sola operación lleve la cuenta por debajo del límite diario o total. "
                                        "Sin esto, una operación abierta se cierra cuando el equity toca el límite.")
            riesgo_on = _W(st).checkbox("Riesgo máximo por operación (% del capital)",
                                    help="Si el riesgo del SL de una operación supera este porcentaje, la operación se saltea. "
                                         "Los lotes siguen siendo fijos.")
            riesgo_pct = _W(st).number_input("Máximo por operación (%)", 0.05, 100.0, 1.0, 0.25, disabled=not riesgo_on)
        _sep_filtro()
        with _sub():
            consistencia = _W(st).number_input("Consistencia (% máximo del mejor día)", 0.0, 100.0, 0.0, 5.0, key="consistencia_pct", disabled=not retiro_on,
                                               help="Regla de consistencia de muchas firmas: la ganancia del mejor día no puede pasar de este porcentaje de "
                                                    "lo que retirás. Con retiro de US$ 1.000 y 20 %, el mejor día no puede pasar de US$ 200. Si no se cumple al "
                                                    "llegar al objetivo, el retiro espera hasta que la ganancia sea al menos el mejor día ÷ consistencia. "
                                                    "0 = sin regla. Necesita «Retirar al llegar al objetivo» (menú 7). Solo en el backtest. Más abajo, en los resultados, hay un botón que sugiere lotaje y RR.")
            if not retiro_on:
                st.caption("La consistencia actúa sobre los retiros: tildá «Retirar al llegar al objetivo» en el menú 7 para usarla.")
        _sep_filtro()
        with _sub():
            if ES_ESP:
                offset_dia = rup_offset
                st.caption("El desfase del servidor es el del menú 3 (el mismo para toda la página).")
            else:
                offset_dia = _W(st).number_input("Desfase del servidor en invierno (GMT+2 → 2)", -12.0, 14.0, 2.0, 1.0, key="offset_dia")
                st.caption("Medilo con el mercado abierto (hora de «Observación de mercado» menos GMT); es el mismo dato del filtro de sesión. "
                           "Con el corte «Europa Central» sirve para cortar el día a medianoche CE(S)T.")
            _CORTES = {"Medianoche de Europa Central (CE(S)T)": "europa", "Medianoche del servidor (hora de la plataforma)": "servidor"}
            corte_dia = _CORTES[_W(st).radio("Corte del día (límite diario, mejor día, consistencia)", list(_CORTES), key="corte_dia",
                                             help="A qué hora se reinicia el límite diario: depende de la prop firm. Algunas lo reinician a la "
                                                  "medianoche de Europa Central y otras a la medianoche de la plataforma (el reloj del MT5). "
                                                  "Mirá la regla de tu cuenta. Con la plataforma en GMT+2 en invierno y GMT+3 en verano, la "
                                                  "medianoche del servidor cae una hora antes que la de Europa Central.")]
            if corte_dia == "servidor":
                st.caption("Los datos tienen que estar en la hora del servidor de esa cuenta (así los baja MT5).")
        _sep_filtro()
        with _sub():
            finde_mant = _W(st).checkbox("Mantener posición el fin de semana", value=True, help=(
                "Tildado: las operaciones abiertas el viernes siguen abiertas hasta el lunes, como hasta ahora. Destildado: toda operación "
                "abierta se cierra el viernes un minuto antes del cierre del mercado de Nueva York (17:00 de Nueva York), en el estado "
                "en que esté, y cuenta para las estadísticas como cualquier otro cierre (ganada o perdida según su resultado). Las "
                "órdenes pendientes del pullback también se cancelan. En el backtest el cierre se hace en la última vela de la semana "
                "(la que queda antes del hueco del fin de semana) y paga el spread."))
            finde_vie_on, finde_vie_ny = False, None
            if not finde_mant:
                finde_vie_on = _W(st).checkbox("No abrir operaciones el viernes desde una hora (opcional)", value=True, help=(
                    "Con una operación que cierra el viernes por fin de semana, entrar muy tarde deja poco tiempo para que llegue al TP y "
                    "paga el spread para nada. Desde la hora elegida el viernes ya no se abren operaciones ni se dejan órdenes "
                    "pendientes. La hora se carga en hora Argentina y se guarda como hora de Nueva York, así que sigue el horario de "
                    "verano. Para medirlo, probá con y sin esta opción."))
                _fvd = _W(st).time_input("No abrir operaciones el viernes desde (hora Argentina)", _hora(14, 0), step=900, disabled=not finde_vie_on)
                _hoy_f = date.today()
                _cierre_art = sesmod.local_a_art(17.0 - 1.0 / 60.0, "America/New_York", _hoy_f)
                _fm = lambda x: f"{int(round(x * 60)) % 1440 // 60:02d}:{int(round(x * 60)) % 60:02d}"
                if finde_vie_on:
                    finde_vie_ny = sesmod.art_a_local(_fvd.hour + _fvd.minute / 60.0, "America/New_York", _hoy_f)
                    st.caption(f"= {_fm(finde_vie_ny)} hora de Nueva York. Se corre sola con el horario de verano. El viernes se cierra todo "
                               f"a las 16:59 de Nueva York ({_fm(_cierre_art)} hora Argentina hoy).")
                else:
                    st.caption(f"El viernes se cierra todo a las 16:59 de Nueva York ({_fm(_cierre_art)} hora Argentina hoy).")
        _sep_filtro()
        with _sub():
            st.markdown("**Trading de noticias (opcional)**",
                        help="Protege la cuenta del slippage de las noticias de alto impacto de EEUU (empleo, IPC, FOMC...). Regla 1: no se abre "
                             "ninguna operación (tampoco reentradas ni órdenes límite) desde N minutos antes hasta N minutos después de la noticia; "
                             "las órdenes pendientes se cancelan al empezar esa ventana. Regla 2 (opcional): antes de la noticia, si la operación "
                             "abierta va en el R indicado o peor, se cierra a mercado; si va mejor o ya activó el breakeven, sigue. Solo actúa sobre "
                             "operaciones ABIERTAS cerca de la noticia: una operación abierta desde antes que sigue en ganancia atraviesa la noticia.")
            _acc_lista_nt, noti_activos = [], set()
            _acc_cab_opc("nt", _acc_lista_nt, "nt")
            noti_min, noti_cerrar_r, noti_csv = 6.0, -0.5, False
            noti_rango_atr, noti_rango_min, noti_eventos = 4.0, 6.0, ()
            with st.container(key="acc_nt"):
                noti_on = _W(st).checkbox("Activar el trading de noticias", key="noti_on")
                _acc_estado("nt", noti_on)
                if noti_on:
                    noti_min = float(_W(st).number_input("Minutos antes y después sin abrir", 1.0, 120.0, 6.0, 1.0, key="noti_min",
                                                         help="Ventana de la regla 1, y también cuánto antes de la noticia se evalúa el cierre de la regla 2 "
                                                              "(con velas de 5 min se cierra entre N y N+5 min antes). Para garantizar el cierre antes de la noticia "
                                                              "usá un valor mayor que la temporalidad."))
                    noti_cerrar_on = _W(st).checkbox("Cerrar antes de la noticia si va perdiendo", value=True, key="noti_cerrar_on")
                    if noti_cerrar_on:
                        noti_cerrar_r = float(_W(st).number_input("Antes de la noticia, cerrar si va en (R) o peor", -50.0, 50.0, -0.5, 0.1, key="noti_cerrar_r",
                                                                  help="−0,5 = cerrar si va perdiendo medio riesgo o más. 0 = cerrar si no está en ganancia. "
                                                                       "No se aplica si el breakeven ya se activó."))
                    else:
                        noti_cerrar_r = None
                    _NF = ["Detectar en las velas", "CSV de calendario"]
                    noti_csv = _W(st).radio("Cómo detectar las noticias", _NF, key="noti_fuente",
                                            help="Velas: una vela que empieza a las 8:30, 10:00, 14:00 o 14:30 de Nueva York (lunes a viernes) y es muy grande "
                                                 "respecto del ATR cuenta como noticia. Solo anda con velas de 30 minutos o menos y detecta a posteriori "
                                                 "(solo las noticias que movieron el precio): el backtest es algo optimista frente al calendario real. "
                                                 "CSV: un calendario con columnas fecha_hora_utc, moneda, impacto (se usan las de USD con impacto alto).") == _NF[1]
                    if noti_csv:
                        _up_n = st.file_uploader("Calendario de noticias (CSV)", type=["csv", "txt"], key="noti_csv_up")
                        if _up_n is not None:
                            try:
                                noti_eventos, _info_n = noticias_mod.leer_csv(_up_n.getvalue())
                                st.caption(f"{_info_n['usd_alto']} noticias de USD con impacto alto, del {_info_n['desde']:%d/%m/%Y} al {_info_n['hasta']:%d/%m/%Y}.")
                            except ValueError as e_:
                                st.error(str(e_))
                        else:
                            st.caption("Cargá el CSV del calendario.")
                    else:
                        noti_rango_atr = float(_W(st).number_input("Vela de noticia: rango mínimo (veces el ATR)", 1.0, 50.0, 4.0, 0.5, key="noti_rango_atr"))
                        noti_rango_min = float(_W(st).number_input("Vela de noticia: rango mínimo (en precio)", 0.0, 10000.0, 6.0, 0.5, key="noti_rango_min",
                                                                   help="Para el oro, en dólares por onza: filtra velas grandes que no son una noticia."))
                        st.caption("ATR de 14 velas anteriores. Al correr el backtest se informa cuántas noticias se detectaron por año.")
                    st.caption("Regla 1: ninguna entrada dentro de la ventana. Regla 2: cierre a mercado antes de la ventana (con el spread).")
                    _tf_n = globals().get("tf") or ""
                    if not noti_csv and _tf_n in ("H1", "H4", "D1"):
                        st.warning("Con velas de más de 30 minutos no se pueden detectar las noticias en las velas: usá M30 o menos, o el CSV.")
        _acc_css(_acc_lista_nt, noti_activos, "nt", ())
        with _sub():
            limite_pct = perd_tot

    with st.expander("9. Gestión de riesgo", expanded=False):
        _acc_lista, _acc_activos = [], set()
        with _sub():
            pausa_on = _W(st).checkbox("Pausa para volver a operar tras una pérdida", key=cio.slug("Tiempo mínimo tras una pérdida (minutos)"),
                                   help="Después de una operación que cierra en pérdida, las señales que caen dentro de este "
                                        "tiempo se descartan.")
            if pausa_on:
                _acc_activos.add("pp")
                _acc_cab("pp", _acc_lista, "rg")
            with st.container(key="acc_pp"):
                pausa_min = _W(st).number_input("Minutos sin operar tras una pérdida", 0.0, 100_000.0, 60.0, 5.0, disabled=not pausa_on)
                pausa_sent = _SENT[_W(st).selectbox("Sentido de la pausa tras una pérdida", list(_SENT), disabled=not pausa_on, help=_AYUDA_SENT)]
                be_pausa_perd = _W(st).checkbox("El breakeven también activa la pausa tras pérdida", disabled=not (pausa_on and be_on),
                                                help="Por defecto un cierre en breakeven no dispara ninguna pausa. Tildado, dispara la pausa tras "
                                                     "una pérdida (la de arriba), con su mismo tiempo y sentido. Sirve para comprobar si parte de la "
                                                     "mejora del breakeven viene de volver a operar antes. Necesita el breakeven y la pausa tras "
                                                     "pérdida encendidos.")
        _sep_filtro()
        with _sub():
            pausa_gan_on = _W(st).checkbox("Pausa para volver a operar tras una ganancia", key=cio.slug("Tiempo mínimo tras una ganancia (minutos)"),
                                       help="Después de una operación que cierra en ganancia, las señales que caen dentro de este "
                                            "tiempo se descartan, no se posponen. Podés sumar una condición de precio (abajo).")
            if pausa_gan_on:
                _acc_activos.add("pg")
                _acc_cab("pg", _acc_lista, "rg")
            with st.container(key="acc_pg"):
                pausa_gan_min = _W(st).number_input("Minutos sin operar tras una ganancia", 0.0, 100_000.0, 60.0, 5.0, disabled=not pausa_gan_on)
                pausa_gan_sent = _SENT[_W(st).selectbox("Sentido de la pausa tras una ganancia", list(_SENT), disabled=not pausa_gan_on, help=_AYUDA_SENT)]
        _sep_filtro()
        with _sub():
            retro_on = _W(st).checkbox("Retroceso de precio para volver a operar tras una ganancia",
                                       help="Independiente de la pausa por minutos: se pueden usar juntas (se exigen las dos) o cada una por separado.")
            if retro_on:
                _acc_activos.add("rt")
                _acc_cab("rt", _acc_lista, "rg")
            with st.container(key="acc_rt"):
                pausa_gan_retro = _W(st).number_input("Retroceso para volver a operar tras una ganancia (%)", 0.1, 1000.0, 50.0, 5.0, disabled=not retro_on,
                                                  help="En el MISMO sentido solo se vuelve a operar cuando el precio "
                                                       "retrocede este % del recorrido de la ganancia (de la entrada al cierre), medido desde el cierre. "
                                                       "Ej.: compra a 4000, TP 4050, 50% → la próxima compra solo con precio ≤ 4025. En una venta es al revés. "
                                                       "Si también está activa la pausa por minutos, se exigen las dos cosas.")
                _VENCE ={"Nunca": "nunca", "Al terminar el día": "dia", "Después de N horas": "horas"}
                pausa_gan_vence = _VENCE[_W(st).selectbox("Vencimiento del retroceso", list(_VENCE), disabled=not retro_on,
                                                          help="Hasta cuándo rige la condición de precio. Pasado ese momento se vuelve a operar sin exigir el retroceso.")]
                pausa_gan_vence_h = _W(st).number_input("Horas de vigencia del retroceso", 0.5, 10_000.0, 24.0, 1.0,
                                                        disabled=not (retro_on and pausa_gan_vence == "horas"))
        _acc_css(_acc_lista, _acc_activos, "rg", ("pp", "pg", "rt"))
        _ocultos_rg = [f".st-key-acc_{c_}" for c_ in ("pp", "pg", "rt") if c_ not in _acc_activos]      # apagadas: los campos siguen dibujados (valen lo mismo) pero no se ven
        if _ocultos_rg:
            st.markdown("<style>" + ",".join(_ocultos_rg) + "{display:none !important;}</style>", unsafe_allow_html=True)

    with (st.container() if ES_ESP else st.expander("10. Combinar con una estrategia de reversión", expanded=False)):   # la ruptura no combina con reversión: menú oculto
        rv_on = False if ES_ESP else _W(st).checkbox("Combinar con una estrategia de reversión a la media", key="rv_activo",
                                help="Suma una segunda estrategia que opera en contra de los extremos, pensada para los mercados laterales donde el "
                                     "cruce pierde. Usa los mismos datos, spread, reglas de la cuenta, noticias y fin de semana; tiene su propio "
                                     "horario, cierre por tiempo y breakeven. Apagada, todo el análisis queda igual que sin este menú.")
        _rv_lista, _rv_def = [], rev_mod.ConfigRev()
        _rv_offset_comun = bool(ses_on or reglas_on or vp_on or noti_on or (finde_vie_on and not finde_mant))
        rv_var, rv_bb_n, rv_bb_k, rv_b_velas = _rv_def.variante, _rv_def.bb_n, _rv_def.bb_k, _rv_def.b_velas
        rv_adx_per, rv_adx_max, rv_adx_b = _rv_def.adx_periodo, _rv_def.adx_max, False
        rv_sl_modo, rv_sl_atr_x, rv_sl_precio, rv_atr_per = _rv_def.sl_modo, _rv_def.sl_atr_x, _rv_def.sl_precio, _rv_def.atr_periodo
        rv_tp_modo, rv_rr, rv_riesgo = _rv_def.tp_modo, _rv_def.rr, _rv_def.riesgo_usd
        rv_ts_on, rv_ts_velas, rv_ts_r = False, _rv_def.tstop_velas, _rv_def.tstop_r
        rv_be_on, rv_be_act, rv_be_niv = False, _rv_def.be_act_valor, _rv_def.be_nivel_valor
        rv_ses_on, rv_sesiones, rv_horarios, rv_cortes, rv_sin_pausa, rv_offset = False, tuple(SESIONES), None, None, [], None
        rv_prior, rv_magic = _rv_def.prioridad, _rv_def.magic
        rv_val_on, rv_aj, rv_ve = False, (date(2020, 1, 1), date(2023, 12, 31)), (date(2024, 1, 1), date.today())
        if not rv_on:
            if not ES_ESP:
                st.caption("Sin marcar: el análisis es solo el de arriba, sin reversión.")
        else:
            _sep_filtro()
            with _sub():
                st.markdown("**Señal de entrada**", help="A: una vela cierra fuera de la banda de Bollinger y la siguiente cierra de vuelta adentro; se opera "
                            "hacia la media. B: el precio supera el máximo (o mínimo) de AYER y dentro de las próximas K velas vuelve a cerrar adentro; "
                            "se opera en contra de esa ruptura falsa. Se entra al cierre de la vela de confirmación.")
                _acc_cab_opc("rv_se", _rv_lista, "rv")
                with st.container(key="acc_rv_se"):
                    _RV_VAR = {"A · Extremos de un rango (Bollinger)": "A", "B · Ruptura falsa del máximo / mínimo de ayer": "B"}
                    rv_var = _RV_VAR[_W(st).radio("Variante", list(_RV_VAR), key="rv_variante")]
                    if rv_var == "A":
                        rv_bb_n = int(_W(st).number_input("Media de Bollinger (velas)", 2, 500, 20, 1, key="rv_bb_n"))
                        rv_bb_k = float(_W(st).number_input("Desvíos de la banda", 0.1, 10.0, 2.0, 0.1, key="rv_bb_k"))
                        st.caption("Venta: una vela cierra sobre la banda superior y la siguiente cierra de vuelta adentro. Compra: al revés.")
                    else:
                        rv_b_velas = int(_W(st).number_input("Velas para volver a cerrar adentro (K)", 0, 500, 6, 1, key="rv_b_velas",
                                                             help="Se cuentan desde la vela que rompe (incluida). El día se corta a la medianoche del servidor."))
                        st.caption("Una señal por lado por día. Si el día anterior es el último con datos (fin de semana), se usa ese.")
            _sep_filtro()
            with _sub():
                st.markdown("**ADX máximo**", help="Solo se opera cuando el mercado está lateral: ADX menor al máximo. Obligatorio en la variante A; opcional en la B.")
                _acc_cab_opc("rv_adx", _rv_lista, "rv")
                with st.container(key="acc_rv_adx"):
                    rv_adx_per = int(_W(st).number_input("Período del ADX", 2, 200, 14, 1, key="rv_adx_per"))
                    if rv_var == "B":
                        rv_adx_b = _W(st).checkbox("Usar el filtro de ADX máximo", key="rv_adx_b")
                    rv_adx_max = float(_W(st).number_input("ADX máximo", 1.0, 100.0, 20.0, 1.0, key="rv_adx_max", disabled=(rv_var == "B" and not rv_adx_b)))
            _sep_filtro()
            with _sub():
                st.markdown("**Stop Loss**", help="Más allá del extremo de la señal (las dos velas en A; el nuevo máximo/mínimo en B) más un múltiplo de ATR, o una distancia fija.")
                _acc_cab_opc("rv_sl", _rv_lista, "rv")
                with st.container(key="acc_rv_sl"):
                    _RV_SL = {"Extremo de la señal + ATR": "atr", "Distancia fija (unid. de precio)": "precio"}
                    rv_sl_modo = _RV_SL[_W(st).radio("SL de la reversión", list(_RV_SL), key="rv_sl_modo")]
                    if rv_sl_modo == "atr":
                        rv_sl_atr_x = float(_W(st).number_input("Múltiplo de ATR de margen", 0.0, 20.0, 0.5, 0.1, key="rv_sl_atr_x"))
                        rv_atr_per = int(_W(st).number_input("Período del ATR", 2, 200, 14, 1, key="rv_atr_per"))
                    else:
                        rv_sl_precio = float(_W(st).number_input("Distancia del SL", 0.01, 100000.0, 3.0, 0.1, key="rv_sl_precio"))
            _sep_filtro()
            with _sub():
                st.markdown("**Take Profit**", help="En la media de Bollinger (A) o en el punto medio del rango de ayer (B), o un R:R fijo. "
                            "Con el TP en la media, el R:R cambia en cada operación.")
                _acc_cab_opc("rv_tp", _rv_lista, "rv")
                with st.container(key="acc_rv_tp"):
                    _RV_TP = {"A: la media · B: punto medio de ayer": "media", "R:R fijo": "rr"}
                    rv_tp_modo = _RV_TP[_W(st).radio("TP de la reversión", list(_RV_TP), key="rv_tp_modo")]
                    if rv_tp_modo == "rr":
                        rv_rr = float(_W(st).number_input("R:R", 0.1, 50.0, 1.0, 0.1, key="rv_rr"))
                    else:
                        st.caption("Si el precio de entrada ya pasó el objetivo, la señal se descarta (se cuenta como «tp»).")
            _sep_filtro()
            with _sub():
                st.markdown("**Riesgo por operación (US$)**", help="Riesgo fijo: el lote se calcula con la distancia del SL y el tamaño del contrato, redondeado "
                            "hacia abajo al paso del símbolo. Si da menos que el lote mínimo, la señal se salta (se cuenta como «lote»).")
                _acc_cab_opc("rv_ri", _rv_lista, "rv")
                with st.container(key="acc_rv_ri"):
                    rv_riesgo = float(_W(st).number_input("Riesgo por operación (US$)", 1.0, 10_000_000.0, 50.0, 10.0, key="rv_riesgo"))
                    st.caption("Es independiente del lote de arriba (que es el de la EMA).")
            _sep_filtro()
            with _sub():
                st.markdown("**Cierre por tiempo (opcional)**", help="Igual que el de la EMA, pero propio de la reversión.")
                _acc_cab_opc("rv_ts", _rv_lista, "rv")
                with st.container(key="acc_rv_ts"):
                    rv_ts_on = _W(st).checkbox("Activar el cierre por tiempo", key="rv_ts_on")
                    _acc_estado("rv_ts", rv_ts_on)
                    if rv_ts_on:
                        rv_ts_velas = int(_W(st).number_input("Velas después de la entrada", 1, 5000, 12, 1, key="rv_ts_velas"))
                        rv_ts_r = float(_W(st).number_input("Cerrar si va en (R) o peor", -50.0, 50.0, -0.25, 0.05, key="rv_ts_r"))
            _sep_filtro()
            with _sub():
                st.markdown("**Breakeven (opcional)**", help="Igual que el de la EMA, pero propio de la reversión (en múltiplos de R).")
                _acc_cab_opc("rv_be", _rv_lista, "rv")
                with st.container(key="acc_rv_be"):
                    rv_be_on = _W(st).checkbox("Activar el breakeven", key="rv_be_on")
                    _acc_estado("rv_be", rv_be_on)
                    if rv_be_on:
                        rv_be_act = float(_W(st).number_input("Activación (múltiplos de R)", 0.1, 50.0, 0.8, 0.1, key="rv_be_act"))
                        rv_be_niv = float(_W(st).number_input("Nivel del SL (R sobre la entrada)", 0.0, 50.0, 0.0, 0.1, key="rv_be_niv"))
                        if rv_be_niv >= rv_be_act:
                            st.error("El nivel del SL tiene que ser menor que la activación.")
            _sep_filtro()
            with _sub():
                st.markdown("**Horario propio**", help="Igual que el filtro de sesión de la EMA, pero solo para la reversión.")
                _acc_cab_opc("rv_ho", _rv_lista, "rv")
                _rv_hoy = date.today()
                _rv_rangos, _rv_cortes_art, _rv_sp = {}, {}, []
                with st.container(key="acc_rv_ho"):
                    rv_ses_on = _W(st).checkbox("Filtro de sesión y horario de la reversión", key="rv_sesion_on")
                    _acc_estado("rv_ho", rv_ses_on)
                    if rv_ses_on:
                        rv_sesiones = []
                        for _nom in SESIONES:
                            _id = "rv_" + cio.slug(_nom)
                            if not _W(st).checkbox(_nom, value=True, key=f"{_id}_on"):
                                continue
                            rv_sesiones.append(_nom)
                            _ini_a, _fin_a = sesmod.ventana_art(_nom, _rv_hoy)
                            if _W(st).checkbox(f"Limitar horario de {_nom} (hora Argentina)", key=f"{_id}_lim"):
                                _c1, _c2 = st.columns(2)
                                _d = _W(_c1).time_input("Desde", _hora(int(_ini_a), int(round((_ini_a % 1) * 60))), step=900, key=f"{_id}_desde")
                                _h = _W(_c2).time_input("Hasta", _hora(int(_fin_a), int(round((_fin_a % 1) * 60))), step=900, key=f"{_id}_hasta")
                                _rv_rangos[_nom] = (_d.hour + _d.minute / 60.0, _h.hour + _h.minute / 60.0)
                            if _W(st).checkbox(f"Excluir pausa de mediodía de {_nom}", key=f"{_id}_pausa"):
                                rv_sin_pausa.append(_nom)
                            if _W(st).checkbox(f"Recortar un horario de {_nom} (hora Argentina)", key=f"{_id}_rec"):
                                _fx = lambda x: _hora(int(x % 24), int(round((x % 1) * 60)))
                                _k1, _k2 = st.columns(2)
                                _cd = _W(_k1).time_input("Desde", _fx(_fin_a - 1.0), step=900, key=f"{_id}_rec_desde")
                                _ch = _W(_k2).time_input("Hasta", _fx(_fin_a), step=900, key=f"{_id}_rec_hasta")
                                _rv_cortes_art[_nom] = (_cd.hour + _cd.minute / 60.0, _ch.hour + _ch.minute / 60.0)
                        rv_sesiones = tuple(rv_sesiones)
                        try:
                            rv_horarios = sesmod.horarios_con_rangos(_rv_rangos, _rv_hoy) if _rv_rangos else None
                            rv_cortes = sesmod.cortes_con_rangos(_rv_cortes_art, _rv_hoy) if _rv_cortes_art else None
                        except ValueError as e:
                            st.error(str(e))
                        if not _rv_offset_comun:
                            rv_offset = float(_W(st).number_input("Desfase del servidor en invierno (GMT+2 → 2)", -12.0, 14.0, 2.0, 1.0, key="rv_offset"))
                            st.caption("Confirmalo midiéndolo con el mercado abierto. El servidor cambia de hora con EE.UU.")
                        else:
                            st.caption("Usa el mismo desfase del servidor que el resto del análisis.")
            _sep_filtro()
            with _sub():
                st.markdown("**Prioridad y bots**", help="Qué pasa cuando las dos estrategias chocan. Se aplica en la simulación de cartera.")
                _acc_cab_opc("rv_pr", _rv_lista, "rv")
                with st.container(key="acc_rv_pr"):
                    _RV_PR = {"Gana el primero en abrir": "primero", "La EMA manda": "ema"}
                    rv_prior = _RV_PR[_W(st).radio("Prioridad", list(_RV_PR), key="rv_prioridad",
                                                   help="Gana el primero en abrir: si hay una posición abierta de la otra estrategia en sentido contrario, la señal "
                                                        "nueva se descarta. La EMA manda: si la EMA da señal y hay una reversión abierta en contra, la reversión se cierra a "
                                                        "mercado y entra la EMA; una señal de reversión en contra de una EMA abierta siempre se descarta.")]
                    rv_magic = int(_W(st).number_input("Magic number de la reversión", 1, 2_000_000_000, 2, 1, key="rv_magic"))
                    st.caption("La cartera se simula en la fase siguiente; por ahora esto solo se guarda.")
            _sep_filtro()
            with _sub():
                st.markdown("**Ajuste y verificación**", help="Se ajusta con un tramo y se verifica con otro que no se tocó. Los números de abajo son para "
                            "no olvidarse de cuántas combinaciones se probaron.")
                _acc_cab_opc("rv_aj", _rv_lista, "rv")
                with st.container(key="acc_rv_aj"):
                    rv_val_on = _W(st).checkbox("Dividir por fechas", key="rv_val_on")
                    _acc_estado("rv_aj", rv_val_on)
                    if rv_val_on:
                        _c1, _c2 = st.columns(2)
                        _a0 = _W(_c1).date_input("Ajuste desde", date(2020, 1, 1), key="rv_aj_desde")
                        _a1 = _W(_c2).date_input("Ajuste hasta", date(2023, 12, 31), key="rv_aj_hasta")
                        _c3, _c4 = st.columns(2)
                        _v0 = _W(_c3).date_input("Verificación desde", date(2024, 1, 1), key="rv_ve_desde")
                        _v1 = _W(_c4).date_input("Verificación hasta", date.today(), key="rv_ve_hasta")
                        rv_aj, rv_ve = (_a0, _a1), (_v0, _v1)
                    else:
                        st.caption("Sin fechas: Ajuste = primer 70 % de las velas, Verificación = último 30 % (el out-of-sample del menú 12).")
            _acc_css(_rv_lista, set(), "rv", ())

    with st.expander(f"{10 if ES_ESP else 11}. Costos", expanded=False):
        with _sub():
            spread = SPREADS[_W(st).selectbox("Spread", list(SPREADS))]
            spread_fijo = _W(st).number_input("Spread fijo (unid. de precio)", 0.0, value=0.3) if spread == "fijo" else 0.0
        _sep_filtro()
        with _sub():
            costo_extra = _W(st).number_input("Costo extra por operación (unid. de precio)", 0.0, value=0.0)

    with st.expander(f"{11 if ES_ESP else 12}. Control de sobreajuste", expanded=False):
        oos = _W(st).slider("Out-of-sample reservado (%)", 10, 50, 30)
        azar_n = _W(st).number_input("Repeticiones del azar", 20, 500, 100, 20)


    # ---- guardar y cargar la configuración
    st.markdown('<div class="fte">Configuración</div>', unsafe_allow_html=True)
    estado.cfg_wk = dict(_WK)
    _nombre_auto = ("ACPTester_config_RUPTURA" if ES_RUP else "ACPTester_config_LIQUIDEZ" if ES_LIQ else f"ACPTester_config_{MEDIA}_{int(ema_c)}-{int(ema_l)}" if modo_senal == "cruce"
                    else f"ACPTester_config_{MEDIA}_{int(media_unica)}") + ".json"
    _cfg_bytes = cio.a_bytes(TIPO, {**_REG, "_ref_fecha": date.today().isoformat()})
    # Guarda todos los campos de la barra lateral (fuente, símbolos, período, señal, SL, TP, dinero, costos, filtros y
    # sobreajuste). Los CSV no se guardan. Abre «Guardar como» del navegador para elegir carpeta y nombre.
    with st.container(key="cfg_guardar"):
        ug.render(vis.TEMAS[vis.TEMA], _nombre_auto, _cfg_bytes)
    _k_up = f"cfg_up_{_PFX}{estado.cfg_n}"
    with st.container(key="cfg_cargar"):        # el selector de archivo se dibuja como un botón (ver ui_estilo)
        st.file_uploader("Cargar configuración", type=["json"], key=_k_up, on_change=_cargar_cfg, args=(_k_up,),
                         label_visibility="collapsed")
    _m = estado.get("cfg_msg")
    if _m:
        (st.success if _m[0] == "ok" else st.error)(_m[1])
        estado.cfg_msg = None


def params_dinero(simbolo: str) -> dict:
    """tick_size, tick_value y límites de lote del símbolo (de MT5 si hay conexión; si no, los cargados a mano)."""
    sp = specs.get(simbolo)
    if sp:
        p_ = {"tick_size": float(sp["tick_size"]), "tick_value": float(sp["tick_value"]),
              "vol": (sp["vol_min"], sp["vol_max"], sp["vol_step"])}
    else:
        p_ = {"tick_size": float(tick_size_man), "tick_value": float(tick_value_man), "vol": (0.01, 1000.0, 0.01)}
    if vpu_forzar:                                   # valor por 1,00 de precio forzado a mano: manda sobre MT5 y lo cargado
        p_["tick_value"] = float(vpu_forzado) * p_["tick_size"]
    return p_


def construir_config(simbolo: str = None) -> eng.Config:
    simbolo = simbolo or activo
    p = params_dinero(simbolo)
    try:
        met.validar_lotaje(lotes, *p["vol"])
    except ValueError as e:
        raise ValueError(f"{simbolo}: {e}")
    if ES_ESP:
        modo, valor = "precio", 1.0              # el SL real de cada señal lo calcula ruptura.py (la distancia va por señal)
    elif sl_modo == SL_USD:
        # dólares -> distancia de precio: US$ / (US$ por cada 1,00 de precio con este lote)
        vpu = met.valor_por_unidad(p["tick_size"], p["tick_value"], lotes)
        modo, valor = "precio", float(sl_usd) / vpu
    elif sl_modo == SL_EMA:
        # pips -> distancia de precio: 1 pip = 10 x tick_size (se recalcula por símbolo)
        modo, valor = "ema", float(sl_valor) * (10.0 * p["tick_size"] if sl_ema_unidad == "pips" else 1.0)   # en % no se convierte
    else:
        modo, valor = ("pct" if sl_modo == SL_PCT else "atr"), float(sl_valor)
    return eng.Config(
        ema_corta=int(ema_c), ema_larga=int(ema_l), rr=float(rr), salida_modo=salida_modo,
        media_tipo=("ema" if ES_ESP else TIPO), modo_senal=modo_senal, media_unica=int(media_unica),
        sl_modo=modo, sl_valor=valor, sl_ema_ref=sl_ema_ref, sl_ema_pct=(sl_modo == SL_EMA and sl_ema_unidad == "pct"), atr_periodo=int(atr_per),
        pullback_activo=bool(pb_on), pullback_pct=float(pb_pct), pullback_ema=pb_ema, pullback_velas=int(pb_velas),
        direccion=direccion, spread=spread, spread_fijo=float(spread_fijo), costo_extra=float(costo_extra),
        vwap_activo=vwap_on, vwap_dist_min_atr=float(vwap_dist), vwap_min_minutos=float(vwap_min),
        vp_activo=vp_on, vp_modo=vp_regla, vp_dias=int(vp_dias), vp_escalon=float(vp_esc),
        tm1_activo=_tmv["tm1"][0], tm1_tf=_tmv["tm1"][1], tm1_periodo=_tmv["tm1"][2],
        tm2_activo=_tmv["tm2"][0], tm2_tf=_tmv["tm2"][1], tm2_periodo=_tmv["tm2"][2],
        sma_activo=sma_on, sma_periodo=int(sma_per), sma_dist_min_atr=float(sma_dist), sma_pendiente_n=int(sma_pend),
        adx_activo=adx_on, adx_periodo=int(adx_per), adx_min=float(adx_min),
        adx_max=float(adx_max) or None, adx_creciente_n=int(adx_cre),
        rango_activo=rango_on, rango_ventana=int(rango_vent), rango_min=float(rango_min),
        atr_activo=atr_on, atr_unidad="pct", atr_min=float(atr_min) or None, atr_max=float(atr_max) or None,
        atr_rel_n=int(rel_n), atr_rel_min=float(rel_min) or None, atr_rel_max=float(rel_max) or None,
        sesion_activo=ses_on, sesiones=tuple(sesiones), horarios=(horarios_ses if ses_on else None),
        sin_pausa=(tuple(_sin_pausa) if ses_on else ()), cortes=(cortes_ses if ses_on else None),
        servidor_offset_horas=(rup_offset if ES_ESP else offset if ses_on else (offset_dia if (reglas_on or vp_on or noti_on or (finde_vie_on and not finde_mant)) else None)),
        servidor_dst_eeuu=(rup_dst if ES_ESP else dst),
        finde_mantener=bool(finde_mant), finde_no_abrir_desde=(finde_vie_ny if (not finde_mant and finde_vie_on) else None),
        reglas_activas=bool(reglas_on), capital=float(capital),
        usd_por_unidad=float(met.valor_por_unidad(p["tick_size"], p["tick_value"], lotes)),
        comision_op_usd=float(comision) * float(lotes),
        perd_dia_pct=float(perd_dia), perd_dia_modo=modo_dia, perd_tot_pct=float(perd_tot), perd_tot_modo=modo_tot,
        colchon_pct=float(colchon), proteger_sl=bool(proteger),
        riesgo_op_activo=bool(riesgo_on), riesgo_op_pct=float(riesgo_pct),
        pausa_activa=bool(pausa_on), pausa_min=float(pausa_min), pausa_sentido=pausa_sent,
        pausa_gan_activa=bool(pausa_gan_on), pausa_gan_min=float(pausa_gan_min), pausa_gan_sentido=pausa_gan_sent,
        pausa_gan_retroceso_activo=bool(retro_on), pausa_gan_retroceso_pct=float(pausa_gan_retro), pausa_gan_vence=pausa_gan_vence, pausa_gan_vence_h=float(pausa_gan_vence_h),
        retiro_activo=bool(retiro_on), retiro_pct=float(retiro_pct), consistencia_pct=float(consistencia) if retiro_on else 0.0,
        be_activo=bool(be_on), be_act_modo=be_act_modo, be_act_valor=float(be_act_valor),
        be_nivel_modo=be_niv_modo, be_nivel_valor=float(be_niv_valor), be_pausa_perdida=bool(be_pausa_perd and pausa_on),
        parcial_activo=bool(parcial_on), parcial_nivel_modo=parcial_modo, parcial_nivel_valor=float(parcial_valor),
        parcial_pct=float(parcial_pct), parcial_mover_sl=bool(parcial_mover), parcial_sl_nivel=float(parcial_sl),
        lotes=float(lotes), lote_paso=float(p["vol"][2]), lote_min=float(p["vol"][0]), corte_dia=corte_dia,
        tstop_activo=bool(tstop_on), tstop_velas=int(tstop_velas), tstop_r=float(tstop_r),
        noticias_activo=bool(noti_on), noticias_min=float(noti_min), noticias_cerrar_r=noti_cerrar_r,
        noticias_fuente="csv" if noti_csv else "velas", noticias_rango_atr=float(noti_rango_atr), noticias_rango_min=float(noti_rango_min),
        noticias_eventos=tuple(noti_eventos),
        reentrada_activa=bool(reent_on), reentrada_nivel=re_nivel, reentrada_modo=re_modo, reentrada_max=int(re_max),
        reentrada_velas=int(re_velas), re_adx_min=float(re_adx_min) if re_adx_on else None, re_di_favor=bool(re_di),
        re_adx_creciente_n=int(re_cre_n) if re_cre_on else 0,
        re_sl_modo=("precio" if re_sl_ui == "usd" else re_sl_ui) if reent_on else "igual",
        re_sl_valor=(float(re_sl_val) / met.valor_por_unidad(p["tick_size"], p["tick_value"], lotes) if re_sl_ui == "usd"
                     else float(re_sl_val)) if reent_on else 0.0,
        re_rr=float(re_rr_val) if (reent_on and re_rr_on) else None,
        re_lote_max=float(re_lote_val) if (reent_on and re_sl_ui != "igual" and re_lote_on) else None,
        ruptura=(rup_mod.ConfigRup(
            bolsa=rup_bolsa, apertura_min=int(rup_ap), rango_min=int(rup_dur), sl_modo=rup_sl, sl_atr_x=float(rup_sl_atr), entradas_dia=int(rup_ent),
            ultima_min=int(rup_ult), cierre_min=int(rup_cie), tam_activo=bool(rup_tam_on), tam_min=float(rup_tam_min),
            tam_max=float(rup_tam_max), tam_n=int(rup_tam_n)) if ES_RUP else None),
        liquidez=(liq_mod.ConfigLiq(
            liq_tz=liq_tz, liq_apertura=int(liq_ap), liq_rango_desde=int(liq_desde), liq_cierre_contado=int(liq_cc), liq_niveles=liq_niv,
            liq_rango_min_atr=float(liq_rmin), liq_rango_max_atr=float(liq_rmax), liq_ventana_min=int(liq_vent), liq_barrida_min_atr=float(liq_bmin),
            liq_barrida_max_atr=float(liq_bmax), liq_velas_retorno=int(liq_vret), liq_sl_margen_atr=float(liq_slm), liq_objetivo=liq_obj, liq_rr=float(liq_rrv),
            liq_rr_min=float(liq_rrmin), liq_rr_max=float(liq_rrmax), liq_cierre_forzado=int(liq_cf), liq_max_ops_dia=int(liq_ops),
            liq_atr_periodo=int(liq_atrp)) if ES_LIQ else None))


def construir_rev(cfg: eng.Config):
    """(ConfigRev, Config para la reversión). Si la reversión tiene horario propio y el resto del análisis no necesita el desfase del
    servidor, se lo agrega a la copia de la Config (la de la EMA no se toca)."""
    cfg_rv = cfg
    if rv_on and rv_ses_on and cfg.servidor_offset_horas is None:
        cfg_rv = replace_cfg(cfg, servidor_offset_horas=float(rv_offset), servidor_dst_eeuu=True)
    rv = rev_mod.ConfigRev(
        activo=bool(rv_on), variante=rv_var, bb_n=int(rv_bb_n), bb_k=float(rv_bb_k), adx_periodo=int(rv_adx_per), adx_max=float(rv_adx_max),
        adx_activo_b=bool(rv_adx_b), b_velas=int(rv_b_velas), sl_modo=rv_sl_modo, sl_atr_x=float(rv_sl_atr_x), sl_precio=float(rv_sl_precio),
        atr_periodo=int(rv_atr_per), tp_modo=rv_tp_modo, rr=float(rv_rr), riesgo_usd=float(rv_riesgo),
        sesion_activo=bool(rv_ses_on), sesiones=tuple(rv_sesiones), horarios=rv_horarios, cortes=rv_cortes, sin_pausa=tuple(rv_sin_pausa),
        tstop_activo=bool(rv_ts_on), tstop_velas=int(rv_ts_velas), tstop_r=float(rv_ts_r),
        be_activo=bool(rv_be_on), be_act_modo="r", be_act_valor=float(rv_be_act), be_nivel_modo="r", be_nivel_valor=float(rv_be_niv),
        val_activa=bool(rv_val_on), ajuste_desde=rv_aj[0].isoformat() if rv_val_on else None, ajuste_hasta=rv_aj[1].isoformat() if rv_val_on else None,
        verif_desde=rv_ve[0].isoformat() if rv_val_on else None, verif_hasta=rv_ve[1].isoformat() if rv_val_on else None,
        prioridad=rv_prior, magic=int(rv_magic))
    return rv, cfg_rv


# ------------------------------------------------------------------ cuerpo
def html(x: str) -> None:
    st.html(x)


def tarjeta_html(titulo: str, cuerpo: str, nota: str = "", derecha: str = "", min_alto: int = 0) -> None:
    html(vis.tarjeta(titulo, cuerpo, nota, derecha, min_alto))


if not datos:
    html(vis.banda_titulo(TITULO_PAGINA,
                          "Medí si una idea tiene ventaja demostrable, no cuál combinación gana.", []))
    html(vis.tarjeta("Para empezar", "<div class='note' style='font-size:.9rem'>Cargá datos en la barra lateral. "
                     "Para probar la interfaz sin datos reales, elegí <b>Datos sintéticos (demo)</b>.</div>"))
    st.stop()

for av in avisos_datos:
    st.warning(av)

if len(datos) > 1:
    activo = st.selectbox("Símbolo para el análisis detallado", list(datos))
    recortar = st.checkbox("Al comparar, recortar al período común", True)
else:
    activo, recortar = next(iter(datos)), True
df, spec = datos[activo], specs.get(activo)

cal = data.calidad(df)
html(vis.banda_titulo(
    TITULO_PAGINA,
    "Medí si una idea tiene ventaja demostrable, no cuál combinación gana: con muchas pruebas, "
    "un buen resultado puede ser azar.",
    [("Símbolo", activo), ("Pruebas en la sesión", estado.contador.n)]))
k1, k2, k3, k4 = st.columns(4)
with k1:
    html(vis.kpi("Velas analizadas", vis.n(cal["velas"], 0), "después de recortar y remuestrear", vis.VIOLETA))
with k2:
    html(vis.kpi("Rango real", cal["primera"][:10], "hasta " + cal["ultima"][:10], vis.INDIGO))
with k3:
    html(vis.kpi("Spread en 0", f"{vis.n(cal['spread_cero_pct'], 1)}%", "de las velas (spread no registrado)",
                 vis.ROSA if cal["spread_cero_pct"] > 20 else vis.INDIGO))
with k4:
    html(vis.kpi("Mayor hueco", f"{vis.n(cal['mayor_hueco_dias'], 1)} d", f"{cal['huecos_mas_de_4d']} huecos de más de 4 días",
                 vis.ROSA if cal["huecos_mas_de_4d"] else vis.INDIGO))
if cal["duplicadas"] or cal["con_nan"]:
    st.warning(f"Calidad de datos: {cal['duplicadas']} velas duplicadas y {cal['con_nan']} con NaN.")

if sl_modo == SL_USD:
    try:
        conv = []
        for s_ in list(datos)[:8]:
            c_ = construir_config(s_)
            _dec = 5 if c_.sl_valor < 1 else 2
            conv.append((s_, vis.n(c_.sl_valor, _dec), None if salida_modo == "senal" else vis.n(c_.sl_valor * c_.rr, _dec)))
        st.write("")
        html(vis.equivalencia_precio("Equivalencia en precio", f"US${vis.n(sl_usd)}", f"US${vis.n(sl_usd * rr)}",
                                     f"{vis.n(lotes)} lotes", conv,
                                     "Se recalcula por símbolo con su tick_size y tick_value. Con otro lote cambia la distancia, "
                                     "y por lo tanto las operaciones."))
    except ValueError as e:
        st.error(str(e))

if sl_modo == SL_EMA:
    try:
        conv = [(s_, f"{vis.n(construir_config(s_).sl_valor, 3)} % del nivel" if sl_ema_unidad == "pct" else
                 f"{vis.n(construir_config(s_).sl_valor, 5 if construir_config(s_).sl_valor < 1 else 2)} de precio")
                for s_ in list(datos)[:8]]
        st.write("")
        html(vis.tarjeta(f"SL a {vis.n(sl_valor)} {'pips' if sl_ema_unidad == 'pips' else ('% del precio' if sl_ema_unidad == 'pct' else 'dólares de precio')} "
                         + ("del cruce" if sl_ema_ref == "cruce" else "de la media") + (": distancia en % del nivel" if sl_ema_unidad == "pct" else ": distancia en precio"), vis.chips(conv),
                         "El SL real de cada operación es la media (al entrar) menos o más esa distancia, así que el riesgo en dólares "
                         "cambia de una operación a otra con el lote fijo. Para limitarlo, usá «Riesgo máximo por operación» en "
                         "«7. Lotaje y dinero»."))
    except ValueError as e:
        st.error(str(e))

st.write("")
with st.container(key="fila_bt"):
    b1, b2, b3, b4 = st.columns(4)
slot_descarga = b4.empty()          # el botón de descarga se llena al final, cuando ya están los resultados
correr = b1.button("Correr backtest", type="primary")
if correr:
    estado.vista = "bt"
abl = b2.button("Modo ablación", help="El cruce solo y el efecto de cada filtro, uno por uno.")
comp = b3.button("Comparar símbolos", disabled=len(datos) < 2)


def _boton_descarga():
    """Descarga ZIP (informe.md + operaciones.csv + resultados) para analizar con una IA. Usa el último backtest corrido."""
    paq = estado.get("paquete_ia")
    if paq is None:
        slot_descarga.button("Descargar análisis (IA)", disabled=True, use_container_width=True,
                             help="Corré el backtest para poder descargar el análisis.", key="dl_ia_off")
        return
    r_, cfg_, act_, pdin_, vered_, relato_, meta_, obj_ = paq
    try:
        md, ops, res_csv = xia.informe(r_, cfg_, act_, pdin_, meta_, vered_, relato_, obj_,
                                       estado.get("abl"), estado.get("comp"), nombre_app="ACPTester", rev=estado.get("rev"))
        zbytes = xia.zip_informe(md, ops, res_csv)
    except Exception as e:      # el informe nunca debe tirar la página
        slot_descarga.button("Descargar análisis (IA)", disabled=True, use_container_width=True,
                             help=f"No se pudo armar el informe: {e}", key="dl_ia_err")
        return
    slot_descarga.download_button("Descargar análisis (IA)", zbytes,
                                  file_name=f"ACPTester_{MEDIA}_{act_}_{date.today():%Y%m%d}.zip",
                                  mime="application/zip", use_container_width=True, key="dl_ia",
                                  help="ZIP con la estrategia, los parámetros y todos los resultados de la página, "
                                       "más las operaciones una por una, listo para pasárselo a una IA.")

if correr:
    try:
        cfg = construir_config()
        with ui.cargando("Calculando..."):
            estado.res = (met.evaluar(df, cfg, oos / 100, int(azar_n), 42,
                                                estado.contador), cfg, activo,
                                    {"lotes": float(lotes), "comision": float(comision), "capital": float(capital),
                                     "limite_pct": float(limite_pct), **params_dinero(activo)})
        estado.rev = None                                   # la reversión se calcula aparte: sin tildar el menú 10 no se toca nada
        _rv, _cfg_rv = construir_rev(cfg)
        if _rv.activo:
            with ui.cargando("Calculando la reversión..."):
                _ev = rev_mod.evaluar_rev(df, _cfg_rv, _rv, oos / 100, estado.contador)
                _ab = rev_mod.ablacion_rev(df, _cfg_rv, _rv)
            estado.rev = (_ev, _cfg_rv, _rv, _ab, activo)
    except (ValueError, data.ErrorDatos) as e:
        st.error(str(e))

# ------------------------------------------------------------- generar bot (barra lateral, fuera de los menús)
_REGLA_TF = {"15min": "M15", "30min": "M30", "1h": "H1", "4h": "H4", "1D": "D1"}
with st.sidebar:
    with _sub():
        st.markdown('<div class="fte">Bot para MT5</div>', unsafe_allow_html=True)
        try:
            _cfg_bot = construir_config()
            _tf_bot = _REGLA_TF.get(regla, "") if regla != "No" else (globals().get("tf") or "")
            _nom_bot = _W(st).text_input("Nombre del bot", "", key="nombre_del_bot", max_chars=40,
                                         placeholder=gb.nombre_archivo(activo, _tf_bot)[:-4],
                                         help="Es el nombre del archivo .mq5 y el comentario de las órdenes en MT5 (hasta 18 caracteres). "
                                              "Letras, números, guion y guion bajo. Vacío: se usa el nombre automático. No cambia cómo opera.")
            _vd_bot = None
            _g = estado.get("veredicto_bot")      # (config, veredicto, símbolo, lotes, temporalidad)
            if _g and _g[0] == _cfg_bot and _g[2] == activo and _g[3] == float(lotes) and _g[4] == _tf_bot:
                _vd_bot = _g[1]
            _motivo = ("Con datos sintéticos no se genera bot." if fuente == ETQ_SINT
                       else gb.motivo_rechazo(_vd_bot, _tf_bot))
            if _motivo:
                with st.container(key="bot_gen"):
                    st.button("⚙️ Generar bot (.mq5)", disabled=True, use_container_width=True)
                st.caption(_motivo)
            else:
                if ES_LIQ:                              # la toma de liquidez tiene su propio generador (parte del mismo bot, con su lógica de niveles y barrida)
                    _mq5 = gbl.generar_mq5_liquidez(_cfg_bot, activo, _tf_bot, float(lotes), _vd_bot,
                                                    capital=float(capital), limite_pct=float(limite_pct), nombre=_nom_bot,
                                                    usd_por_unidad_forzado=float(vpu_forzado) if vpu_forzar else 0.0)
                elif ES_RUP:                            # la ruptura tiene su propio generador (parte del mismo bot, con su lógica de rango y horario)
                    _mq5 = gbr.generar_mq5_ruptura(_cfg_bot, activo, _tf_bot, float(lotes), _vd_bot,
                                                   capital=float(capital), limite_pct=float(limite_pct), nombre=_nom_bot,
                                                   usd_por_unidad_forzado=float(vpu_forzado) if vpu_forzar else 0.0)
                else:
                    _mq5 = gb.generar_mq5(_cfg_bot, activo, _tf_bot, float(lotes),
                                          float(sl_usd) if sl_modo == SL_USD else None, _vd_bot,
                                          capital=float(capital), limite_pct=float(limite_pct), nombre=_nom_bot,
                                          usd_por_unidad_forzado=float(vpu_forzado) if vpu_forzar else 0.0)
                with st.container(key="bot_gen"):
                    st.download_button("⚙️ Generar bot (.mq5)", _mq5.encode("utf-8"),
                                       file_name=gb.nombre_archivo(activo, _tf_bot, _nom_bot), mime="text/plain",
                                       use_container_width=True)
                st.caption("Veredicto del backtest: " + _vd_bot["titulo"] + ". El bot opera solo y con parámetros fijos: "
                           "se niega a arrancar si el símbolo, la temporalidad, el lote o el horario del servidor no coinciden. "
                           "Compilalo en MetaEditor (F7) y probalo en demo."
                           + (" Todos los mensajes del registro de MT5 (rango del día, señales, descartes, entradas, cierre por hora) llegan también al celular: "
                              "activá las notificaciones push en MT5 (Herramientas > Opciones > Notificaciones)." if ES_ESP else ""))
        except (ValueError, RuntimeError, OSError) as e:
            st.caption("No se puede generar el bot: " + str(e))
    _sep_filtro()
    with _sub():
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "guia_campos.md"), encoding="utf-8") as f_:
                _guia = guia_html.convertir(f_.read(), "Guía de cada campo", TITULO_PAGINA)
            with st.container(key="guia_dl"):
                st.download_button("📖 Guía de cada campo", _guia.encode("utf-8"), file_name="Guia_de_cada_campo.html",
                                   mime="text/html", use_container_width=True, key="dl_guia",
                                   help="Descarga la guía como una página aparte: abrila con el navegador, con un índice de secciones.")
        except OSError:
            st.caption("No se encontró guia_campos.md junto a la app.")

if comp:
    try:
        cfgs = {s: construir_config(s) for s in datos}
        with ui.cargando("Comparando símbolos..."):
            _tabla, _notas = met.comparar_simbolos(
                datos, cfgs, oos / 100, int(azar_n), 42, estado.contador, recortar)
            _gest = (f"SL US${vis.n(sl_usd, 0)}" if sl_modo == SL_USD
                     else (f"SL a {vis.n(sl_valor, 1)} {'pips' if sl_ema_unidad == 'pips' else ('%' if sl_ema_unidad == 'pct' else 'de precio')} {'del cruce' if sl_ema_ref == 'cruce' else 'de la ' + sl_ema_ref}"
                           if sl_modo == SL_EMA else f"SL {vis.n(sl_valor, 1)}{'×ATR' if sl_modo == SL_ATR else '%'}"))
            _gest += (" · salida por cruce contrario" if modo_senal == "cruce" else " · salida por cambio de lado") if salida_modo == "senal" else (
                f" · TP US${vis.n(sl_usd * rr, 0)}" if sl_modo == SL_USD else f" · TP 1:{vis.n(rr, 1)}")
            _sen = (f"Precio vs SMA {int(media_unica)}" if modo_senal == "precio" else f"{MEDIA} {int(ema_c)}/{int(ema_l)}")
            estado.comp = (_tabla, _notas, f"{_sen} · {_gest}")
            estado.vista = "comp"
    except (ValueError, data.ErrorDatos) as e:
        st.error(str(e))

if abl:
    try:
        cfg = construir_config()
        with ui.cargando("Corriendo la ablación..."):
            tabla_abl, omitidos = met.ablacion(df, cfg, oos_pct=oos / 100,
                                               azar_veces=min(int(azar_n), 100),
                                               contador=estado.contador)
        estado.abl = (tabla_abl, omitidos, activo)
        estado.vista = "abl"
    except (ValueError, data.ErrorDatos) as e:
        st.error(str(e))

if estado.vista == "abl" and estado.abl is not None:
    tabla_abl, omitidos, act_abl = estado.abl
    st.write("")
    if st.button("← Volver al backtest", key="volver_abl"):
        estado.vista = "bt"
        st.rerun()
    html(vis.titulo_seccion("Modo ablación", "El cruce solo y el efecto de cada filtro, uno por uno"))
    filas = []
    for nombre, fila in tabla_abl.iterrows():
        filas += [(f"{nombre} · todo", fila["exp_R"]), (f"{nombre} · OOS", fila["exp_R_OOS"], vis.VIOLETA)]
    tarjeta_html(f"Ablación de {act_abl}: expectativa en R", vis.barras_divergentes(filas),
                 "Los filtros se miden con parámetros fijos (SMA 200, VWAP diario sin distancia, ADX mínimo 20, rango con ventana 20 y mínimo 0,30, ATR relativo de 100 "
                 "velas entre 0,8 y 2,0). El aporte es el de esos valores, no el del filtro en general.")
    with st.expander("Ver tabla de la ablación"):
        html(vis.tabla_df(tabla_abl, dec=3, nombre_indice="Configuración"))
    if omitidos:
        st.warning(f"Omitidos: {', '.join(omitidos)}. (Sesión necesita el desfase del servidor; VWAP necesita velas menores a D1.)")
    _boton_descarga()
    st.stop()

if estado.comp is not None and len(estado.comp) != 3:      # versión anterior: se descarta
    estado.comp = None
if estado.comp is not None and estado.vista == "comp":
    tabla_c, notas_c, estrategia_c = estado.comp
    if st.button("← Volver al backtest", key="volver_comp"):
        estado.vista = "bt"
        st.rerun()
    vc = vd.evaluar_comparabilidad(tabla_c)
    rb = vc["robustez"]
    N_c = len(tabla_c)
    ini_c, fin_c = tabla_c["desde"].max(), tabla_c["hasta"].min()
    st.write("")
    html(vis.titulo_seccion("Comparación de símbolos", "Mismos parámetros en todos, sin optimizar por activo"))
    html(vis.chips([("Símbolos", ", ".join(tabla_c.index)), ("Período común", f"{ini_c} → {fin_c}"), ("Estrategia", estrategia_c)]))
    st.write("")
    k1, k2, k3, k4 = st.columns(4)
    lo_, hi_ = vc["rango_exp"]
    with k1:
        html(vis.kpi("Símbolos comparados", str(N_c), "mismos parámetros en todos", vis.INDIGO))
    with k2:
        html(vis.kpi("Positivos en todo el período", f"{rb['pos_total']} de {N_c}", "expectativa mayor que 0", vis.VIOLETA))
    with k3:
        html(vis.kpi("Positivos en out-of-sample", f"{rb['pos_oos']} de {N_c}", "datos que el modelo no vio", vis.ROSA))
    with k4:
        html(vis.kpi("Rango de expectativa", vis.n(hi_ - lo_, 2) + " R",
                     f"de {vis.n(lo_, 2, True)} a {vis.n(hi_, 2, True)} (todo el período)", vis.AZUL))
    st.write("")
    filas = []
    for simbolo, fila in tabla_c.iterrows():
        filas += [(f"{simbolo} · todo", fila["exp_R"]), (f"{simbolo} · OOS", fila["exp_R_OOS"], vis.VIOLETA)]
    cc1, cc2 = st.columns([3, 2])
    with cc1:
        tarjeta_html("Expectativa por símbolo (R por operación)", vis.barras_divergentes(filas),
                     "Se compara en R, no en dinero: el valor por tick difiere entre activos.", min_alto=340)
    with cc2:
        html(vis.veredicto_caja(
            "Veredicto de comparabilidad", vc["titulo"],
            f"<div>{vc['texto']}</div><div style='margin-top:8px;opacity:.85;font-size:.8rem'>Criterios: "
            f"{vc['n_ok']} cumplen · {vc['n_warn']} con reservas · {vc['n_bad']} no cumplen</div>",
            {"ok": "ok", "reservas": "dudosa", "no": "pierde"}[vc["nivel"]]))
        st.write("")
        html(vis.veredicto_caja("Robustez de la estrategia", rb["titulo"], f"<div>{rb['texto']}</div>",
                                {"ok": "ok", "dudosa": "dudosa", "sin": "sin"}[rb["nivel"]]))
    st.write("")
    simbolos_c = list(tabla_c.index)
    for k0 in range(0, N_c, 4):
        cols_r = st.columns(min(4, N_c - k0))
        for col_, simbolo in zip(cols_r, simbolos_c[k0:k0 + 4]):
            f_ = tabla_c.loc[simbolo]
            with col_:
                html(vis.tarjeta("", vis.anillo(
                    f_["%TP"], simbolo, f"{int(f_['resueltas'])} operaciones · exp. {vis.n(f_['exp_R'], 2, True)} R · "
                    f"equilibrio {vis.n(f_['%equilibrio'], 1)}%", f_["%equilibrio"],
                    vis.INDIGO if f_["exp_R"] > 0 else vis.ROSA, uid=f"c{k0}{simbolo}"[:12])))
    st.write("")
    cols_f = ["Símbolo", "Tipo", "Operaciones", "en OOS", "% TP", "Exp. todo", "Exp. OOS", "Mejor que azar OOS",
              "Spread % SL", "SL en ATR", "Ops/mes", "Máx. DD (R)"]
    filas_f = [[s_, f_["tipo"], str(int(f_["resueltas"])), str(int(f_["resueltas_OOS"])), vis.n(f_["%TP"], 1) + "%",
                vis.n(f_["exp_R"], 2, True), vis.n(f_["exp_R_OOS"], 2, True),
                "–" if f_["mejor_que_%azar_OOS"] != f_["mejor_que_%azar_OOS"] else vis.n(f_["mejor_que_%azar_OOS"], 0) + "%",
                vis.n(f_["spread_%SL"], 0) + "%", vis.n(f_["sl_atr"], 1) + "×", vis.n(f_["ops_mes"], 1), vis.n(f_["maxDD_R"], 1)]
               for s_, f_ in tabla_c.iterrows()]
    est_c = {n_: e_ for e_, n_, _ in vc["checks"]}
    resalta = {9: est_c["Riesgo equivalente (SL en ATR)"] != vd.OK, 8: est_c["Costos comparables (spread / SL)"] != vd.OK,
               10: est_c["Frecuencia parecida"] != vd.OK, 3: est_c["Muestra suficiente en cada uno"] != vd.OK,
               1: est_c["Mismo tipo de activo"] != vd.OK}
    tarjeta_html("Ficha por símbolo", vis.tabla_html(cols_f, filas_f, resaltar=lambda i, j: resalta.get(j, False), izq=(1,)),
                 "Las columnas resaltadas son las que no cumplen su criterio de comparabilidad.")
    st.write("")
    filas_k = [[vd.SIMBOLO[e_], n_, d_] for e_, n_, d_ in vc["checks"]]
    tarjeta_html("Criterios de comparabilidad", vis.tabla_html(
        ["", "Criterio", "Resultado"], filas_k, izq=(1, 2),
        clase=lambda i, j: ("pos" if filas_k[i][0] == "✓" else "neg" if filas_k[i][0] == "✕" else None) if j == 0 else None),
        "Si todos se cumplen: «Comparables». Con alguno en «!»: «Comparables con reservas». Con alguno en «✕»: «No comparables».")
    if notas_c:
        html("<ul style='margin:4px 0 0 18px;padding:0;font-size:.82rem;line-height:1.5;color:" + vis.TEXTO + ";opacity:.8'>"
             + "".join(f"<li>{n_}</li>" for n_ in dict.fromkeys(notas_c)) + "</ul>")
    with st.expander("Ver tabla de la comparación"):
        html(vis.tabla_df(tabla_c, dec=3, nombre_indice="Símbolo"))
    _boton_descarga()
    st.stop()

if estado.res is None:
    _boton_descarga()
    st.stop()

# ------------------------------------------------------------------ resultado
if len(estado.res) != 4:      # resultado de una versión anterior: se descarta
    estado.res = None
    st.stop()
r, cfg_usada, act_res, pdin = estado.res
t = r["tabla"]
tt, ti, to = t.loc["Todo"], t.loc["In-sample"], t.loc["Out-of-sample"]
tr = r["trades"]
if cfg_usada.salida_modo == "senal":
    st.caption("Salida por " + ("cruce contrario" if cfg_usada.modo_senal == "cruce" else "cambio de lado") + ": aquí «TP» son las operaciones que cerraron con ganancia y «SL» las que cerraron con "
               "pérdida (ya sea por el SL o por la señal de salida). La columna «motivo» de la tabla dice cómo cerró cada una; "
               "el R de cada operación es el real, no uno fijo.")
res = tr[tr["res"].isin(["TP", "SL", "BE", "PARC_SL"])] if len(tr) else tr      # el breakeven no cuenta como ganada ni perdida, pero su dinero sí
dinero = None

st.write("")
st.markdown(pdf_pantalla.marca_html(), unsafe_allow_html=True)       # lo que está arriba de esta marca no sale en el PDF
def _pedir_pdf():
    estado.imprimir_pdf = True


_c_tit, _c_pdf = st.columns([0.7, 0.3], vertical_alignment="center")
with _c_tit:
    html(vis.barra_superior(f"Resultado de {act_res}", f"Prueba n.º {r['prueba']} de esta sesión",
                            [("In-sample", f"{int(ti['resueltas'])} op."), ("Out-of-sample", f"{int(to['resueltas'])} op.")]))
with _c_pdf:
    with st.container(key="fila_bt_pdf"):
        st.button("Descargar resultados (PDF)", key="btn_pdf", use_container_width=True,
                  on_click=_pedir_pdf,
                  help="Abre el cuadro de impresión con los resultados listos: elegí «Guardar como PDF». Se imprime lo que está desplegado.")
if estado.get("imprimir_pdf"):
    estado.imprimir_pdf = False
    components.html(pdf_pantalla.lanzar_html(f"Resultados {act_res} - prueba {r['prueba']}", vis.TEMAS[vis.TEMA]["BG"]), height=0)
if act_res != activo:
    st.warning(f"Este resultado es de {act_res}; el símbolo seleccionado ahora es {activo}. "
               "Volvé a correr el backtest para actualizarlo.")
for av in r["avisos"]:
    st.warning(av)
_dist_med = float(r["P"].dist.mean())
if _dist_med > 0 and float(r["P"].sp.mean()) / _dist_med > 0.2:
    st.warning(f"El spread promedio equivale al {vis.n(100 * float(r['P'].sp.mean()) / _dist_med, 0)}% del SL: "
               "con un stop tan corto el costo pesa mucho en el resultado.")

c1, c2, c3, c4 = st.columns(4)
with c1:
    html(vis.kpi("Expectativa", vis.n(tt["exp_R"], 2, True) + " R", "por operación resuelta", vis.tono(tt["exp_R"])))
with c2:
    html(vis.kpi("Operaciones resueltas", vis.n(tt["resueltas"], 0),
                 f"{int(tt['TP'])} TP · {int(tt['SL'])} SL · {int(tt['abiertas'])} abiertas", vis.VIOLETA))
with c3:
    html(vis.kpi("R total", vis.n(tt["R_total"], 1, True), "suma de resultados", vis.tono(tt["R_total"])))
_dd_usd = _dd_pct = None
try:
    _cap_dd = float(pdin.get("capital", 0.0)) or float(cfg_usada.capital)
    _dd_usd = met.resumen_dinero(tr, pdin["tick_size"], pdin["tick_value"], pdin["lotes"], pdin["comision"]).get("max_drawdown")
    if _dd_usd is not None and _cap_dd > 0:
        _dd_pct = 100.0 * _dd_usd / _cap_dd
except Exception:
    _dd_usd = _dd_pct = None
with c4:
    _sub_dd = (f"≈ {vis.n(_dd_usd, 0)} US$ · {vis.n(_dd_pct, 1)} % del capital · " if _dd_pct is not None else "") \
        + f"racha máx. de SL: {int(tt['racha_SL'])}"
    html(vis.kpi("Máx. drawdown", vis.n(tt["maxDD_R"], 1) + " R", _sub_dd, vis.ROSA))
if _dd_pct is not None and cfg_usada.reglas_activas:
    _lim_t = cfg_usada.limites_efectivos()[1]
    if _lim_t and _dd_pct >= _lim_t:
        st.warning(f"La peor caída desde un máximo ({vis.n(_dd_pct, 1)} % del capital) supera el límite total efectivo de "
                   f"{vis.n(_lim_t, 1)} %. En este historial la cuenta se salvó porque esa caída llegó después de ganar, pero con otro "
                   "punto de arranque (justo antes de esa caída) se habría quemado.")
    elif _lim_t:
        st.caption(f"La peor caída desde un máximo ({vis.n(_dd_pct, 1)} % del capital) queda por debajo del límite total efectivo "
                   f"({vis.n(_lim_t, 1)} %), arranque la cuenta cuando arranque.")

if cfg_usada.reglas_activas and r.get("cuenta"):
    _cu = r["cuenta"]
    _cap_u = float(cfg_usada.capital)
    _dias_tot = int(len(np.unique(r["P"].dia))) if r["P"].dia is not None else 0
    _salt = (_cu["saltadas_dia"] + _cu["saltadas_proteccion"] + _cu["saltadas_riesgo"] + _cu["saltadas_pausa"]
             + _cu.get("saltadas_pausa_gan", 0) + _cu.get("saltadas_retroceso", 0))
    if _cu["quemada"]:
        _gmax = float(_cu.get("balance_max", _cap_u)) - _cap_u
        _ret_q = (f"Antes de quemarse retiraste {vis.n(_cu['retirado'], 0)} US\\$ en {len(_cu['retiros'])} "
                  f"retiro{'s' if len(_cu['retiros']) != 1 else ''}. " if _cu.get("retiros") else "")
        st.error(f"Con estas reglas la cuenta se habría quemado el {str(r['P'].indice[int(_cu['quemada_en'])])[:10]}: "
                 "el resultado termina ahí y el resto del período no se opera. " + _ret_q
                 + ((f"El balance más alto que alcanzó fue de {vis.n(_gmax, 0)} US\\$ por encima del capital ({vis.n(100 * _gmax / _cap_u, 1)} % del capital), "
                     "en un solo ciclo antes de retirar." if _cu.get("retiros") else
                     f"Antes de quemarse llegó a ganar como máximo {vis.n(_gmax, 0)} US\\$ ({vis.n(100 * _gmax / _cap_u, 1)} % del capital).")
                    if _gmax > 0 else "Antes de quemarse nunca estuvo por encima del capital inicial."))
    st.write("")
    html(vis.titulo_seccion("Reglas de la cuenta", "Qué hicieron los límites y controles en el período (tramo «Todo»)"))
    q1, q2, q3, q4 = st.columns(4)
    with q1:
        html(vis.kpi("Días bloqueados", vis.n(_cu["dias_bloqueados"], 0), f"por el límite diario, de {_dias_tot} días",
                     vis.ROSA if _cu["dias_bloqueados"] else vis.INDIGO, 140))
    with q2:
        html(vis.kpi("Señales salteadas", vis.n(_salt, 0),
                     f"{_cu['saltadas_dia']} día bloqueado · {_cu['saltadas_proteccion']} protección · "
                     f"{_cu['saltadas_riesgo']} riesgo · {_cu['saltadas_pausa']} pausa tras pérdida · "
                     f"{_cu.get('saltadas_pausa_gan', 0)} pausa tras ganancia, {_cu.get('saltadas_retroceso', 0)} sin retroceso", vis.VIOLETA, 140))
    with q3:
        _ret_n, _ret_t = len(_cu.get("retiros") or []), float(_cu.get("retirado", 0.0))
        if _cu["quemada"]:
            _sub_q = (f"retiraste {vis.n(_ret_t, 0)} US$ en {_ret_n} retiros antes de quemarse" if _ret_n else
                      f"llegó a +{vis.n(max(float(_cu.get('balance_max', _cap_u)) - _cap_u, 0), 0)} US$ antes de quemarse")
            if _cu["forzadas"]:
                _sub_q += f" · {_cu['forzadas']} cierres forzados"
        elif _cu["forzadas"]:
            _sub_q = f"{_cu['forzadas']} cierres forzados por límite"
        else:
            _sub_q = (f"con {_ret_n} retiros ({vis.n(_ret_t, 0)} US$) · límite total no alcanzado" if _ret_n
                      else "límite total no alcanzado")
        html(vis.kpi("Cuenta quemada", "Sí" if _cu["quemada"] else "No", _sub_q, vis.ROSA if _cu["quemada"] else vis.INDIGO, 140))
    with q4:
        html(vis.kpi("Peor día", vis.n(_cu["peor_dia_usd"], 0, True) + " US$",
                     f"{vis.n(100 * _cu['peor_dia_usd'] / _cap_u, 1, True)} % del capital · balance mínimo "
                     f"{vis.n(100 * (_cu['balance_min'] - _cap_u) / _cap_u, 1, True)} %", vis.tono(_cu["peor_dia_usd"]), 140))
    st.caption("Cada tramo (todo, in-sample, out-of-sample) y cada corrida al azar arranca con una cuenta nueva. "
               "Dentro de una vela no se conoce el máximo flotante, así que los límites del día se aplican de forma aproximada.")

st.write("")
if len(res):
    g1, g2 = st.container(key="par_equity").columns([2, 1])
    acumulado = res["R"].cumsum().tolist()
    pos_oos = int((res["i"] < r["corte"]).sum())
    _fe = pd.to_datetime(res["fecha_entrada"])
    _t1 = r["P"].indice[-1]
    _den = (_t1 - _fe.iloc[0]).total_seconds() or 1.0
    _xs = [d_ / _den for d_ in (_fe - _fe.iloc[0]).dt.total_seconds()]
    _x_oos = None
    try:
        pdin_corte = r["P"].indice[min(int(r["corte"]), len(r["P"].indice) - 1)]
        _x_oos = (pdin_corte - _fe.iloc[0]).total_seconds() / _den
    except Exception:
        pdin_corte = None
    with g1:
        tarjeta_html("Curva de equity (R)",
                     vis.curva_equity(acumulado, str(res["fecha_entrada"].iloc[0])[:10],
                                      str(_t1)[:10], pos_oos, xs=_xs, x_oos=_x_oos),
                     "La zona rosada es el out-of-sample: lo que el modelo no vio al ajustarse. "
                     + (f"Empieza el {str(pdin_corte)[:10]}: {len(res) - pos_oos} de {len(res)} operaciones."
                        if pdin_corte is not None else "")
                     + (f" La cuenta dejó de operar el {str(res['fecha_entrada'].iloc[-1])[:10]}, antes de ese punto, y por eso no queda operación dentro de la zona."
                        "Con las reglas de cuenta (sobre todo con retiros: el balance vuelve al capital pero el piso trailing queda arriba) "
                        "el margen puede quedar tan chico que el SL ya no entra y se saltean todas las señales. "
                        "El out-of-sample se simula aparte con una cuenta nueva, por eso el medidor sí tiene datos."
                        if pos_oos >= len(res) else ""), "acumulado")
    with g2:
        html(vis.tarjeta("Mejor que el azar (out-of-sample)",
                         vis.medidor(to["mejor_que_%azar"], "percentil frente a entradas al azar",
                                     "cerca de 50% = la señal no se distingue de entrar al azar"),
                         "Compara la expectativa con la de entradas aleatorias bajo las mismas reglas."))

st.write("")
anillos = [("Todo", "Todo el período", tt), ("In-sample", "In-sample", ti), ("Out-of-sample", "Out-of-sample", to)]
cols = st.columns(4)
for k, (clave, titulo, fila) in enumerate(anillos):
    with cols[k]:
        html(vis.anillo(fila["%TP"], titulo,
                        f"{int(fila['resueltas'])} operaciones<br>expectativa {vis.n(fila['exp_R'], 2, True)} R<br>"
                        f"equilibrio {vis.n(fila['%equilibrio'], 1)}%", fila["%equilibrio"], uid=f"r{k}",
                        min_alto=ALTO_ANILLOS))
with cols[3]:
    html(vis.tarjeta("Cómo leer los anillos", "<div class='note' style='font-size:.8rem'>"
                     "El anillo es el <b>% de operaciones que llegan al TP</b>. La rayita negra marca el "
                     "<b>% de equilibrio</b> (el mínimo para no perder con ese RR y costos): si el anillo pasa la "
                     "rayita, la expectativa es positiva.</div>", min_alto=ALTO_ANILLOS))

st.write("")
if len(res):
    h1, h2 = st.columns([3, 2])
    with h1:
        anio = r["por_anio"]
        tarjeta_html("Expectativa por año (R)",
                     vis.barras_verticales([(int(a), f_["exp_R"], f"{int(f_['resueltas'])} op.") for a, f_ in anio.iterrows()]),
                     "Un año con pocas operaciones pesa poco: mirá el número debajo de cada barra.", min_alto=ALTO_FILA)
    with h2:
        _pb = tt["pb"] if isinstance(tt["pb"], dict) else {}
        _pasos = [("Cruces detectados", tt["cruces"]), ("Pasan los filtros", tt["tomados"])]
        if _pb:
            _pasos += [("Órdenes dejadas (pullback)", _pb["ordenes"]), ("Entradas ejecutadas", _pb["llenadas"])]
        else:
            _pasos += [("Operaciones tomadas", tt["resueltas"] + tt["abiertas"])]
        cuerpo = vis.embudo(_pasos + [("Llegaron a TP", tt["TP"])])
        _nombres = {"sma": "SMA", "adx": "ADX", "rango": "Rango", "atr": "ATR", "sesion": "Sesión", "tm1": "Tendencia mayor 1", "tm2": "Tendencia mayor 2", "vp": "Volume Profile", "viernes": "Viernes tarde", "noticias": "Noticias"}
        _txt = []
        if r["descartes"]:
            _txt.append("Descartadas por filtro: " + " · ".join(f"{_nombres.get(k, k)} {int(v_)}" for k, v_ in r["descartes"].items()) + ".")
        if _pb and _pb["ordenes"]:
            _txt.append(f"Sin ejecutar: caducaron {_pb['caducadas']}, cruce contrario {_pb['cruce_contrario']}"
                        + (f", canceladas por noticia {_pb['noticias']}" if _pb.get("noticias") else "") + ".")
        _si = int(r["trades"].attrs.get("sl_invalido", 0) or 0)
        if _si:
            _txt.append(f"{_si} señales sin operar: la media quedó del lado equivocado del precio (el SL habría quedado al revés).")
        _txt.append(f"{int(tt['ignoradas'])} señales ignoradas por haber ya una operación abierta.")
        tarjeta_html("Embudo de señales", cuerpo, " ".join(_txt), min_alto=ALTO_FILA)

    # ------------------------------------------------------------- dinero
    st.write("")
    lotes_u, tick_size, tick_value, comision_u = pdin["lotes"], pdin["tick_size"], pdin["tick_value"], pdin["comision"]
    if abs(lotes - lotes_u) > 1e-9:
        st.info(f"Estos valores en dinero son de la corrida con {lotes_u} lotes. Cambiaste el lote en la barra "
                "lateral: volvé a correr para actualizar.")
    try:
        met.validar_lotaje(lotes_u, *pdin["vol"])
        dinero = met.resumen_dinero(tr, tick_size, tick_value, lotes_u, comision_u)
        m1, m2, m3, m4 = st.columns(4)
        with m1:
            html(vis.kpi("Resultado neto", vis.n(dinero["neto"], 2, True), f"con {vis.n(lotes_u)} lotes, tras comisiones", vis.tono(dinero["neto"]), 140))
        with m2:
            html(vis.kpi("Ganancia media (TP)", vis.n(dinero["ganancia_media_TP"], 2, True), "por operación ganadora", vis.INDIGO, 140))
        with m3:
            html(vis.kpi("Pérdida media (SL)", vis.n(dinero["perdida_media_SL"], 2, True), "por operación perdedora", vis.ROSA, 140))
        with m4:
            html(vis.kpi("Máx. drawdown", vis.n(dinero["max_drawdown"], 2), f"riesgo medio por operación: {vis.n(dinero['riesgo_medio_por_operacion'], 2)}", vis.ROSA, 140))
        _ex = met.extremos_diarios(tr, r["P"].indice, tick_size, tick_value, lotes_u, comision_u, claves=eng.claves_dia(r["P"].indice, cfg_usada))
        if _ex:
            d1, d2 = st.columns(2)
            with d1:
                html(vis.kpi("Máx. drawdown diario", vis.n(min(_ex["peor_usd"], 0), 2),
                             f"{_ex['peor_dia']:%d/%m/%Y} · {_ex['peor_ops']} op. · {vis.n(_ex['peor_R'], 1, True)} R "
                             "(peor día, operaciones cerradas)", vis.ROSA, 140))
            with d2:
                html(vis.kpi("Máx. ganancia diaria (TP)", vis.n(max(_ex["mejor_usd"], 0), 2, True),
                             f"{_ex['mejor_dia']:%d/%m/%Y} · {_ex['mejor_ops']} op. · {vis.n(_ex['mejor_R'], 1, True)} R "
                             "(mejor día)", vis.INDIGO, 140))
        st.caption(f"Fórmula: (diferencia de precio / {tick_size}) × {tick_value} × {lotes_u} lotes "
                   f"= {met.valor_por_unidad(tick_size, tick_value, lotes_u):.2f} por cada 1,00 de precio. "
                   "Valores teóricos: el slippage y los gaps pueden hacer que una pérdida real supere la calculada.")
    except ValueError as e:
        st.error(str(e))

# ------------------------------------------------------------- frecuencia
if len(res):
    st.write("")
    html(vis.titulo_seccion("Frecuencia de operaciones", "Promedio de operaciones tomadas en el período analizado"))
    _fr = met.frecuencia(tr, r["P"].indice)
    f1, f2, f3, f4, f4b, f5 = st.columns(6)
    with f1:
        html(vis.kpi("Por día", vis.n(_fr["por_dia"], 2), f"promedio por día con mercado ({_fr.get('dias_mercado', 0)} días)", vis.INDIGO, 165))
    with f2:
        html(vis.kpi("Por semana", vis.n(_fr["por_semana"], 1), "promedio por semana calendario", vis.VIOLETA, 165))
    with f3:
        html(vis.kpi("Por mes", vis.n(_fr["por_mes"], 1), "promedio por mes calendario", vis.ROSA, 165))
    with f4:
        html(vis.kpi("Máx. en un día", str(_fr["max_dia"]), f"operaba en {_fr['dias_con_op']} días del período", vis.AZUL, 165))
    with f4b:
        _MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
                  "noviembre", "diciembre"]
        _mm = _fr.get("mes_max")
        html(vis.kpi("Máx. en un mes", str(_fr.get("max_mes", 0)),
                     f"en {_MESES[_mm[1] - 1]} de {_mm[0]}" if _mm else "sin operaciones", vis.ORQ, 165))
    with f5:
        _sub = (f"del {_fr['sin_op_desde']:%d/%m/%Y} al {_fr['sin_op_hasta']:%d/%m/%Y}"
                if _fr["sin_op_desde"] is not None else "sin lapsos")
        html(vis.kpi("Máx. sin operar", f"{_fr['max_sin_op']} d", _sub, vis.MAGENTA, 165))
    st.caption(f"Total: {_fr['n']} operaciones tomadas (incluye las que no llegaron a TP ni SL). "
               "Con pocas operaciones por mes, los porcentajes tardan más en volverse confiables.")

# ------------------------------------------------------------- tasa de acierto y duración
if len(res):
    st.write("")
    html(vis.titulo_seccion("Tasa de acierto y duración", "Cuántas operaciones ganan y cuánto dura cada una, en el período analizado"))
    _du = met.duraciones(tr, r["P"].indice)
    d1, d2, d3, d4 = st.columns(4)
    with d1:
        html(vis.kpi("Win rate", f"{vis.n(_du['win_rate'], 1)}%",
                     f"{_du['n_tp']} TP y {_du['n_sl']} SL · equilibrio {vis.n(float(tt['%equilibrio']), 1)}%", vis.VIOLETA, 165))
    with d2:
        html(vis.kpi("Duración media", met.fmt_duracion(_du["min_todas"]),
                     f"{vis.n(_du['velas_todas'], 1)} velas · mediana {met.fmt_duracion(_du['min_mediana_todas'])}", vis.INDIGO, 165))
    with d3:
        html(vis.kpi("Media en TP", met.fmt_duracion(_du["min_tp"]),
                     f"{vis.n(_du['velas_tp'], 1)} velas · mediana {met.fmt_duracion(_du['min_mediana_tp'])}", vis.AZUL, 165))
    with d4:
        html(vis.kpi("Media en SL", met.fmt_duracion(_du["min_sl"]),
                     f"{vis.n(_du['velas_sl'], 1)} velas · mediana {met.fmt_duracion(_du['min_mediana_sl'])}", vis.ROSA, 165))
    st.caption("El win rate es sobre las operaciones resueltas (TP o SL). La duración va desde la entrada hasta la vela en que se "
               "cerró, contada en velas (la vela de salida cuenta entera) y pasada a tiempo con la temporalidad; no incluye fines de semana.")

# ------------------------------------------------------------- breakeven
if getattr(cfg_usada, "be_activo", False) and len(tr) and "be" in tr:
    _n_be = int((tr["res"] == "BE").sum())
    _n_act = int(tr["be"].sum())
    _n_ops = int(tr["res"].isin(["TP", "SL", "BE", "PARC_SL"]).sum())
    _n_sig = int(((tr["be"] == 1) & (tr["res"] == "TP")).sum())
    _R_be = float(tr.loc[tr["res"] == "BE", "R"].sum())
    st.write("")
    html(vis.titulo_seccion("Breakeven", "Cuántas operaciones movieron el SL a breakeven y cómo terminaron (tramo «Todo»)"))
    b1, b2, b3 = st.columns(3)
    with b1:
        html(vis.kpi("Activaron breakeven", vis.n(_n_act, 0),
                     f"de {vis.n(_n_ops, 0)} operaciones ({vis.n(100 * _n_act / max(_n_ops, 1), 1)} %)", vis.AZUL, 165))
    with b2:
        html(vis.kpi("Cerraron en breakeven", vis.n(_n_be, 0),
                     f"{vis.n(100 * _n_be / max(_n_ops, 1), 1)} % de las operaciones · {vis.n(_R_be, 2, True)} R en total", vis.ORQ, 165))
    with b3:
        _txt_sig = ("Siguieron hasta el TP" if cfg_usada.salida_modo == "rr" else "Siguieron y cerraron en TP")
        html(vis.kpi(_txt_sig, vis.n(_n_sig, 0),
                     f"de las {vis.n(_n_act, 0)} que activaron ({vis.n(100 * _n_sig / max(_n_act, 1), 1)} %)", vis.INDIGO, 165))
    st.caption("Las operaciones cerradas en breakeven no cuentan como ganadas ni perdidas, no cortan rachas ni activan las pausas "
               "(salvo que lo pidas en «Gestión de riesgo»). Su resultado en R y en dinero sí entra al balance, a la curva de equity "
               "y a la expectativa. Si en una misma vela el precio activa el breakeven y vuelve al nivel, se asume lo peor: cierra en "
               "breakeven.")
    _inval = int(getattr(tr, "attrs", {}).get("be_invalidas", 0) or 0)
    if _inval:
        st.warning(f"En {_inval} operaciones el nivel del breakeven no quedaba por debajo de la activación y no se aplicó.")

# ------------------------------------------------------------- cierre parcial
if getattr(cfg_usada, "parcial_activo", False) and len(tr) and "parcial" in tr:
    _cer = tr[tr["res"].isin(["TP", "SL", "BE", "PARC_SL"])]
    _n_cer = len(_cer)
    _n_par = int(_cer["parcial"].sum())
    _n_psl = int((tr["res"] == "PARC_SL").sum())
    _R_par = float(_cer["R_parcial"].sum())
    _wr_cl = 100 * int((tr["res"] == "TP").sum()) / max(int(tr["res"].isin(["TP", "SL"]).sum()), 1)
    _wr_res = 100 * float((_cer["R"] > 0).mean()) if _n_cer else float("nan")
    _be_pos = int(((tr["res"] == "BE") & (tr["R"] > 0)).sum())
    _fr_real = eng.fraccion_parcial(cfg_usada)
    st.write("")
    html(vis.titulo_seccion("Cierre parcial", "Cuántas operaciones cobraron el parcial y cómo terminó el resto (tramo «Todo»)"))
    p1, p2, p3, p4 = st.columns(4)
    with p1:
        html(vis.kpi("Cobraron el parcial", vis.n(_n_par, 0),
                     f"de {vis.n(_n_cer, 0)} operaciones ({vis.n(100 * _n_par / max(_n_cer, 1), 1)} %) · {vis.n(_R_par, 2, True)} R cobrados", vis.AZUL, 165))
    with p2:
        html(vis.kpi("Resto cerrado en SL / BE", vis.n(_n_psl, 0),
                     f"{vis.n(100 * _n_psl / max(_n_par, 1), 1)} % de las que cobraron el parcial", vis.ORQ, 165))
    with p3:
        html(vis.kpi("Win rate clásico", f"{vis.n(_wr_cl, 1)}%", "TP contra SL; los parciales con SL del resto no cuentan", vis.INDIGO, 165))
    with p4:
        html(vis.kpi("Win rate por resultado", f"{vis.n(_wr_res, 1)}%", "operaciones con R total mayor que 0", vis.AZUL, 165))
    st.caption(f"Se cierra el {vis.n(100 * _fr_real, 1)} % de la posición (el porcentaje pedido, redondeado al paso de volumen). "
               "El resultado de cada operación en R es la suma ponderada: parte cerrada × nivel + resto × su resultado. "
               "En operaciones.csv están las columnas parcial, R_parcial y R_resto."
               + (f" El win rate por resultado cuenta como ganadas {vis.n(_be_pos, 0)} operaciones de breakeven con nivel mayor que 0." if _be_pos else ""))

# ------------------------------------------------------------- reentrada
if getattr(cfg_usada, "reentrada_activa", False) and len(tr) and "reentrada" in tr:
    _cer_r = tr[tr["res"].isin(["TP", "SL", "BE", "PARC_SL"])]
    _re = _cer_r[_cer_r["reentrada"] > 0]
    _en = _cer_r[_cer_r["reentrada"] == 0]
    st.write("")
    html(vis.titulo_seccion("Reentrada", "Cómo rindieron las reentradas frente a las entradas por cruce (tramo «Todo»)"))
    if not len(_re):
        st.info("No hubo reentradas en el período: ninguna operación ganadora tuvo un retroceso que cumpliera las condiciones.")
    else:
        def _fila(x):
            return (len(x), 100 * float((x["R"] > 0).mean()), float(x["R"].mean()), float(x["R"].sum()))
        _nr, _wr_r, _ex_r, _sum_r = _fila(_re)
        _ne, _wr_e, _ex_e, _sum_e = _fila(_en) if len(_en) else (0, float("nan"), float("nan"), 0.0)
        q1, q2, q3, q4 = st.columns(4)
        with q1:
            html(vis.kpi("Reentradas", vis.n(_nr, 0), f"{vis.n(100 * _nr / max(len(_cer_r), 1), 1)} % de las operaciones · {int((_re['reentrada'] == 2).sum())} fueron la 2.ª de su tendencia", vis.AZUL, 165))
        with q2:
            html(vis.kpi("Acierto de las reentradas", f"{vis.n(_wr_r, 1)}%", f"entradas por cruce: {vis.n(_wr_e, 1)}%", vis.INDIGO, 165))
        with q3:
            html(vis.kpi("R medio por reentrada", vis.n(_ex_r, 2, True), f"entradas por cruce: {vis.n(_ex_e, 2, True)} R", vis.ORQ, 165))
        with q4:
            html(vis.kpi("R total de las reentradas", vis.n(_sum_r, 2, True), f"entradas por cruce: {vis.n(_sum_e, 2, True)} R", vis.AZUL, 165))
        st.caption("Compará con la misma configuración sin reentrada (también en el tramo fuera de muestra): que sume R total no alcanza, "
                   "importa que las reentradas rindan bien por operación y que no empeoren la caída máxima. "
                   "En operaciones.csv la columna reentrada vale 0 (cruce), 1 o 2.")

# ------------------------------------------------------------- fin de semana
if not getattr(cfg_usada, "finde_mantener", True) and len(tr):
    _fin = tr[tr["motivo"] == "finde"]
    _n_f, _n_ops_f = len(_fin), int(tr["res"].isin(["TP", "SL", "BE", "PARC_SL"]).sum())
    _g_f, _R_f = int((_fin["res"] == "TP").sum()), float(_fin["R"].sum())
    _blq = int((r.get("descartes") or {}).get("viernes", 0))
    st.write("")
    html(vis.titulo_seccion("Fin de semana", "Operaciones que se cerraron el viernes antes del cierre del mercado (tramo «Todo»)"))
    w1, w2, w3 = st.columns(3)
    with w1:
        html(vis.kpi("Cerradas por fin de semana", vis.n(_n_f, 0),
                     f"{vis.n(100 * _n_f / max(_n_ops_f, 1), 1)} % de las operaciones · {vis.n(_R_f, 2, True)} R en total", vis.ORQ, 165))
    with w2:
        html(vis.kpi("Cerraron en ganancia", vis.n(_g_f, 0),
                     f"de las {vis.n(_n_f, 0)} cerradas ({vis.n(100 * _g_f / max(_n_f, 1), 1)} %)", vis.AZUL, 165))
    with w3:
        if cfg_usada.finde_no_abrir_desde is not None:
            _hf = sesmod.local_a_art(cfg_usada.finde_no_abrir_desde, "America/New_York", date.today())
            html(vis.kpi("Entradas del viernes bloqueadas", vis.n(_blq, 0),
                         f"desde las {int(round(_hf * 60)) % 1440 // 60:02d}:{int(round(_hf * 60)) % 60:02d} hora Argentina (hoy)", vis.INDIGO, 165))
        else:
            html(vis.kpi("Cerraron en pérdida", vis.n(_n_f - _g_f, 0),
                         f"de las {vis.n(_n_f, 0)} cerradas ({vis.n(100 * (_n_f - _g_f) / max(_n_f, 1), 1)} %)", vis.INDIGO, 165))
    st.caption("El cierre se hace en la última vela de la semana, al precio de cierre, y paga el spread. Cuenta como ganada si ese "
               "resultado es positivo y como perdida si no, y entra a las rachas, al dinero y a las pausas como cualquier otra "
               "operación. Las órdenes pendientes del pullback que no se llenaron antes del cierre se cancelaron.")

# ------------------------------------------------------------- cierre por tiempo
if getattr(cfg_usada, "tstop_activo", False) and len(tr):
    _ts_ = tr[tr["motivo"] == "tiempo"]
    _n_ts, _n_ops_ts = len(_ts_), int(tr["res"].isin(["TP", "SL", "BE", "PARC_SL"]).sum())
    st.write("")
    html(vis.titulo_seccion("Cierre por tiempo", "Operaciones cerradas a mercado porque no arrancaron (tramo «Todo»)"))
    t1, t2, t3 = st.columns(3)
    with t1:
        html(vis.kpi("Cerradas por tiempo", vis.n(_n_ts, 0),
                     f"{vis.n(100 * _n_ts / max(_n_ops_ts, 1), 1)} % de las operaciones · {vis.n(float(_ts_['R'].sum()), 2, True)} R en total", vis.ORQ, 165))
    with t2:
        html(vis.kpi("R promedio de esos cierres", vis.n(float(_ts_["R"].mean()) if _n_ts else 0.0, 2, True),
                     "contra −1 R si hubieran llegado al SL", vis.AZUL, 165))
    with t3:
        html(vis.kpi("Después de N velas", vis.n(int(cfg_usada.tstop_velas), 0),
                     f"si van en {vis.n(float(cfg_usada.tstop_r), 2, True)} R o peor", vis.INDIGO, 165))
    st.caption("Se evalúa una sola vez por operación, al cierre de la vela N desde la entrada, y solo si sigue abierta y el breakeven no se "
               "activó. Si en esa vela se toca el SL o el TP, manda el SL o el TP. Se cierra al precio de cierre y paga el spread; cuenta "
               "como ganada o perdida según su resultado. El % de equilibrio no tiene en cuenta estos cierres.")

# ------------------------------------------------------------- trading de noticias
if getattr(cfg_usada, "noticias_activo", False):
    _N_ = r["P"].noti or {}
    _nt_ = tr[tr["motivo"] == "noticia"] if len(tr) else tr
    _n_nt, _n_ops_nt = len(_nt_), int(tr["res"].isin(["TP", "SL", "BE", "PARC_SL"]).sum()) if len(tr) else 0
    _desc_nt = int((r.get("descartes") or {}).get("noticias", 0)) + int(((tt["pb"] if isinstance(tt["pb"], dict) else {}) or {}).get("noticias", 0))
    st.write("")
    html(vis.titulo_seccion("Trading de noticias", f"Qué hizo el filtro de noticias (ventana de ±{vis.n(float(cfg_usada.noticias_min), 0)} min, tramo «Todo»)"))
    n1, n2, n3, n4 = st.columns(4)
    with n1:
        _ev_n = _N_.get("eventos", [])
        _por_año = _N_.get("años") or {}
        html(vis.kpi("Noticias en el período", vis.n(int(len(_ev_n)), 0),
                     ("detectadas en las velas: " + " · ".join(f"{a} {c}" for a, c in sorted(_por_año.items()))) if _por_año
                     else ("del calendario cargado" if cfg_usada.noticias_fuente == "csv" else "ninguna detectada"), vis.AZUL, 165))
    with n2:
        html(vis.kpi("Señales descartadas", vis.n(_desc_nt, 0), "dentro de la ventana de una noticia (entradas, reentradas y órdenes)", vis.INDIGO, 165))
    with n3:
        if cfg_usada.noticias_cerrar_r is None:
            html(vis.kpi("Cierres antes de la noticia", "—", "regla 2 apagada", vis.ORQ, 165))
        else:
            html(vis.kpi("Cierres antes de la noticia", vis.n(_n_nt, 0),
                         f"{vis.n(100 * _n_nt / max(_n_ops_nt, 1), 1)} % de las operaciones · {vis.n(float(_nt_['R'].sum()) if _n_nt else 0.0, 2, True)} R en total", vis.ORQ, 165))
    with n4:
        html(vis.kpi("R promedio de esos cierres", vis.n(float(_nt_["R"].mean()) if _n_nt else 0.0, 2, True),
                     (f"si iban en {vis.n(float(cfg_usada.noticias_cerrar_r), 2, True)} R o peor" if cfg_usada.noticias_cerrar_r is not None else "sin cierre previo"), vis.AZUL, 165))
    for _av in _N_.get("avisos", []):
        st.warning(_av)
    st.caption("Las noticias detectadas en las velas se conocen a posteriori (solo las que movieron el precio): el backtest puede salir algo mejor que con el "
               "calendario real. Solo se cubren las operaciones ABIERTAS cerca de la noticia: una operación abierta desde antes que sigue en ganancia "
               "atraviesa la noticia. Las que se cierran en una noticia (R pagado por el spread) cuentan como cualquier otro cierre.")

# ------------------------------------------------------------- retiros de la cuenta (simulados) u objetivo y retiros (teorico)
_retiro_sim = bool(cfg_usada.reglas_activas and cfg_usada.retiro_activo and r.get("cuenta"))
if _retiro_sim:
    st.write("")
    html(vis.titulo_seccion("Retiros de la cuenta", "Retirando toda la ganancia al llegar al objetivo: cuántos retiros se pudieron hacer y si la cuenta aguantó"))
    _cu_r, _cap_r = r["cuenta"], float(cfg_usada.capital)
    try:
        _riesgo_ref = float((res["dist"] * float(cfg_usada.usd_por_unidad)).quantile(0.9))
    except Exception:
        _riesgo_ref = None
    _rt = ret.resumen(_cu_r, r["P"].indice, _cap_r, _riesgo_ref)
    _cons_on = bool(cfg_usada.consistencia_pct > 0)
    _meta_r = f"+{vis.n(cfg_usada.retiro_pct, 1)}% (US$ {vis.n(_cap_r * cfg_usada.retiro_pct / 100, 0)})"
    t1, t2, t3, t4 = st.columns(4)
    with t1:
        html(vis.kpi("Retiros logrados", str(_rt["n"]),
                     f"cada vez que suma {_meta_r} · retirado en total US$ {vis.n(_rt['total'], 0)}", vis.VIOLETA, 165))
    with t2:
        if _rt["quemada"]:
            html(vis.kpi("Tiempo hasta quemarse", met.fmt_duracion(_rt["hasta_quemarse_min"]),
                         f"del {_rt['inicio']:%d/%m/%Y} al {_rt['quemada_ts']:%d/%m/%Y} · {_rt['dias_operados']} días con operaciones · "
                         f"{met.fmt_duracion(_rt['desde_ultimo_min'])} desde el último retiro", vis.ROSA, 165))
        else:
            html(vis.kpi("Tiempo hasta quemarse", "No se quemó",
                         ("pero sin margen para operar desde el " + f"{_rt['sin_margen_ts']:%d/%m/%Y}") if _rt["sin_margen_ts"] is not None
                         else "la cuenta llegó al final del período",
                         vis.ROSA if _rt["sin_margen_ts"] is not None else vis.INDIGO, 165))
    with t3:
        if _rt["n"]:
            html(vis.kpi("Tiempo medio entre retiros", met.fmt_duracion(_rt["medio"]),
                         f"mediana {met.fmt_duracion(_rt['mediana'])} · mín {met.fmt_duracion(_rt['minimo'])} · "
                         f"máx {met.fmt_duracion(_rt['maximo'])}", vis.AZUL, 165))
        else:
            html(vis.kpi("Tiempo medio entre retiros", "–", "todavía no hubo ningún retiro", vis.AZUL, 165))
    with t4:
        html(vis.kpi("Ciclo en curso", f"{vis.n(100 * _rt['ciclo_avance'] / _cap_r, 1, True)}%",
                     f"US$ {vis.n(_rt['ciclo_avance'], 0, True)} sobre el capital inicial al cierre del período"
                     + (" (la cuenta se quemó)" if _rt["quemada"] else ""), vis.tono(_rt["ciclo_avance"]), 165))
    if _cons_on and _rt["n"]:
        _nes = _rt["n_estirados"]
        st.info(f"**Consistencia {vis.n(cfg_usada.consistencia_pct, 0)} %:** el mejor día de cada ciclo no puede pasar de "
                f"US$ {vis.n(_cap_r * cfg_usada.retiro_pct / 100 * cfg_usada.consistencia_pct / 100, 0)} si se retira el mínimo. "
                + (f"{_nes} de {_rt['n']} retiros tuvieron que esperar a juntar más que el mínimo (retiraron US$ {vis.n(sum(m for m, e in zip(_rt['montos'], _rt['estirados']) if e), 0)} en total)."
                   if _nes else "Todos los retiros se hicieron justo en el mínimo."))
    if _rt["sin_margen_ts"] is not None:
        st.warning(f"**La cuenta quedó sin margen para operar desde el {_rt['sin_margen_ts']:%d/%m/%Y}.** No se quemó, pero desde ahí se "
                   f"descartaron {_rt['sin_margen_n']} señales porque el SL arriesgaba más que lo que le queda hasta el límite, así que no "
                   "puede recuperarse. Lo que pasa después de esa fecha no está probado en el backtest.")
    if _rt["n"]:
        with st.expander("Ver cada retiro"):
            _filas_r, _prev = [], _rt["inicio"]
            for _k, (_f, _m, _t) in enumerate(zip(_rt["fechas"], _rt["montos"], _rt["tiempos_min"]), 1):
                _filas_r.append([str(_k), _prev.strftime("%d/%m/%Y %H:%M"), _f.strftime("%d/%m/%Y %H:%M"), met.fmt_duracion(_t),
                                 f"{vis.n(_m, 0, True)} ({vis.n(100 * _m / _cap_r, 1, True)}%)",
                                 "–" if _rt["margen_tras"][_k - 1] is None else vis.n(_rt["margen_tras"][_k - 1], 0),
                                 "–" if _rt["margen_tras"][_k - 1] is None else vis.n(_rt["sugeridos"][_k - 1], 0)]
                                + ([vis.n(_rt["mejores_dias"][_k - 1], 0), "Esperó" if _rt["estirados"][_k - 1] else "En el mínimo"] if _cons_on else []))
                _prev = _f
            html(vis.tabla_html(["#", "Desde", "Hasta", "Tiempo", "Retirado (US$)", "Margen al límite tras retirar (US$)",
                                 "Retiro sugerido (US$)"] + (["Mejor día (US$)", "Consistencia"] if _cons_on else []), _filas_r))
            if _rt["colchon"]:
                st.caption(f"Retiro sugerido: lo máximo que podés sacar dejando al menos US$ {vis.n(_rt['colchon'], 0)} de margen sobre el límite total "
                           f"({ret.COLCHON_OPS} veces la pérdida de un SL grande, el percentil 90 de este historial). Con límite total estático "
                           "el margen tras retirar siempre es el mismo y casi nunca limita; con trailing, retirar más sube el piso y "
                           "te deja menos colchón. Si el sugerido es menor que lo retirado, convenía sacar menos y dejar el resto en la cuenta.")
    st.caption("Es la misma simulación de la cuenta: al llegar al objetivo se retira TODA la ganancia del ciclo y el balance vuelve al "
               "capital inicial. El piso de pérdida total trailing se mantiene en el máximo anterior y el retiro no cuenta como "
               "pérdida del día. No incluye plazos ni reparto de ganancias de la firma. Tiempo calendario (incluye fines de semana).")

    # ---- lotaje y RR sugeridos para retirar el minimo respetando la consistencia
    if _cons_on:
        st.write("")
        html(vis.titulo_seccion("Lotaje y RR para la consistencia", "Con qué lotaje (y RR) se puede retirar justo el mínimo sin que el mejor día lo estire"))
        _firma_s = (repr(cfg_usada), len(r["P"].indice), str(r["P"].indice[0]), str(r["P"].indice[-1]))
        _con_rr = st.checkbox("Probar también otros RR", key="sug_con_rr",
                              help="Cambiar el RR cambia la estrategia (el win rate y el R total), no solo los dólares. Tarda más porque simula cada combinación.")
        if st.button("Sugerir lotaje y RR", key="btn_sugerir_cons"):
            with st.spinner("Probando lotajes…" if not _con_rr else "Probando lotajes y RR…"):
                estado.sugerencia = {"firma": _firma_s + (bool(_con_rr),), "datos": ret.sugerir(r["P"], cfg_usada, tr, bool(_con_rr))}
        _sg = estado.get("sugerencia")
        if _sg and _sg["firma"] == _firma_s + (bool(_con_rr),):
            _d = _sg["datos"]
            if _d["riesgo_max"] is not None:
                st.markdown(f"**Cota segura:** tu mejor día del historial fue de **{vis.n(_d['mejor_dia_r'], 1)} R**. Para que ese día no pase de "
                            f"US$ {vis.n(_d['tope_dia'], 0)}, el riesgo por operación tendría que ser de **US$ {vis.n(_d['riesgo_max'], 0)}** o menos "
                            f"(ahora es de unos US$ {vis.n(_d['riesgo_base'], 0)})"
                            + (f", es decir **{vis.n(_d['lotes_max'], 2)} lotes** en lugar de {vis.n(float(cfg_usada.lotes), 2)}." if _d["lotes_max"] else "."))
            if _d["filas"]:
                _mj = _d["mejor"]
                _filas_s = [[("★ " if i == _mj else "") + vis.n(f["lotes"], 2), vis.n(f["rr"], 1), vis.n(f["riesgo"], 0), vis.n(f["tp_usd"], 0),
                             str(f["n"]), f"{f['sin_estirar']} de {f['n']}", vis.n(f["total"], 0), "Sí" if f["quemada"] else "No",
                             met.fmt_duracion(f["medio_min"]) if f["medio_min"] else "–"] for i, f in enumerate(_d["filas"])]
                html(vis.tabla_html(["Lotes", "RR", "Riesgo por op. (US$)", "Ganadora (US$)", "Retiros", "En el mínimo", "Total retirado (US$)",
                                     "¿Se quemó?", "Tiempo medio entre retiros"], _filas_s))
                _f = _d["filas"][_mj]
                if _d.get("cumple"):
                    st.success(f"★ Sugerido: poné **{vis.n(_f['lotes'], 2)} lotes y SL de US$ {vis.n(_f['riesgo'], 0)}**" + (f" con RR {vis.n(_f['rr'], 1)}" if _con_rr else "")
                               + f" (el mismo SL en precio que ahora, en la misma proporción: × {vis.n(_f['lotes'] / float(cfg_usada.lotes), 2)}). "
                               f"Es la combinación que retira el mínimo en menos tiempo: {_f['sin_estirar']} de {_f['n']} retiros en el mínimo, uno cada "
                               f"{met.fmt_duracion(_f['medio_min'])} en promedio, y US$ {vis.n(_f['total'], 0)} retirados en total.")
                else:
                    st.warning("Ninguna combinación probada hace casi todos los retiros en el mínimo sin quemar la cuenta. La más cercana es la marcada con ★. "
                               "Probá un objetivo de retiro mayor o una consistencia más alta.")
            st.caption("El lotaje solo escala los dólares: el SL en precio y el resultado en R no cambian. Los retiros «en el mínimo» son los que no tuvieron que "
                       "esperar por el mejor día. Se sugiere la que retira el mínimo en menos tiempo entre las combinaciones que no queman la cuenta y hacen al menos el 90 % de los "
                       "retiros en el mínimo. Es el resultado de ESTE historial: tomalo como orientación. Cambiar el RR modifica la estrategia, no solo los dólares.")
        elif _sg:
            st.info("Cambiaron las reglas o los datos desde el último cálculo: volvé a sugerir.")

    # ---- monto ideal: repite la simulacion con distintos objetivos
    st.write("")
    html(vis.titulo_seccion("Monto ideal a retirar", "El objetivo por retiro que más retira en este historial, probando varios con las mismas reglas"))
    _firma_b = (repr(cfg_usada), len(r["P"].indice), str(r["P"].indice[0]), str(r["P"].indice[-1]))
    if st.button("Calcular el monto ideal", key="btn_barrido_retiro"):
        with st.spinner("Probando distintos objetivos…"):
            estado.barrido = {"firma": _firma_b, "datos": ret.barrido(r["P"], cfg_usada)}
    _bar = estado.get("barrido")
    if _bar and _bar["firma"] == _firma_b:
        _ideal = _bar["datos"]["ideal"]
        _filas_b = [[("★ " if f["pct"] == _ideal else "") + f"{vis.n(f['pct'], 1)} %", vis.n(f["usd"], 0), str(f["n"]),
                     vis.n(f["total"], 0), "Sí" if f["quemada"] else "No",
                     met.fmt_duracion(f["hasta_quemarse_min"]) if f["quemada"] else "–"] for f in _bar["datos"]["filas"]]
        html(vis.tabla_html(["Objetivo", "US$ por retiro", "Retiros", "Total retirado (US$)", "¿Se quemó?", "Duró"], _filas_b))
        _fi = next(f for f in _bar["datos"]["filas"] if f["pct"] == _ideal)
        st.caption(f"★ El que más retira en este historial: {vis.n(_ideal, 1)} % (US$ {vis.n(_fi['usd'], 0)} por retiro), "
                   f"{_fi['n']} retiros por US$ {vis.n(_fi['total'], 0)}" + (", pero la cuenta se quema." if _fi["quemada"] else ".")
                   + " Es el mejor de ESTA secuencia de operaciones: con otro punto de arranque puede cambiar, así que tomalo como "
                   "orientación y no como un valor exacto. Retirar chico y seguido cobra más veces pero te saca el colchón cada vez; "
                   "retirar grande junta colchón pero tarda más.")
    elif _bar:
        st.info("Cambiaron las reglas o los datos desde el último cálculo: volvé a calcular el monto ideal.")
if len(res) and dinero and not _retiro_sim:
    st.write("")
    html(vis.titulo_seccion("Objetivo y retiros", "Cuánto tarda en ganar un % del balance inicial y, si retiraras cada vez, en volver a ganarlo"))
    _cap = float(pdin.get("capital", 0.0))
    _c_obj, _c_eq = st.columns([1, 3])
    with _c_obj:
        _obj_pct = st.number_input("Objetivo por retiro (% del balance inicial)", 0.5, 100.0, 5.0, 0.5, key="obj_retiro")
    with _c_eq:
        if _cap > 0:
            html(f"<div style='padding-top:2.05rem;font-size:.8rem;color:{vis.SUAVE}'>= US$ {vis.n(_cap * _obj_pct / 100, 0)} "
                 f"sobre un balance inicial de US$ {vis.n(_cap, 0)}</div>")
    if _cap <= 0:
        st.info("Cargá el capital de la cuenta (sección 7 de la barra lateral, «Lotaje y dinero») y volvé a correr para calcular el objetivo.")
    else:
        _ob = met.ciclos_objetivo(tr, r["P"].indice, tick_size, tick_value, lotes_u, comision_u, _cap, _obj_pct)
        _rs, _ec, _cs = _ob["resumen"], _ob["en_curso"], _ob["ciclos"]
        _meta = f"+{vis.n(_obj_pct, 1)}% (US$ {vis.n(_ob['objetivo_usd'], 0)})"
        o1, o2, o3, o4 = st.columns(4)
        with o1:
            if _cs:
                html(vis.kpi("Primer objetivo", met.fmt_duracion(_rs["primero"]),
                             f"{_meta} · del {_cs[0]['desde']:%d/%m/%Y} al {_cs[0]['hasta']:%d/%m/%Y}", vis.INDIGO, 165))
            else:
                html(vis.kpi("Primer objetivo", "No llegó",
                             f"{_meta} · al cierre del período iba en {vis.n(_ec['avance_pct'], 1, True)}%", vis.ROSA, 165))
        with o2:
            html(vis.kpi("Retiros logrados", str(_rs["n"]),
                         f"cada vez que suma {_meta} · retirado en total US$ {vis.n(_rs['retirado'], 0)}", vis.VIOLETA, 165))
        with o3:
            if _cs:
                html(vis.kpi("Tiempo medio entre retiros", met.fmt_duracion(_rs["medio"]),
                             f"mediana {met.fmt_duracion(_rs['mediana'])} · mín {met.fmt_duracion(_rs['minimo'])} · "
                             f"máx {met.fmt_duracion(_rs['maximo'])}", vis.AZUL, 165))
            else:
                html(vis.kpi("Tiempo medio entre retiros", "–", "todavía no hubo ningún retiro", vis.AZUL, 165))
        with o4:
            html(vis.kpi("Ciclo en curso", f"{vis.n(_ec['avance_pct'], 1, True)}%",
                         f"desde el {_ec['desde']:%d/%m/%Y} · {met.fmt_duracion(_ec['min'])} · {_ec['ops']} op. · "
                         f"faltan US$ {vis.n(max(_ec['falta_usd'], 0), 0)}", vis.tono(_ec["avance"]), 165))
        if _cs:
            with st.expander("Ver cada retiro"):
                _filas_o = [[str(c["n"]), c["desde"].strftime("%d/%m/%Y %H:%M"), c["hasta"].strftime("%d/%m/%Y %H:%M"),
                             met.fmt_duracion(c["min"]), str(c["ops"]),
                             f"{vis.n(c['ganado'], 0, True)} ({vis.n(100 * c['ganado'] / _cap, 1, True)}%)"] for c in _cs]
                html(vis.tabla_html(["#", "Desde", "Hasta", "Tiempo", "Operaciones", "Ganado (US$)"], _filas_o))
        st.caption("Cada ciclo arranca con el balance inicial. Cuando la ganancia de las operaciones cerradas llega al objetivo se "
                   "supone que retirás todo lo ganado (el balance vuelve al inicial) y empieza otro ciclo. Las caídas cuentan: "
                   "si el ciclo baja de cero, primero hay que recuperarlas. Es tiempo calendario (incluye fines de semana) hasta la "
                   "vela de salida de la operación que alcanzó el objetivo. Valores teóricos, sin contar la ganancia flotante. "
                   "Con pocos retiros el promedio no es confiable.")

# ------------------------------------------------------------- rachas
if len(res):
    st.write("")
    html(vis.titulo_seccion("Rachas máximas", "Las 5 series más largas de TP seguidos y de SL seguidos en el período"))
    _rach = met.rachas(tr, r["P"].indice, 5)
    _usd = dinero["riesgo_medio_por_operacion"] if dinero else None
    cr1, cr2 = st.columns(2)
    for _col, _k, _tit, _nota in ((cr1, "TP", "Ganadoras seguidas (TP)", "Mejor racha positiva."),
                                  (cr2, "SL", "Perdedoras seguidas (SL)", "Sirve para dimensionar el peor tramo que habrías tenido que aguantar.")):
        with _col:
            _filas = [[f"{i}°", str(x["largo"]), x["desde"].strftime("%d/%m/%Y"), x["hasta"].strftime("%d/%m/%Y"),
                       vis.n(x["R"], 1, True) + " R" + (f" (≈ {vis.n(x['R'] * _usd, 0, True)} US$)" if _usd else "")]
                      for i, x in enumerate(_rach[_k], 1)]
            tarjeta_html(_tit, vis.tabla_html(["#", "Operaciones", "Desde", "Hasta", "Resultado"], _filas) if _filas
                         else "<div class='note'>Sin operaciones de este tipo.</div>", _nota)

# ------------------------------------------------------------- lectura
st.write("")
lineas = []
for nombre, fila in (("in-sample", ti), ("out-of-sample", to)):
    lineas.append(f"expectativa {'positiva' if fila['exp_R'] > 0 else 'negativa o nula'} en {nombre} "
                  f"({vis.n(fila['exp_R'], 2, True)} R, {int(fila['resueltas'])} operaciones)")
aviso_muestra = ("<br><br>La muestra out-of-sample es chica: tomá el resultado con cautela."
                 if to["resueltas"] < 100 else "")
html(vis.insight(
    "Lectura del resultado",
    "Hay " + " y ".join(lineas) + f". Frente al azar, el out-of-sample quedó en el percentil "
    f"<b>{vis.n(to['mejor_que_%azar'], 0)}</b>." + aviso_muestra +
    f"<br><br>Llevás <b>{estado.contador.n}</b> pruebas en esta sesión: cuantas más probás, "
    "más probable es que alguna salga bien solo por azar. Esto no demuestra una ventaja por sí solo."))

# ------------------------------------------------------------- conclusión final
st.write("")
meses_datos = max((r["P"].indice[-1] - r["P"].indice[0]).days / 30.44, 0.1)
usd_R = dinero["riesgo_medio_por_operacion"] if dinero else None
veredicto = vd.evaluar_veredicto(r, cfg_usada, meses_datos, usd_R, pdin.get("capital", 0.0),
                                 pdin.get("limite_pct", 10.0), estado.contador.n)
sl_usd_u = tp_usd_u = 0.0
if cfg_usada.sl_modo == "precio" and cfg_usada.ruptura is None and cfg_usada.liquidez is None:
    sl_usd_u = cfg_usada.sl_valor * met.valor_por_unidad(pdin["tick_size"], pdin["tick_value"], pdin["lotes"])
    tp_usd_u = 0.0 if cfg_usada.salida_modo == "senal" else sl_usd_u * cfg_usada.rr
_tf = globals().get("tf")
tf_txt = regla if regla != "No" else (_tf or "")
_vd_clave = (cfg_usada, act_res, float(pdin["lotes"]), _REGLA_TF.get(regla, "") if regla != "No" else (_tf or ""),
             veredicto["nivel"], veredicto["titulo"])
if estado.get("veredicto_bot_clave") != _vd_clave:
    estado.veredicto_bot = (cfg_usada, veredicto, act_res, float(pdin["lotes"]), _vd_clave[3])
    estado.veredicto_bot_clave = _vd_clave
    st.rerun()          # la barra lateral ya se dibujó: se repite para que el botón del bot vea el veredicto nuevo
relato = vd.describir(cfg_usada, act_res, tf_txt, r["P"].indice[0], r["P"].indice[-1], meses_datos, pdin["lotes"],
                      dinero["neto"] if dinero else None, int(tt["resueltas"]), int(tt["TP"]), int(tt["SL"]),
                      float(tt["exp_R"]) if tt["exp_R"] == tt["exp_R"] else 0.0,
                      dinero["max_drawdown"] if dinero else None, sl_usd_u, tp_usd_u)
if cfg_usada.reglas_activas and r.get("cuenta"):
    _cu2 = r["cuenta"]
    _ed, _et = cfg_usada.limites_efectivos()
    relato += (f"<br><br>Con las reglas de cuenta aplicadas (límite diario {vis.n(_ed, 1)} %, total {vis.n(_et, 1)} %): "
               f"{_cu2['dias_bloqueados']} días bloqueados, {_cu2['saltadas_dia'] + _cu2['saltadas_proteccion'] + _cu2['saltadas_riesgo'] + _cu2['saltadas_pausa'] + _cu2.get('saltadas_pausa_gan', 0)} "
               f"señales salteadas y la cuenta " + ("<b>se habría quemado</b>." if _cu2["quemada"] else "no se quemó."))
html(vis.titulo_seccion("Conclusión final", "Qué habría pasado, si vale la pena intentarla y con qué probabilidad"))
html(vis.tarjeta("Qué habría pasado", f'<div style="font-size:.95rem;line-height:1.6;color:{vis.TEXTO}">{relato}</div>',
                 "Resultado teórico sobre datos pasados: no incluye slippage ni gaps."))
st.write("")
html(vis.veredicto_caja("Veredicto", veredicto["titulo"],
                        f"<div>{veredicto['siguiente_paso']}</div>"
                        f"<div style='margin-top:8px;opacity:.85;font-size:.8rem'>Puntaje: {veredicto['puntos']} de "
                        f"{veredicto['tope']} (los criterios de abajo, sin contar la muestra).</div>", veredicto["nivel"]))
st.write("")
v1, v2 = st.columns([1, 1])
with v1:
    filas_c = [[vd.SIMBOLO[e_], nombre, det] for e_, nombre, det in veredicto["checks"]]
    html(vis.tarjeta("Criterios del veredicto", vis.tabla_html(
        ["", "Criterio", "Resultado"], filas_c, izq=(1, 2),
        clase=lambda i, j: ("pos" if filas_c[i][0] == "✓" else "neg" if filas_c[i][0] == "✕" else None) if j == 0 else None),
        "✓ cumple · ! con reservas · ✕ no cumple."))
with v2:
    por_h = {f["meses"]: f for f in veredicto["proy_total"]}
    por_o = {f["meses"]: f for f in veredicto["proy_oos"]}
    nombres_h = {1: "1 mes", 3: "3 meses", 6: "6 meses", 12: "1 año"}
    mon = lambda x: (vis.n(x * usd_R, 0, True) if usd_R else vis.n(x, 1, True) + " R")
    filas_p = []
    for h_ in vd.HORIZONTES:
        if h_ not in por_h:
            continue
        ft, fo = por_h[h_], por_o.get(h_)
        cons = fo or ft                                 # el escenario conservador manda si existe
        filas_p.append([nombres_h[h_], f"~{ft['n']}", f"{vis.n(100 * ft['p_ganar'], 0)}%",
                        f"{vis.n(100 * fo['p_ganar'], 0)}%" if fo else "–",
                        f"{mon(cons['R_mediana'])} ({mon(cons['R_p5'])} a {mon(cons['R_p95'])})",
                        f"{vis.n(100 * cons['p_limite'], 0)}%" if cons["p_limite"] is not None else "–"])
    def _cls(i, j):
        if j in (2, 3) and filas_p[i][j] != "–":
            x = float(filas_p[i][j].rstrip("%").replace(",", "."))
            return "pos" if x >= 70 else "neg" if x <= 50 else None
        return None
    html(vis.tarjeta("Probabilidad de terminar en ganancia", vis.tabla_html(
        ["Horizonte", "Operaciones", "Con todo el historial", "Solo out-of-sample", "Resultado típico (rango 90%)",
         "Toca la pérdida máx."], filas_p, clase=_cls),
        f"Frecuencia observada: ~{vis.n(veredicto['tasa_mes'], 1)} operaciones por mes. El resultado típico y el riesgo usan el "
        "escenario más conservador disponible (out-of-sample si tiene operaciones suficientes)."))
for n_ in veredicto["notas"]:
    st.caption("• " + n_)
st.caption("Estimación estadística (simulación Monte Carlo con una probabilidad de acierto incierta, según las operaciones "
           "observadas). Supone que el futuro se parece al pasado y que las operaciones son independientes. No es una "
           "garantía: empezá siempre en demo.")

st.write("")
with st.expander("Ver tabla completa de resultados"):
    html(vis.tabla_df(t[COLS_TABLA], dec=2, nombre_indice="Tramo"))
    st.caption("In-sample y out-of-sample se muestran siempre aparte. Si ajustás parámetros mirando el "
               "out-of-sample, deja de ser out-of-sample.")
if len(res):
    with st.expander("Ver operaciones"):
        _d = 5 if float(tr["entrada"].abs().median()) < 10 else 2      # forex: 5 decimales; oro e índices: 2
        _trv = tr if cfg_usada.salida_modo == "senal" else tr.drop(columns=["motivo"], errors="ignore")
        if not getattr(cfg_usada, "be_activo", False):
            _trv = _trv.drop(columns=["be"], errors="ignore")
        html(vis.tabla_df(_trv.drop(columns=["i", "salida"]), decs={c: _d for c in ("entrada", "sl", "tp", "dist")},
                          nombre_indice="n.º"))
        st.download_button("Descargar operaciones (CSV)", _trv.to_csv(index=False).encode("utf-8"),
                           "operaciones.csv", "text/csv")

_entrada_txt = ("- Con pullback: tras el cruce se deja una orden límite en el nivel de retroceso elegido y la operación se "
                "abre cuando el precio lo toca (no al cierre del cruce ni de la vela que llega). Caduca a las N velas o si "
                "aparece el cruce contrario; fills exactos en SL/TP, sin slippage ni gaps.\n"
                if cfg_usada.pb_efectivo() else
                "- Entrada al cierre de la vela del cruce; fills exactos en SL/TP, sin slippage ni gaps.\n")
with st.expander("Supuestos y limitaciones"):
    st.markdown(
        _entrada_txt +
        "- Velas OHLC, no ticks: si una vela toca SL y TP, se cuenta SL y como ambigua.\n"
        "- El spread es el de cierre de cada vela; en velas viejas suele venir en 0.\n"
        "- Una cuenta demo puede diferir en spread y ejecución. El Strategy Tester de MT5 con "
        "ticks reales es la validación final.\n"
        "- En índices hay gaps de apertura y pausas diarias que el backtest no modela.\n"
        "- Resultados pasados no garantizan resultados futuros.")

# ------------------------------------------------------------- ruptura: rango de apertura
if getattr(cfg_usada, "ruptura", None) is not None and r["P"].rup is not None:
    _P_r = r["P"]
    _n_r, _co_r = len(_P_r.c), int(r["corte"])
    _ramos = [("Todo", 0, _n_r), ("In-sample", 0, _co_r), ("Out-of-sample", _co_r, _n_r)]
    _rp = cfg_usada.ruptura
    st.write("")
    html(vis.titulo_seccion("Rango de apertura",
                            f"Rango {rup_mod.hhmm(_rp.apertura_min)} a {rup_mod.hhmm(_rp.apertura_min + _rp.rango_min)} de {rup_mod.BOLSAS[_rp.bolsa]['nombre']} · "
                            f"última entrada {rup_mod.hhmm(_rp.ultima_min)} · cierre forzado {rup_mod.hhmm(_rp.cierre_min)} (hora de {rup_mod.BOLSAS[_rp.bolsa]['corto']}) · "
                            f"{_rp.entradas_dia} entrada{'s' if _rp.entradas_dia > 1 else ''} por día"))
    _emb = {nom_: rup_mod.embudo(_P_r, tr, _P_r.cruces, lo_, hi_) for nom_, lo_, hi_ in _ramos}
    _est = {nom_: rup_mod.estadisticas(_P_r, tr, lo_, hi_) for nom_, lo_, hi_ in _ramos}
    _k = st.columns(3)
    for _col, (nom_, _, _) in zip(_k, _ramos):
        with _col:
            _e = _emb[nom_]
            html(vis.kpi(f"Días operados · {nom_}", f"{_e['operados']} de {_e['validos']}",
                         f"{_e['dias']} días de mercado · {_e['sin_vela']} sin vela de apertura · {_est[nom_]['n']} operaciones",
                         vis.AZUL, 120))
    _FILAS = [("Días de mercado con datos", "dias"), ("Descartados: falta una vela del rango", "sin_vela"),
              ("Con rango válido", "validos"), ("Descartados por tamaño del rango", "tamano"),
              ("Descartados: sin historial para el filtro de tamaño", "historial"),
              ("Sin ninguna ruptura en el horario", "sin_ruptura"), ("Rupturas solo fuera del horario de entrada", "fuera_horario"),
              ("Rupturas rechazadas por los filtros", "filtros"), ("Rupturas rechazadas por noticias", "noticias"),
              ("Pasaron los filtros pero no se tomaron (cuenta, posición abierta, entradas del día)", "otros"),
              ("Días con operación", "operados")]
    st.dataframe(pd.DataFrame({nom_: [int(_emb[nom_][k_]) for _, k_ in _FILAS] for nom_, _, _ in _ramos},
                              index=[t_ for t_, _ in _FILAS]), use_container_width=True)
    st.caption("Cada día cae en una sola fila. Los días con rango válido se reparten entre descartados por tamaño o historial, sin ruptura, "
               "fuera de horario, rechazados por filtros o noticias, no tomados y operados.")
    _SAL = {"tp": "Rupturas que llegaron al TP", "sl": "Falsas rupturas (SL)", "hora": "Cierres por hora", "be": "Breakeven",
            "tiempo": "Cierre por tiempo", "parcial": "Cierre parcial total", "parc_sl": "SL después del parcial", "finde": "Fin de semana",
            "noticia": "Noticias"}
    _mot = [m_ for m_ in _SAL if any(m_ in _est[n_]["salidas"] for n_, _, _ in _ramos)] + \
           sorted({m_ for n_, _, _ in _ramos for m_ in _est[n_]["salidas"]} - set(_SAL))
    if _mot:
        _fs = {}
        for m_ in _mot:
            _fs[_SAL.get(m_, m_)] = [(f"{_est[n_]['salidas'][m_]['n']} · {vis.n(_est[n_]['salidas'][m_]['R_medio'], 2, True)} R"
                                      if m_ in _est[n_]["salidas"] else "0") for n_, _, _ in _ramos]
        st.dataframe(pd.DataFrame(_fs, index=[n_ for n_, _, _ in _ramos]).T, use_container_width=True)
        st.caption("Cada celda: cantidad de operaciones · R medio de esas operaciones.")
        _ls = {"Largos": [], "Cortos": []}
        for n_, _, _ in _ramos:
            for lado_, nom_l in (("largos", "Largos"), ("cortos", "Cortos")):
                _x = _est[n_]["lados"].get(lado_)
                _ls[nom_l].append(f"{_x['n']} op. · {vis.n(_x['ganadoras_%'], 1)} % ganadoras · {vis.n(_x['R_total'], 1, True)} R" if _x else "0 op.")
        st.dataframe(pd.DataFrame(_ls, index=[n_ for n_, _, _ in _ramos]).T, use_container_width=True)
        _tm = {}
        for nom_t in ("ganadoras", "perdedoras"):
            _tm[f"Rango medio en {nom_t}"] = []
            for n_, _, _ in _ramos:
                _x = _est[n_]["tam"].get(nom_t, {"n": 0, "rango_medio": float("nan"), "ratio_medio": float("nan")})
                _tm[f"Rango medio en {nom_t}"].append(
                    "sin operaciones" if not _x["n"] else f"{vis.n(_x['rango_medio'], 2)} ({_x['n']} op.)"
                    + (f" · {vis.n(_x['ratio_medio'], 2)}× el promedio" if _x["ratio_medio"] == _x["ratio_medio"] else ""))
        st.dataframe(pd.DataFrame(_tm, index=[n_ for n_, _, _ in _ramos]).T, use_container_width=True)
        st.caption("Rango medio en unidades de precio del símbolo. «× el promedio» aparece cuando hay historial para compararlo (filtro de tamaño activo "
                   "o suficientes días anteriores).")
    if _est["Out-of-sample"]["n"] < 30:
        st.warning(f"En el tramo out-of-sample hay solo {_est['Out-of-sample']['n']} operaciones: los porcentajes de ese tramo son una muestra débil.")
    st.caption("La comparación contra el azar no se calcula en la ruptura (las señales dependen del horario, no hay un «azar» comparable): "
               "mirá la ablación y el tramo out-of-sample.")

# ------------------------------------------------------------- toma de liquidez
if getattr(cfg_usada, "liquidez", None) is not None and r["P"].liq is not None:
    _P_l = r["P"]
    _n_l, _co_l = len(_P_l.c), int(r["corte"])
    _ramos_l = [("Todo", 0, _n_l), ("In-sample", 0, _co_l), ("Out-of-sample", _co_l, _n_l)]
    _lq = cfg_usada.liquidez
    st.write("")
    html(vis.titulo_seccion("Toma de liquidez",
                            f"Apertura {liq_mod.hhmm(_lq.liq_apertura)} ({_lq.liq_tz}) · niveles: {_lq.liq_niveles.replace('_', ' ')} · ventana {_lq.liq_ventana_min} min · "
                            f"barrida {vis.n(_lq.liq_barrida_min_atr, 2)} a {vis.n(_lq.liq_barrida_max_atr, 2)} ATR · cierre forzado {liq_mod.hhmm(_lq.liq_cierre_forzado)} · "
                            f"{_lq.liq_max_ops_dia} operación(es) por día"))
    _emb_l = {nom_: liq_mod.embudo(_P_l, tr, _P_l.cruces, lo_, hi_) for nom_, lo_, hi_ in _ramos_l}
    _est_l = {nom_: liq_mod.estadisticas(_P_l, tr, lo_, hi_) for nom_, lo_, hi_ in _ramos_l}
    _k = st.columns(3)
    for _col, (nom_, _, _) in zip(_k, _ramos_l):
        with _col:
            _e = _emb_l[nom_]
            html(vis.kpi(f"Barridas válidas · {nom_}", f"{_e['tomadas']} tomadas de {_e['validas']}",
                         f"{_e['dias']} días de mercado · {_e['validos']} evaluados · {_e['sin_apertura'] + _e['sin_historial'] + _e['sin_previo']} saltados · "
                         f"{_est_l[nom_]['ambiguas']} ambiguas", vis.AZUL, 120))
    _FILAS_L = [("Días de mercado con datos", "dias"), ("Saltados: falta la vela de apertura (feriado, hueco)", "sin_apertura"),
                ("Saltados: sin historia para el ATR diario", "sin_historial"), ("Saltados: sin rango previo / día anterior completo", "sin_previo"),
                ("Días evaluados", "validos"), ("Niveles descartados por tamaño del rango", "tamano"),
                ("Barridas demasiado largas (era una ruptura)", "larga"), ("Sin volver a cerrar adentro a tiempo", "sin_retorno"),
                ("Volvió pero sin llegar a la barrida mínima", "corta"), ("Confirmadas fuera del horario", "hora"),
                ("Barridas válidas", "validas"), ("Descartadas por RR insuficiente", "rr"), ("Operaciones tomadas", "tomadas")]
    st.dataframe(pd.DataFrame({nom_: [int(_emb_l[nom_][k_]) for _, k_ in _FILAS_L] for nom_, _, _ in _ramos_l},
                              index=[t_ for t_, _ in _FILAS_L]), use_container_width=True)
    st.caption("Los días incompletos (feriados, huecos, sin historia para el ATR) se saltan y se cuentan aparte. Las etapas de barrida cuentan niveles, no días: "
               "un día puede tener más de un nivel barrido. Una vela que toca el SL y el TP a la vez cuenta como SL y queda como ambigua.")
    _SAL_L = {"tp": "Llegaron al TP", "sl": "Salieron por SL", "cierre_forzado": "Cierre forzado", "be": "Breakeven", "tiempo": "Cierre por tiempo",
              "parcial": "Cierre parcial total", "parc_sl": "SL después del parcial", "finde": "Fin de semana", "noticia": "Noticias"}
    _mot_l = [m_ for m_ in _SAL_L if any(m_ in _est_l[n_]["salidas"] for n_, _, _ in _ramos_l)] + \
             sorted({m_ for n_, _, _ in _ramos_l for m_ in _est_l[n_]["salidas"]} - set(_SAL_L))
    if _mot_l:
        _fs = {_SAL_L.get(m_, m_): [(f"{_est_l[n_]['salidas'][m_]['n']} · {vis.n(_est_l[n_]['salidas'][m_]['R_medio'], 2, True)} R"
                                     if m_ in _est_l[n_]["salidas"] else "0") for n_, _, _ in _ramos_l] for m_ in _mot_l}
        st.dataframe(pd.DataFrame(_fs, index=[n_ for n_, _, _ in _ramos_l]).T, use_container_width=True)
        st.caption("Cada celda: cantidad de operaciones · R medio de esas operaciones.")
        _ls = {}
        for _grp, _tit in (("niveles", {"rango_previo": "Nivel: rango previo", "dia_anterior": "Nivel: día anterior"}), ("lados", {"largos": "Largos", "cortos": "Cortos"})):
            for _kk, _nom in _tit.items():
                _ls[_nom] = []
                for n_, _, _ in _ramos_l:
                    _x = _est_l[n_][_grp].get(_kk)
                    _ls[_nom].append(f"{_x['n']} op. · {vis.n(_x['ganadoras_%'], 1)} % ganadoras · {vis.n(_x['R_total'], 1, True)} R" if _x else "0 op.")
        st.dataframe(pd.DataFrame(_ls, index=[n_ for n_, _, _ in _ramos_l]).T, use_container_width=True)
    if _est_l["Out-of-sample"]["n"] < 30:
        st.warning(f"En el tramo out-of-sample hay solo {_est_l['Out-of-sample']['n']} operaciones: los porcentajes de ese tramo son una muestra débil.")
    st.caption("La comparación contra el azar usa entradas al azar dentro de la misma ventana horaria, con el SL y el RR sacados de las operaciones reales y el mismo cierre forzado.")

# ------------------------------------------------------------- reversión a la media (sola)
_rev = estado.get("rev")
if _rev is not None and _rev[4] == activo:
    _ev_r, _cfg_r, _rv_r, _ab_r = _rev[0], _rev[1], _rev[2], _rev[3]
    st.write("")
    html(vis.titulo_seccion("Reversión a la media (sola)",
                            f"Variante {_rv_r.variante} · riesgo fijo US${vis.n(_rv_r.riesgo_usd, 0)} por operación · sin la EMA: la cartera se simula en la fase siguiente"))
    _tab = _ev_r["tabla"]
    _cols = st.columns(len(_tab))
    for _col, (_nom_t, _f) in zip(_cols, _tab.iterrows()):
        with _col:
            html(vis.kpi(f"Expectativa · {_nom_t}", vis.n(_f["exp_R"], 2, True) + " R",
                         f"{vis.n(_f['resueltas'], 0)} operaciones · {vis.n(_f['WR_resultado'], 1)} % ganadoras · {vis.n(_f['R_total'], 1, True)} R · caída máx. {vis.n(_f['maxDD_R'], 1)} R",
                         vis.AZUL, 165))
    if len(_ev_r["trades"]):
        _rr_med = rev_mod.rr_equilibrio(_ev_r["trades"])
        _lt = _ev_r["trades"]["lotes"]
        st.caption(f"R:R medio observado {vis.n(_rr_med, 2)} (el TP cambia en cada operación) · lote medio {vis.n(float(_lt.mean()), 2)} "
                   f"(entre {vis.n(float(_lt.min()), 2)} y {vis.n(float(_lt.max()), 2)}) · {vis.n(_ev_r['senales_crudas'], 0)} señales crudas.")
    _desc_r = _ev_r["descartes"]
    if _desc_r:
        st.caption("Señales descartadas: " + " · ".join(f"{k} {v}" for k, v in sorted(_desc_r.items())) + ".")
    for _av in _ev_r["avisos"]:
        st.warning(_av)
    if len(_ev_r["por_anio"]):
        st.dataframe(_ev_r["por_anio"].rename(columns={"operaciones": "Operaciones", "WR_resultado": "% ganadoras", "R_total": "R total"}),
                     use_container_width=True)
        with st.expander("Ver resultado por mes (R)"):
            st.dataframe(_ev_r["por_mes"].rename("R").to_frame().rename_axis("Mes").astype(float).round(2), use_container_width=True)
    with st.expander("Ver la ablación de la reversión"):
        st.dataframe(_ab_r.round(2), use_container_width=True)
        st.caption("Parte de la señal sola y suma, una por una, las piezas activas. Si una pieza no mejora la expectativa, sobra.")
    if _ev_r["prueba"]:
        st.caption(f"Prueba n.º {_ev_r['prueba']} de la sesión: cada combinación que probás suma una oportunidad de encontrar un resultado bueno por azar. "
                   "Mirá siempre la verificación, no solo el ajuste.")

# ------------------------------------------------------------- descarga para IA
estado.paquete_ia = (r, cfg_usada, act_res, pdin, veredicto, relato,
                     {"media": MEDIA, "fuente": fuente, "tf": tf_txt, "regla": regla, "oos": oos, "azar_n": int(azar_n),
                      "hora_corregida": hora_corr_txt, "salto_huso_detectado": salto_txt, "velas_excluidas": excluidas_txt,
                      "valor_por_unidad_forzado": float(vpu_forzado) if vpu_forzar else None},
                     float(globals().get("_obj_pct", 5.0)))
_boton_descarga()
