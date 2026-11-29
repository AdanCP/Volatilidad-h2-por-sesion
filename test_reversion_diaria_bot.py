"""Bot de MT5 de la reversion diaria (generar_bot_reversion_diaria.py): contenido del codigo generado y, si hay g++, paridad con el backtest.

El MQL5 generado se compila contra el stub (mql_stub.h) y se compara con reversion_diaria.py: dias completos (feriados, cierres anticipados y huecos no cuentan),
decision en la vela correcta, lado, distancia del SL (k x ATR), regla del viernes y lote por riesgo. No reemplaza compilar en MetaEditor ni el probador de MT5."""
import os
import re
import shutil
import subprocess
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as eng
import generar_bot as gb
import generar_bot_reversion_diaria as gbrd
import reversion_diaria as rdm
from test_generar_bot import _a_cpp
from test_ruptura_bot import _PRE
from test_reversion_diaria import mk, cfg0, rd0

AQUI = os.path.dirname(os.path.abspath(__file__))
HAY_GPP = shutil.which("g++") is not None
VD = {"nivel": "ok", "titulo": "Valida para intentar"}


def _bot(cfg=None, rd=None, **k):
    return gbrd.generar_mq5_reversion_diaria(cfg or cfg0(), rd or rd0(), "US100", "M5", VD, **k)


# ----------------------------------------------------------------------------- contenido
def test_el_bot_contiene_la_logica_de_la_reversion_diaria():
    t = _bot()
    assert "@@" not in t and t.count("{") == t.count("}")
    for frag in ["InpRdZona", "InpRdIni          = 570", "InpRdLargo        = 390", "InpRdAntes        = 10", "InpRdSlK", "void RdProcesar(", "bool RdSesionAtras(",
                 "int RdLocal(", "RdGuardar()", "RdCargar()", 'g_gv + "RDDIA"', 'g_gv + "RDK0"', "CIERRE DE FIN DE SEMANA", "CIERRE POR TIEMPO", "SALIDA POR SENAL",
                 "SendNotification", "InpServerOffset", "InpServerDST", "InpVerdictOK      = true", "MQL_TESTER", "MarketEntry(lado, d)", "sin TP"]:
        assert frag in t, frag
    assert not re.search(r"^input ", t, flags=re.M)
    cuerpo = t[t.index("void OnNewBar()"):t.index("// ============================ eventos")]
    assert "RdProcesar(i)" in cuerpo and "CrossAt" not in cuerpo and "PlacePullback" not in cuerpo


def test_el_sl_es_obligatorio_en_el_bot():
    t = _bot()
    assert "!(d > 0.0)" in t and "MarketEntry(lado, d)" in t
    with pytest.raises(ValueError):
        _bot(rd=rd0(rd_sl_k=0.0))                                 # sin SL no se genera


def test_magic_propio_estable_y_distinto():
    m = lambda **k: int(re.search(r"InpMagic\s+= (\d+);", _bot(rd=rd0(**k))).group(1))
    assert 800000 <= m() < 890000 and m() == m() and m() != m(rd_sl_k=3.0)
    assert m() != int(re.search(r"InpMagic\s+= (\d+);", gb.generar_mq5(eng.Config(), "US100", "M5", 0.1, veredicto=VD)).group(1))


def test_los_mensajes_del_registro_llegan_al_celular():
    t = _bot()
    for l in [l.strip() for l in t.split("\n") if re.search(r"\bPrint\(", l) and not l.strip().startswith("//")]:
        assert any(s in l for s in ("Print(txt)", "No se pudo enviar la notificacion", "Pocas velas", "Tendencia mayor: pocas velas", "Bot iniciado",
                                    "AVISO: el calendario economico", 'Print("Bot " + _Symbol', "Print(resumen")), l


def test_otros_bots_no_cambian():
    for tipo in ("ema", "sma"):
        t = gb.generar_mq5(eng.Config(media_tipo=tipo), "XAUUSD", "H1", 0.1, veredicto=VD)
        assert "RdProcesar" not in t and "InpRdSlK" not in t


