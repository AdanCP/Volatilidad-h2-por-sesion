"""Portada de ACPTester: panel de marca a la izquierda y los módulos en tarjetas de dos columnas. Sin barra lateral.

Se dibuja como una sola pieza HTML de tamaño fijo (components.html) para que el panel y las tarjetas midan siempre lo mismo.
Al tocar una tarjeta se "hace clic" en el enlace de esa página dentro del menú oculto de Streamlit, así se navega sin recargar
y no se pierde lo que haya cargado en los backtesters. Los dibujos son miniaturas ilustrativas, no datos reales."""
from datetime import date

import numpy as np
import streamlit as st
import streamlit.components.v1 as components

import sessions as ses
import ui_estilo as ui

ALTO = 700      # alto del panel y del bloque de tarjetas (px): tres filas de tarjetas (5 módulos en dos columnas)
PANEL = 27      # ancho del panel violeta, en % del ancho total
MARCO = 16      # aire arriba y abajo dentro del iframe, para las sombras
_HORAS = [.12, .14, .2, .34, .3, .22, .16, .4, .7, .62, .5, .46, .52, .86, 1, .9, .74, .6, .42, .3, .2, .14, .1, .1]


def _logo(c1: str, c2: str, s: int = 64) -> str:
    return (f'<svg width="{s}" height="{s}" viewBox="0 0 28 28">'
            f'<rect x="3" y="9" width="6" height="12" rx="1.5" fill="{c1}"/><line x1="6" y1="4" x2="6" y2="25" stroke="{c1}" stroke-width="2"/>'
            f'<rect x="11" y="5" width="6" height="14" rx="1.5" fill="{c2}"/><line x1="14" y1="2" x2="14" y2="24" stroke="{c2}" stroke-width="2"/>'
            f'<rect x="19" y="11" width="6" height="11" rx="1.5" fill="{c1}"/><line x1="22" y1="6" x2="22" y2="26" stroke="{c1}" stroke-width="2"/></svg>')


def _horas(w: int, h: int, base: str, fuerte: str) -> str:
    bw = w / 24
    r = "".join(f'<rect x="{i * bw + 1:.1f}" y="{h - x * (h - 2):.1f}" width="{bw - 2:.1f}" height="{x * (h - 2):.1f}" rx="1.5" '
                f'fill="{fuerte if 13 <= i <= 16 else base}"/>' for i, x in enumerate(_HORAS))
    return f'<svg width="100%" viewBox="0 0 {w} {h}">{r}</svg>'


def _curva(seed: int, w: int, h: int, color: str, deriva: float = .9, vol: float = 2.2) -> str:
    y = np.cumsum(np.random.default_rng(seed).normal(deriva, vol, 80))
    lo, hi = y.min(), y.max()
    pts = " L".join(f"{i * w / 79:.1f},{h - 4 - (v - lo) / (hi - lo) * (h - 8):.1f}" for i, v in enumerate(y))
    return f'<svg width="100%" viewBox="0 0 {w} {h}"><path d="M{pts}" fill="none" stroke="{color}" stroke-width="2.2" stroke-linejoin="round"/></svg>'


def _media(x: np.ndarray, k: int, exp: bool) -> np.ndarray:
    if exp:
        a, o = 2 / (k + 1), [x[0]]
        for v in x[1:]:
            o.append(a * v + (1 - a) * o[-1])
        return np.array(o)
    return np.array([x[max(0, i - k + 1):i + 1].mean() for i in range(len(x))])


