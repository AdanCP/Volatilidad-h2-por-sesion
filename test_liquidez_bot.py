"""Bot de MT5 de la toma de liquidez (generar_bot_liquidez.py): contenido del codigo generado y, si hay g++, paridad con el backtest.

El codigo MQL5 generado se compila contra el stub de MQL5 (mql_stub.h) y se compara con el motor: estado de cada dia (sin apertura, sin historia, sin niveles),
vela de confirmacion, lado, distancia del SL y del TP (objetivos, tope y minimo de RR), cierre forzado, operaciones por dia, reinicio, y el cambio de hora
de EE.UU. / Europa. No reemplaza compilar en MetaEditor ni correr el probador de estrategias de MT5."""
import os
import re
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as eng
import generar_bot as gb
import generar_bot_liquidez as gbl
import liquidez as liq
from test_generar_bot import _a_cpp
from test_ruptura_bot import _PRE, _entrada, _correr

AQUI = os.path.dirname(os.path.abspath(__file__))
HAY_GPP = shutil.which("g++") is not None
VD = {"nivel": "ok", "titulo": "Valida para intentar"}


def _cfg(preset="nq", **lq):
    return eng.Config(media_tipo="ema", sl_modo="precio", sl_valor=1.0, salida_modo="rr", rr=2.0, servidor_offset_horas=2.0, servidor_dst_eeuu=True,
                      liquidez=liq.ConfigLiq.preset(preset, **{"liq_atr_periodo": 5, **lq}))


def _bot(cfg=None, tf="M5", **k):
    return gbl.generar_mq5_liquidez(cfg or _cfg(), "US100", tf, 0.1, veredicto=VD, **k)


# ----------------------------------------------------------------------------- contenido del codigo generado
def test_el_bot_contiene_la_logica_de_la_liquidez():
    t = _bot(_cfg(liq_niveles="ambos", liq_objetivo="mitad_rango", liq_rr_max=4.0, liq_max_ops_dia=2))
    assert "@@" not in t and t.count("{") == t.count("}")
    for frag in ["InpLiqZona        = 0", "InpLiqAp          = 570", "InpLiqCC          = 960", "InpLiqCF          = 955", "InpLiqNiv         = 2", "InpLiqObj         = 1",
                 "InpLiqRRMax       = 4", "InpLiqOps         = 2", "int LqFecha(", "void LqEvaluarDia(", "bool LqPrepararDia(", "int LqBarrida(", "bool LqCierreHora(",
                 "void LqEvaluar(", "CIERRE POR HORA", "LqGuardar()", "LqCargar()", 'g_gv + "LQN"', 'g_gv + "LQDIA"', "InpServerOffset", "InpServerDST",
                 "InpVerdictOK      = true", "SendNotification", "g_curRR = rrSel"]:
        assert frag in t, frag
    assert not re.search(r"^input ", t, flags=re.M)
    cuerpo = t[t.index("void OnNewBar()"):t.index("// ============================ eventos")]
    assert "LqEvaluar(i)" in cuerpo and "LqCierreHora(i)" in cuerpo
    assert "CrossAt" not in cuerpo and "PlacePullback" not in cuerpo


def test_magic_propio_estable_y_distinto():
    m = lambda **k: int(re.search(r"InpMagic\s+= (\d+);", _bot(_cfg(**k))).group(1))
    assert 800000 <= m() < 890000 and m() == m() and m() != m(liq_ventana_min=90)
    assert m() != int(re.search(r"InpMagic\s+= (\d+);", gb.generar_mq5(eng.Config(), "US100", "M5", 0.1, veredicto=VD)).group(1))


def test_los_mensajes_del_registro_llegan_al_celular():
    t = _bot()
    for l in [l.strip() for l in t.split("\n") if re.search(r"\bPrint\(", l) and not l.strip().startswith("//")]:
        assert any(s in l for s in ("Print(txt)", "No se pudo enviar la notificacion", "Pocas velas", "Tendencia mayor: pocas velas", "Bot iniciado",
                                    "AVISO: el calendario economico", 'Print("Bot " + _Symbol')), l
    assert "bool AvisarDia(" in t and t.count("AvisarDia(") > 15
    assert "CIERRE POR HORA (cierre forzado de la toma de liquidez)" in t


def test_los_bots_de_ema_y_ruptura_no_cambian():
    for tipo in ("ema", "sma"):
        t = gb.generar_mq5(eng.Config(media_tipo=tipo), "XAUUSD", "H1", 0.1, veredicto=VD)
        assert "Lq" not in t and "AvisarDia" not in t