def test_rechazos():
    with pytest.raises(ValueError):
        gbrd.generar_mq5_reversion_diaria(cfg0(), rd0(), "US100", "M5")                      # sin veredicto
    with pytest.raises(ValueError):
        _bot(rd=rd0(rd_entrada="apertura"))
    with pytest.raises(ValueError):
        _bot(rd=rd0(rd_tp_r=2.0))
    with pytest.raises(ValueError):
        gbrd.generar_mq5_reversion_diaria(cfg0(), rd0(), "US100", "H4", VD)


def test_si_la_plantilla_cambia_falla_fuerte(monkeypatch):
    orig = gb.generar_mq5
    monkeypatch.setattr(gb, "generar_mq5", lambda *a, **k: orig(*a, **k).replace("void OnNewBar()\n{", "void OnNewBar2()\n{"))
    with pytest.raises(RuntimeError):
        _bot()


# ----------------------------------------------------------------------------- g++ + stub: paridad con el backtest
_MAIN = r'''
int main()
{
   int n; if(scanf("%d", &n) != 1) return 1;
   g_time.resize(n); g_h.resize(n); g_l.resize(n); g_c.resize(n); g_atr.resize(n);
   std::vector<double> sp(n);
   for(int i = 0; i < n; i++) { long long t; double h, l, c, a, s; if(scanf("%lld %lf %lf %lf %lf %lf", &t, &h, &l, &c, &a, &s) != 6) return 2; g_time[i] = t; g_h[i] = h; g_l[i] = l; g_c[i] = c; g_atr[i] = a; sp[i] = s; }
   g_psec = 300; g_m = n; g_gv = "BOT_"; stub_magic_pos = InpMagic;
   for(int i = 0; i < n; i++)
   {
      stub_ask = g_c[i] + sp[i]; stub_bid = g_c[i]; stub_nord = 0;
      RdProcesar(i);
      if(stub_nord > 0) printf("ENT %d %d %.10f %.10f %.10f\n", i, stub_rq.type == ORDER_TYPE_BUY ? 1 : -1, stub_rq.price, stub_rq.sl, g_curLots);
   }
   return 0;
}
'''

_cache = {}