def _cruce(tipo: str, w: int, h: int, p: dict) -> str:
    """Miniatura de un cruce real: EMA = dos medias exponenciales (3 y 13) que se cruzan; SMA = precio que cruza una media simple (10).
    Los datos son un precio de ejemplo (baja, gira y sube); el círculo marca el punto exacto del cruce."""
    n = 70
    rng = np.random.default_rng(11 if tipo == "ema" else 4)
    if tipo == "ema":
        base = np.r_[np.linspace(0, -22, 26), np.linspace(-22, -4, 10), np.linspace(-4, 26, 34)]
        precio = base + np.cumsum(rng.normal(0, 1.5, n)) * .5
        rap, lenta = _media(precio, 3, True), _media(precio, 13, True)
        capas = [(precio, p["EJE"], 1.4, .7), (lenta, p["ROSA"], 2.4, 1), (rap, p["INDIGO"], 2.4, 1)]
        a, b, col, desde = rap, lenta, p["INDIGO"], 1
    else:
        base = np.r_[np.linspace(0, -12, 24), np.linspace(-12, -2, 10), np.linspace(-2, 24, 36)]
        precio = base + np.cumsum(rng.normal(0, 2.2, n)) * .6
        media = _media(precio, 10, False)
        capas = [(precio, p["EJE"], 1.6, .9), (media, p["ROSA"], 2.6, 1)]
        a, b, col, desde = precio, media, p["ROSA"], 10
    todo = np.concatenate([c[0] for c in capas])
    lo, hi = todo.min(), todo.max()
    X = lambda i: 4 + i * (w - 8) / (n - 1)
    Y = lambda v: 6 + (1 - (v - lo) / (hi - lo)) * (h - 12)
    d = a - b
    ups = [i for i in range(desde, n) if d[i - 1] < 0 <= d[i]]
    k = min(ups, key=lambda i: abs(i - 33))                     # el cruce alcista más cercano al centro
    t = -d[k - 1] / (d[k] - d[k - 1])
    cx, cy = X(k - 1) + t * (X(k) - X(k - 1)), Y(b[k - 1] + t * (b[k] - b[k - 1]))
    trazos = "".join(
        f'<path d="M' + " L".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(s)) +
        f'" fill="none" stroke="{c}" stroke-width="{g}" stroke-linejoin="round" stroke-linecap="round" opacity="{o}"/>' for s, c, g, o in capas)
    marca = (f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="7" fill="none" stroke="{col}" stroke-width="1.6" opacity=".35"/>'
             f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3.6" fill="{p["CARD"]}" stroke="{col}" stroke-width="2"/>')
    return f'<svg width="100%" viewBox="0 0 {w} {h}">{trazos}{marca}</svg>'


def _codigo(w: int, h: int, color: str) -> str:
    lin = "".join(f'<rect y="{8 + i * 14}" width="{a}" height="6" rx="3" fill="{color}" opacity="{o}"/>'
                  for i, (a, o) in enumerate([(120, .95), (170, .45), (95, .45), (150, .45)]))
    return f'<svg width="100%" viewBox="0 0 {w} {h}">{lin}</svg>'


def _ruptura(w: int, h: int, p: dict) -> str:
    """Caja del rango de apertura, velas que lo rompen hacia arriba y la línea de cierre por hora."""
    ind, ros, pis, sua = p["INDIGO"], p["ROSA"], p["PISTA"], p["SUAVE"]
    caja = (f'<rect x="70" y="26" width="86" height="26" rx="3" fill="{pis}" opacity=".95"/>'
            f'<line x1="70" y1="26" x2="156" y2="26" stroke="{sua}" stroke-width="1.2" stroke-dasharray="3 3"/>'
            f'<line x1="70" y1="52" x2="156" y2="52" stroke="{sua}" stroke-width="1.2" stroke-dasharray="3 3"/>')
    velas = ""
    for x, top, bot, col in [(22, 36, 48, sua), (40, 32, 44, sua), (58, 34, 46, sua), (82, 30, 46, sua), (100, 33, 48, sua), (118, 28, 44, sua),
                             (136, 31, 47, sua), (172, 14, 30, ind), (190, 6, 22, ind), (208, 2, 16, ind)]:
        velas += (f'<line x1="{x}" y1="{top - 4}" x2="{x}" y2="{bot + 4}" stroke="{col}" stroke-width="1.4"/>'
                  f'<rect x="{x - 4}" y="{top}" width="8" height="{bot - top}" rx="1.5" fill="{col}"/>')
    flecha = (f'<path d="M226 22 L262 8" stroke="{ind}" stroke-width="2.4" fill="none" stroke-linecap="round"/>'
              f'<path d="M252 7 L263 7.5 L259 17.5" stroke="{ind}" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
    hora = f'<line x1="262" y1="0" x2="262" y2="{h}" stroke="{ros}" stroke-width="1.4" stroke-dasharray="2 3"/>'
    return f'<svg width="100%" viewBox="0 0 {w} {h}">{caja}{velas}{flecha}{hora}</svg>'


def _liquidez(w: int, h: int, p: dict) -> str:
    """Rango previo (dos líneas punteadas), flecha que baja y barre el mínimo (pasa por debajo de la línea inferior) y flecha que sube: la reversión."""
    ind, ros, sua = p["INDIGO"], p["ROSA"], p["SUAVE"]
    niv = (f'<line x1="14" y1="12" x2="268" y2="12" stroke="{sua}" stroke-width="1.2" stroke-dasharray="3 3"/>'
           f'<line x1="14" y1="42" x2="268" y2="42" stroke="{sua}" stroke-width="1.2" stroke-dasharray="3 3"/>')
    velas = ""
    for x, top, bot in [(24, 20, 34), (42, 18, 32), (60, 22, 36), (78, 19, 33), (96, 21, 35), (114, 18, 31)]:
        velas += (f'<line x1="{x}" y1="{top - 3}" x2="{x}" y2="{bot + 3}" stroke="{sua}" stroke-width="1.4"/>'
                  f'<rect x="{x - 4}" y="{top}" width="8" height="{bot - top}" rx="1.5" fill="{sua}"/>')
    baja = (f'<path d="M134 22 L186 58" stroke="{ros}" stroke-width="2.4" fill="none" stroke-linecap="round"/>'
            f'<path d="M176 57 L187 59 L184 48" stroke="{ros}" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
    sube = (f'<path d="M192 58 L262 10" stroke="{ind}" stroke-width="2.4" fill="none" stroke-linecap="round"/>'
            f'<path d="M251 9 L263 8.5 L258 20" stroke="{ind}" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
    return f'<svg width="100%" viewBox="0 0 {w} {h}">{niv}{velas}{baja}{sube}</svg>'


def _reversion_diaria(w: int, h: int, p: dict) -> str:
    """Tendencia alcista (media diaria punteada que sube), tres cierres diarios bajistas seguidos y una flecha que sube: el rebote a la media."""
    ind, ros, sua = p["INDIGO"], p["ROSA"], p["SUAVE"]
    media = f'<path d="M14 54 L268 20" stroke="{sua}" stroke-width="1.2" stroke-dasharray="3 3" fill="none"/>'
    velas = ""
    for x, top, bot, col in [(24, 44, 54, sua), (44, 40, 50, sua), (64, 36, 47, sua), (84, 30, 40, sua),
                             (104, 26, 37, ros), (124, 31, 42, ros), (144, 37, 48, ros)]:
        velas += (f'<line x1="{x}" y1="{top - 3}" x2="{x}" y2="{bot + 3}" stroke="{col}" stroke-width="1.4"/>'
                  f'<rect x="{x - 4}" y="{top}" width="8" height="{bot - top}" rx="1.5" fill="{col}"/>')
    sube = (f'<path d="M168 50 L258 14" stroke="{ind}" stroke-width="2.4" fill="none" stroke-linecap="round"/>'
            f'<path d="M247 11 L259 13.5 L252 24" stroke="{ind}" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
    return f'<svg width="100%" viewBox="0 0 {w} {h}">{media}{velas}{sube}</svg>'


def html(p: dict, ruta: dict, oscuro: bool) -> str:
    """Devuelve el HTML completo de la portada. `p` es la paleta (ui.TEMAS[...]); `ruta` mapea clave -> url_path."""
    W, H = 300, 64
    mods = [
        ("sesiones", "Sesiones XAU/USD", "Volatilidad del oro por sesión y por hora", _horas(W, H, p["PISTA"], p["INDIGO"])),
        ("ema", "Backtester EMA", "Cruce de dos medias exponenciales", _cruce("ema", W, 72, p)),
        ("sma", "Backtester SMA", "Precio contra una media simple o cruce de dos", _cruce("sma", W, 72, p)),
        ("ruptura", "Backtester Ruptura", "Ruptura del rango de apertura de Nueva York", _ruptura(W, H, p)),
        ("liquidez", "Backtester Liquidez", "Barrida de un nivel y vuelta adentro", _liquidez(W, H, p)),
        ("reversion_diaria", "Backtester Reversión diaria", "Rebote de corto plazo dentro de la tendencia", _reversion_diaria(W, H, p)),
    ]
    tarjetas = ""
    for k, titulo, desc, img in mods:
        if k in ruta:
            tarjetas += (f'<a class="cd" href="#" data-ir="{ruta[k]}"><span class="b">{titulo}</span><span class="d">{desc}</span>'
                         f'<small>Abrir ›</small><div class="th">{img}</div></a>')
        else:
            tarjetas += (f'<div class="cd fijo"><span class="b">{titulo}</span><span class="d">{desc}</span>'
                         f'<small class="mut">Se genera desde un backtester</small><div class="th">{img}</div></div>')
    logo = _logo(p["SIDETXT"], p["VIOLETA"] if oscuro else p["ORQ"])
    sombra_panel = "" if oscuro else f"box-shadow:0 4px 14px {p['GLOW']};"   # sombra suave solo de día
    css = f"""*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{background:transparent;}}
body{{font-family:"Source Sans","Source Sans Pro","Source Sans 3","Segoe UI",system-ui,sans-serif;color:{p['TEXTO']};padding:{MARCO}px 0;}}
.w{{display:grid;grid-template-columns:{PANEL}% 1fr;gap:28px;height:{ALTO}px;}}
.pn{{background:{p['SIDE']};border-radius:22px;color:{p['SIDETXT']};display:flex;flex-direction:column;justify-content:center;
  padding:0 6%;{sombra_panel}}}
.pn h1{{font-size:38px;font-weight:800;letter-spacing:-.03em;margin-top:14px;line-height:1.05;}}
.g{{display:grid;grid-template-columns:1fr 1fr;grid-template-rows:repeat({-(-len(mods) // 2)},1fr);gap:28px;}}
.cd{{background:{p['CARD']};border-radius:18px;padding:26px 28px 22px;box-shadow:0 6px 22px {p['SHADOW']};display:flex;flex-direction:column;
  text-decoration:none;color:inherit;min-height:0;transition:transform .15s,box-shadow .15s;}}
a.cd{{cursor:pointer;}}a.cd:hover{{transform:translateY(-3px);box-shadow:0 12px 28px {p['SHADOW']};}}
.b{{font-size:21px;font-weight:700;letter-spacing:-.01em;display:block;}}
.d{{font-size:15px;color:{p['SUAVE']};display:block;margin-top:4px;line-height:1.35;}}
small{{display:block;font-size:15px;color:{p['INDIGO']};margin-top:12px;font-weight:700;}}small.mut{{color:{p['SUAVE']};font-weight:500;opacity:.85;}}
.th{{margin-top:auto;}}
@media (max-width:900px){{.w{{grid-template-columns:1fr;height:auto}}.pn{{height:160px}}.g{{grid-template-columns:1fr}}.cd{{min-height:240px}}}}"""
    js = """
(function(){
  var P = window.parent, D = null;
  try { D = P.document; } catch(e) {}
  if (D) {   // misma tipografía que el resto de la app: se copian las fuentes de la página
    try {
      var css = [];
      for (var i = 0; i < D.styleSheets.length; i++) {
        try { var rs = D.styleSheets[i].cssRules; for (var j = 0; j < rs.length; j++) { if (rs[j].type === 5) css.push(rs[j].cssText); } } catch(e) {}
      }
      var st = document.createElement("style"); st.textContent = css.join("\\n"); document.head.appendChild(st);
    } catch(e) {}
  }
  document.querySelectorAll("a[data-ir]").forEach(function(a){
    a.addEventListener("click", function(ev){
      ev.preventDefault();
      var ruta = a.getAttribute("data-ir");
      if (D) {
        var enl = Array.prototype.slice.call(D.querySelectorAll('[data-testid="stSidebarNav"] a, nav a')).filter(function(x){
          var h = (x.getAttribute("href") || "").replace(/\\/+$/, ""); return h.endsWith("/" + ruta) || h === ruta; })[0];
        if (enl) { enl.click(); return; }
        P.location.href = P.location.pathname.replace(/[^\\/]*$/, "") + ruta + P.location.search;
      }
    });
  });
})();"""
    return f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head><body><div class="w"><div class="pn">{logo}<h1>ACPTester</h1></div><div class="g">{tarjetas}</div></div><script>{js}</script></body></html>'


_CSS = """<style>
[data-testid="stSidebar"],[data-testid="stSidebarCollapsedControl"],[data-testid="collapsedControl"],[data-testid="stExpandSidebarButton"]{display:none !important;}
[data-testid="stMain"] :is(.block-container,[data-testid="stMainBlockContainer"]){max-width:1280px;padding-top:0 !important;padding-bottom:0 !important;margin-top:-3rem !important;}
</style>"""


_CSS_AVISO = """<style>
.st-key-aviso_horario{background:linear-gradient(100deg,#e0162b,#b10f25);border:2px solid rgba(255,255,255,.35);border-radius:16px;
  padding:18px 24px 14px;margin:2.9rem 0 14px;box-shadow:0 10px 28px -6px rgba(200,20,40,.55);gap:.4rem !important;}
.st-key-aviso_horario .av{display:flex;align-items:center;gap:18px;color:#fff;}
.st-key-aviso_horario .av .ic{font-size:42px;line-height:1;}
.st-key-aviso_horario .av .t{font-size:1.7rem;font-weight:800;letter-spacing:-.01em;line-height:1.15;color:#fff;}
.st-key-aviso_horario .av .s{font-size:.95rem;opacity:.92;margin-top:4px;color:#fff;}
.st-key-aviso_horario [data-testid="stButton"]{display:flex;justify-content:flex-end;}
.st-key-aviso_horario button{background:rgba(255,255,255,.16) !important;border:1px solid rgba(255,255,255,.55) !important;color:#fff !important;min-height:0;padding:2px 14px;}
.st-key-aviso_horario button p{color:#fff !important;font-size:.85rem;}
</style>"""


def _aviso() -> None:
    """Cartel rojo por cambio de horario de Londres / NY (fechas fijas de cada año, ver sessions.aviso_cambio_horario). Se puede
    ocultar durante la sesion."""
    hoy = date.today()
    try:        # para probarlo: agregar a la direccion ?aviso=2027-03-10 (simula esa fecha; sin eso usa la de hoy)
        hoy = date.fromisoformat(str(st.query_params.get("aviso", "")))
    except ValueError:
        pass
    av = ses.aviso_cambio_horario(hoy)
    if not av or st.session_state.get("aviso_oculto") == av[0]:
        return
    st.markdown(_CSS_AVISO, unsafe_allow_html=True)
    with st.container(key="aviso_horario"):
        st.markdown(f'<div class="av"><div class="ic">⚠️</div><div><div class="t">{av[0]}</div><div class="s">{av[1]}</div></div></div>',
                    unsafe_allow_html=True)
        if st.button("Ocultar aviso", key="aviso_ocultar"):
            st.session_state["aviso_oculto"] = av[0]
            st.rerun()


def render(rutas: dict) -> None:
    p = ui.TEMAS[ui.TEMA]
    st.markdown(_CSS.replace("@ALTO@", str(ALTO + 2 * MARCO)), unsafe_allow_html=True)
    _aviso()
    components.html(html(p, rutas, ui.TEMA == "oscuro"), height=ALTO + 2 * MARCO)