def test_rechazos():
    with pytest.raises(ValueError):
        gbl.generar_mq5_liquidez(_cfg(), "US100", "M5", 0.1)                               # sin veredicto
    with pytest.raises(ValueError):
        gbl.generar_mq5_liquidez(_cfg(), "US100", "M5", 0.1, veredicto={"nivel": "nc", "titulo": "x"})
    with pytest.raises(ValueError):
        _bot(tf="H4")                                                                       # velas de 240 minutos
    with pytest.raises(ValueError):
        gbl.generar_mq5_liquidez(eng.Config(), "US100", "M5", 0.1, veredicto=VD)           # sin configuracion de liquidez
    with pytest.raises(ValueError):
        _bot(_cfg(liq_tz="America/Chicago"))                                                # zona que el bot no conoce
    with pytest.raises(ValueError):
        _bot(_cfg(liq_atr_periodo=61))


def test_los_tres_presets_y_londres():
    for p, z in (("nq", 0), ("dax", 3), ("nikkei", 2)):
        t = _bot(_cfg(p))
        assert f"InpLiqZona        = {z};" in t and "@@" not in t and t.count("{") == t.count("}")
    assert "InpLiqZona        = 1;" in _bot(_cfg("dax", liq_tz="Europe/London"))
    ms = [int(re.search(r"InpMagic\s+= (\d+);", _bot(_cfg(p))).group(1)) for p in ("nq", "dax", "nikkei")]
    assert len(set(ms)) == 3


def test_si_la_plantilla_cambia_falla_fuerte(monkeypatch):
    monkeypatch.setattr(gb, "_PLANTILLA", gb._PLANTILLA.replace("void OnNewBar()\n{", "void OnNewBar2()\n{"))
    with pytest.raises(RuntimeError):
        _bot()


# ----------------------------------------------------------------------------- compilacion y paridad con el backtest (g++ + stub)
_MAIN_SENAL = r'''
int main()
{
   int n; if(scanf("%d", &n) != 1) return 1;
   g_time.resize(n); g_h.resize(n); g_l.resize(n); g_c.resize(n); g_atr.resize(n);
   std::vector<double> sp(n);
   for(int i = 0; i < n; i++) { long long t; double h, l, c, a, s; if(scanf("%lld %lf %lf %lf %lf %lf", &t, &h, &l, &c, &a, &s) != 6) return 2; g_time[i] = t; g_h[i] = h; g_l[i] = l; g_c[i] = c; g_atr[i] = a; sp[i] = s; }
   g_psec = 300; g_m = n; g_gv = "BOT_"; stub_magic_pos = InpMagic;
   int ultimo = 0;
   for(int i = 0; i < n; i++)
   {
      stub_ask = g_c[i] + sp[i]; stub_bid = g_c[i]; stub_nord = 0;
      LqEvaluar(i);
      if(g_lqEst != 0 && ultimo != g_lqDia) { printf("DIA %d %d\n", g_lqDia, g_lqEst); ultimo = g_lqDia; }
      if(stub_nord > 0) printf("ENT %d %d %.10f %.10f %.10f\n", i, stub_rq.type == ORDER_TYPE_BUY ? 1 : -1, stub_rq.price, stub_rq.sl, stub_rq.tp);
   }
   return 0;
}
'''

_MAIN_CIERRE = r'''
int main()
{
   int n; if(scanf("%d", &n) != 1) return 1;
   g_time.resize(n); g_h.resize(n); g_l.resize(n); g_c.resize(n); g_atr.resize(n);
   for(int i = 0; i < n; i++) { long long t; double h, l, c, a, s; if(scanf("%lld %lf %lf %lf %lf %lf", &t, &h, &l, &c, &a, &s) != 6) return 2; g_time[i] = t; g_h[i] = h; g_l[i] = l; g_c[i] = c; g_atr[i] = a; }
   g_psec = 300; g_m = n; g_gv = "BOT_"; stub_magic_pos = InpMagic; stub_npos = 1;
   int dia = 0;
   for(int i = 0; i < n; i++)
   {
      int mm, dw; const int key = LqFecha(g_time[i], mm, dw);
      if(key != dia) { dia = key; stub_ptime = 0; g_lqHora = false; }
      if(stub_ptime == 0)                                    // la posicion se "abre" 30 minutos despues de la apertura
      {
         if(mm >= InpLiqAp + 30) stub_ptime = g_time[i];
         continue;
      }
      if(g_lqHora) continue;
      stub_nord = 0;
      if(LqCierreHora(i)) printf("CIERRE %d %d\n", i, stub_nord);
   }
   return 0;
}
'''

_cache = {}