def _compilar(clave, rd, cfg=None):
    if clave in _cache:
        return _cache[clave]
    d = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"rdbot_{os.getpid()}_{len(_cache)}")
    os.makedirs(d, exist_ok=True)
    t = _bot(cfg, rd).replace("string   g_avTxt[];", "std::vector<std::string> g_avTxt;")
    t = _a_cpp(t).replace("(string)(", "_S(")
    shutil.copy(os.path.join(AQUI, "mql_stub.h"), os.path.join(d, "mql_stub.h"))
    with open(os.path.join(d, "mql.h"), "w") as f:
        f.write(_PRE)
    with open(os.path.join(d, "b.cpp"), "w") as f:
        f.write('#include "mql.h"\n' + t + _MAIN)
    r = subprocess.run(["g++", "-std=c++17", "-O1", "-o", os.path.join(d, "b"), os.path.join(d, "b.cpp")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:3500]
    _cache[clave] = os.path.join(d, "b")
    return _cache[clave]


def _correr(exe, df):
    ent = [str(len(df))]
    for t, h, l, c, s in zip(df.index, df["High"], df["Low"], df["Close"], df["Spread"]):
        ent.append(f"{int(t.value // 10**9)} {float(h)!r} {float(l)!r} {float(c)!r} 0.0 {float(s)!r}")
    r = subprocess.run([exe], input="\n".join(ent) + "\n", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-500:] + r.stderr[-500:]
    return [l.split() for l in r.stdout.split("\n") if l.startswith("ENT")]


def _esperado(df, cfg, rd, lado_viernes=True):
    D, _, _ = rdm.velas_diarias(df, cfg, rd)
    sig = rdm.indicadores(D, rd)
    out = []
    for k in range(len(D["C"])):
        if rd.rd_no_mantener and pd_dow(D["lab"][k]) == 4:
            continue
        for ok, lado in ((sig["ent_l"][k], 1), (sig["ent_s"][k], -1)):
            if ok:
                out.append((int(D["dec_i"][k]), lado, rd.rd_sl_k * float(sig["atr"][k])))
    return out


def pd_dow(lab):
    import pandas as pd
    return pd.Timestamp(str(lab)).dayofweek


VARIANTES = {
    "bajistas": dict(rd_setup="bajistas", rd_k_bajistas=2),
    "ibs_conf": dict(rd_setup="ibs", rd_ibs_umbral=0.35, rd_conf_sma5=True),
    "rsi_cortos": dict(rd_setup="rsi", rd_rsi_umbral=25.0, rd_cortos=True),
    "sin_finde": dict(rd_setup="bajistas", rd_k_bajistas=2, rd_no_mantener=False),
}


@pytest.mark.skipif(not HAY_GPP, reason="hace falta g++")
@pytest.mark.parametrize("nombre", list(VARIANTES))
@pytest.mark.parametrize("seed,vol", [(1, 0.012), (7, 0.02)])
def test_el_bot_decide_igual_que_el_backtest(nombre, seed, vol):
    cfg = cfg0()
    rd = rd0(**VARIANTES[nombre])
    df = mk(260, seed=seed, vol=vol, feriados=["2022-05-30", "2022-07-04"], cierre_ant=["2022-07-05"], hueco=["2022-06-14"])
    exe = _compilar(nombre, rd, cfg)
    salida = _correr(exe, df)
    esp = _esperado(df, cfg, rd)
    hist = max(rd.rd_sma_tend, rd.rd_sma_salida, 5, rd.rd_atr_n) + 120
    D, _, _ = rdm.velas_diarias(df, cfg, rd)
    primero = int(D["dec_i"][min(len(D["C"]) - 1, hist + 5)])           # el bot usa una historia limitada: se compara desde que ya la tiene completa
    esp = [e for e in esp if e[0] >= primero]
    got = [(int(s[1]), int(s[2]), abs(float(s[3]) - float(s[4]))) for s in salida if int(s[1]) >= primero]
    assert [(a, b) for a, b, _ in got] == [(a, b) for a, b, _ in esp], (len(got), len(esp))
    for (_, _, dg), (_, _, de) in zip(got, esp):
        assert dg == pytest.approx(de, rel=2e-3)
    assert len(esp) > 0, "el escenario no genera ninguna entrada: el test no prueba nada"


@pytest.mark.skipif(not HAY_GPP, reason="hace falta g++")
def test_el_bot_no_opera_dias_incompletos():
    cfg, rd = cfg0(), rd0(rd_setup="bajistas", rd_k_bajistas=1, rd_no_mantener=False)
    df = mk(200, seed=5, feriados=["2022-05-30"], cierre_ant=["2022-07-05"], hueco=["2022-06-14"])
    D, _, _ = rdm.velas_diarias(df, cfg, rd)
    dec = {int(i) for i in D["dec_i"]}
    for s in _correr(_compilar("bajistas1", rd, cfg), df):
        assert int(s[1]) in dec                                   # toda entrada cae en la vela de decision de un dia valido


@pytest.mark.skipif(not HAY_GPP, reason="hace falta g++")
def test_lote_por_riesgo_y_minimo():
    cfg = cfg0()
    rd = rd0(rd_lote_modo="riesgo", rd_riesgo_usd=500.0, rd_vu_lote=1.0, rd_setup="bajistas", rd_k_bajistas=2)
    df = mk(260, seed=1, feriados=[])
    sal = _correr(_compilar("riesgo", rd, cfg), df)
    assert sal
    for s in sal:
        lots, dist = float(s[5]), abs(float(s[3]) - float(s[4]))
        assert lots == pytest.approx(np.floor(500.0 / (dist * 1.0) / 0.01 + 1e-9) * 0.01, abs=1e-9)