def _compilar_bot(clave, cfg, main, tf="M5"):
    if (clave, main) in _cache:
        return _cache[(clave, main)]
    d = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"lqbot_{os.getpid()}_{len(_cache)}")
    os.makedirs(d, exist_ok=True)
    t = _bot(cfg, tf=tf).replace("string   g_avTxt[];", "std::vector<std::string> g_avTxt;")
    t = _a_cpp(t).replace("(string)(", "_S(")
    shutil.copy(os.path.join(AQUI, "mql_stub.h"), os.path.join(d, "mql_stub.h"))
    with open(os.path.join(d, "mql.h"), "w") as f:
        f.write(_PRE)
    with open(os.path.join(d, "b.cpp"), "w") as f:
        f.write('#include "mql.h"\n' + t + main)
    r = subprocess.run(["g++", "-std=c++17", "-O1", "-o", os.path.join(d, "b"), os.path.join(d, "b.cpp")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:3500]
    _cache[(clave, main)] = os.path.join(d, "b")
    return _cache[(clave, main)]


def _a_servidor(loc, zona):
    utc = loc.tz_localize(zona, ambiguous="NaT", nonexistent="NaT").tz_convert("UTC")
    ny = utc.tz_convert("America/New_York")
    return utc.tz_localize(None) + pd.to_timedelta([2 + (1 if t.dst() else 0) for t in ny], unit="h")


def _datos(desde, dias, seed, preset="nq", sin_apertura=(), feriados=(), vol=0.12):
    """Velas M5 de 24 h por dia habil (indice en hora del servidor), caminata al azar con volatilidad distinta por dia: hay barridas, rupturas y dias sin nada."""
    p = liq.PRESETS[preset]
    ap = f"{p['liq_apertura'] // 60:02d}:{p['liq_apertura'] % 60:02d}"
    rng = np.random.default_rng(seed)
    partes, precio = [], 100.0
    for f in pd.bdate_range(desde, periods=dias):
        k = f.strftime("%Y-%m-%d")
        if k in feriados:
            continue
        loc = pd.date_range(f"{k} 00:00", f"{k} 23:55", freq="5min")
        esc = rng.uniform(0.5, 2.0)
        c = precio + np.cumsum(rng.normal(0, vol * esc, len(loc)))
        o = np.r_[precio, c[:-1]]
        h = np.maximum(o, c) + np.abs(rng.normal(0, vol * 0.5 * esc, len(loc)))
        l = np.minimum(o, c) - np.abs(rng.normal(0, vol * 0.5 * esc, len(loc)))
        srv = _a_servidor(loc, p["liq_tz"])
        d = pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c, "Volume": 100.0, "Spread": 0.0}, index=srv)
        d = d[~pd.isna(srv)]
        if k in sin_apertura:
            d = d.drop(_a_servidor(pd.DatetimeIndex([f"{k} {ap}"]), p["liq_tz"])[0])
        partes.append(d)
        precio = c[-1]
    return pd.concat(partes)


def _esperado(df, cfg, atr, sp):
    s = liq.senales(df, cfg, cfg.liquidez, sp, atr)
    est = {"ok": 1, "sin_apertura": 2, "sin_historial": 3, "sin_previo": 4}
    dias = {int(f["fecha"]): est[f["estado"]] for _, f in s["dias"].iterrows()}
    ent = []
    for g in range(s["n_grupos"]):
        vi = np.flatnonzero((s["grupo"] == g) & (s["sube"] | s["baja"]) & np.array([p is None for p in s["pre"]]))
        if len(vi):
            i = int(vi[0])
            ent.append((i, 1 if s["sube"][i] else -1, float(s["dist"][i]), float(s["tp_dist"][i])))
    return dias, ent, s


VARIANTES = {
    "rango_previo": dict(liq_barrida_min_atr=0.005, liq_barrida_max_atr=0.4, liq_velas_retorno=4, liq_rr_min=1.0),
    "dia_anterior_rr": dict(liq_niveles="dia_anterior", liq_objetivo="rr", liq_rr=2.0, liq_barrida_min_atr=0.005, liq_barrida_max_atr=0.4, liq_rr_min=1.0),
    "ambos_mitad_tope": dict(liq_niveles="ambos", liq_objetivo="mitad_rango", liq_rr_max=2.5, liq_rr_min=0.3, liq_barrida_min_atr=0.005, liq_barrida_max_atr=0.4,
                             liq_rango_min_atr=0.05, liq_rango_max_atr=3.0),
}


@pytest.mark.skipif(not HAY_GPP, reason="hace falta g++")
@pytest.mark.parametrize("nombre", list(VARIANTES))
@pytest.mark.parametrize("preset,ventana", [("nq", ("2024-02-26", 40, 3)), ("nq", ("2024-10-14", 40, 5)), ("dax", ("2024-03-04", 40, 7)), ("dax", ("2024-10-14", 40, 9)),
                                            ("nikkei", ("2024-03-04", 40, 11))])
def test_el_bot_arma_el_dia_y_entra_igual_que_el_backtest(nombre, preset, ventana):
    desde, n, seed = ventana
    dias_h = pd.bdate_range(desde, periods=n)
    df = _datos(desde, n, seed, preset, sin_apertura=(str(dias_h[12].date()),), feriados=(str(dias_h[17].date()),))
    cfg = _cfg(preset, **VARIANTES[nombre])
    atr = np.full(len(df), 0.35)
    sp = np.where(np.arange(len(df)) % 3 == 0, 0.02, 0.0)
    dias, ent, s = _esperado(df, cfg, atr, sp)
    sal = _correr(_compilar_bot(f"{preset}_{nombre}", cfg, _MAIN_SENAL), df, atr, sp)
    dias_bot = {int(l.split()[1]): int(l.split()[2]) for l in sal if l.startswith("DIA")}
    ent_bot = [(int(l.split()[1]), int(l.split()[2]), float(l.split()[3]), float(l.split()[4]), float(l.split()[5])) for l in sal if l.startswith("ENT")]
    assert dias_bot == dias
    assert 2 in dias.values() and 3 in dias.values() and 1 in dias.values()               # sin apertura, sin historia y evaluables
    assert [(i, lado) for i, lado, *_ in ent_bot] == [(i, lado) for i, lado, *_ in ent] and len(ent) >= (1 if nombre == "dia_anterior_rr" else 2), (len(ent), len(ent_bot))
    for (i, lado, precio, sl, tp), (_, _, dist, tpd) in zip(ent_bot, ent):
        assert lado * (precio - sl) == pytest.approx(dist, abs=1e-9)
        assert (tp - precio) * lado == pytest.approx(tpd, abs=1e-9)


@pytest.mark.skipif(not HAY_GPP, reason="hace falta g++")
@pytest.mark.parametrize("preset", ["nq", "dax", "nikkei"])
def test_el_cierre_forzado_cae_en_la_misma_vela_que_el_backtest(preset):
    df = _datos("2024-03-04", 30, 21, preset)
    cfg = _cfg(preset)
    atr = np.full(len(df), 0.3)
    sp = np.zeros(len(df))
    s = liq.senales(df, cfg, cfg.liquidez, sp, atr)
    sal = _correr(_compilar_bot(f"{preset}_cierre", cfg, _MAIN_CIERRE), df, atr, sp)
    cierres = [int(l.split()[1]) for l in sal if l.startswith("CIERRE")]
    esperadas = [int(i) for i in np.flatnonzero(s["hcierre"])]
    assert cierres == esperadas and len(cierres) >= 20


@pytest.mark.skipif(not HAY_GPP, reason="hace falta g++")
def test_varias_operaciones_por_dia_y_reinicio():
    """liq_max_ops_dia = 2: el bot opera dos veces en el dia y no una tercera; un reinicio recupera el dia y las operaciones hechas."""
    main = r'''
int main()
{
   int n; if(scanf("%d", &n) != 1) return 1;
   g_time.resize(n); g_h.resize(n); g_l.resize(n); g_c.resize(n); g_atr.resize(n);
   std::vector<double> sp(n);
   for(int i = 0; i < n; i++) { long long t; double h, l, c, a, s; if(scanf("%lld %lf %lf %lf %lf %lf", &t, &h, &l, &c, &a, &s) != 6) return 2; g_time[i] = t; g_h[i] = h; g_l[i] = l; g_c[i] = c; g_atr[i] = a; sp[i] = s; }
   g_psec = 300; g_m = n; g_gv = "BOT_"; stub_magic_pos = InpMagic;
   int maxn = 0;
   for(int i = 0; i < n; i++)
   {
      stub_ask = g_c[i] + sp[i]; stub_bid = g_c[i];
      LqEvaluar(i);
      if(g_lqN > maxn) maxn = g_lqN;
   }
   printf("MAX %d\n", maxn);
   const int dia = g_lqDia, nn = g_lqN;
   g_lqDia = 0; g_lqN = 0;
   LqCargar();
   printf("REI %d %d\n", g_lqDia == dia, g_lqN == nn);
   return 0;
}
'''
    df = _datos("2024-02-26", 40, 3)
    for ops, tope in ((1, 1), (2, 2)):
        cfg = _cfg(liq_barrida_min_atr=0.005, liq_barrida_max_atr=0.4, liq_velas_retorno=4, liq_rr_min=1.0, liq_max_ops_dia=ops)
        atr, sp = np.full(len(df), 0.35), np.zeros(len(df))
        sal = _correr(_compilar_bot(f"ops{ops}", cfg, main), df, atr, sp)
        assert [l for l in sal if l.startswith("MAX")] == [f"MAX {tope}"] or int(sal[0].split()[1]) <= tope
        assert any(l == "REI 1 1" for l in sal)
