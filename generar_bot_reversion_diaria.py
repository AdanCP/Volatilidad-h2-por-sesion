"""Bot de MT5 de la «Reversion diaria» (estilo Connors) para indices y oro.

No duplica el bot de EMA: parte del bot que genera generar_bot.generar_mq5 (protecciones de cuenta, riesgo por operacion, pausas, noticias, magic,
avisos al celular, variables globales) con una configuracion base sin señal propia, y le cambia SOLO lo de la reversion diaria con reemplazos anclados:
cada ancla tiene que existir exactamente una vez (si la plantilla cambia, falla fuerte en lugar de generar un bot distinto del esperado).
generar_bot.py, generar_bot_ruptura.py y generar_bot_liquidez.py no se tocan.

Lo que hace el bot (todo en la hora local de la bolsa elegida, con InpServerOffset / InpServerDST):
  - arma las velas diarias DESDE LAS VELAS M5 DEL GRAFICO con el mismo calculo del backtest: sesion configurable, solo cuentan los dias completos
    (cantidad de velas y vela de decision presentes), SMA / RSI(2) / ATR(14) de Wilder con dias cerrados mas el cierre provisional de la vela de decision;
  - a la hora de decision (la vela que CIERRA X minutos antes del fin de la sesion) evalua la salida de la posicion abierta (fin de semana, tiempo maximo,
    señal) y, si no hay posicion, la entrada (filtro de tendencia + setup + confirmacion); entra a mercado apenas abre la vela siguiente
    (el backtest entra al cierre de la vela de decision);
  - SL obligatorio a k x ATR(14) diario, puesto en la orden (de dia y de noche; un gap lo ejecuta el broker a la apertura o peor); sin TP;
  - lote fijo o por riesgo fijo en US$ (redondeado al paso, por debajo del minimo no se opera);
  - el control del desfase del servidor se saltea en el probador de estrategias.
Lo que NO hace: la entrada «en la apertura siguiente», el TP opcional ni el cierre del jueves anterior a un viernes feriado (el bot no conoce los feriados).
"""
import dataclasses
import re
from datetime import datetime
from typing import Optional

import generar_bot as gb
import generar_bot_ruptura as gbr
import generar_bot_liquidez as gbl

ZONAS = gbl.ZONAS
_NOMBRES = gbl._NOMBRES
_CORTOS = gbl._CORTOS
SETUPS = ("rsi", "ibs", "bajistas")


def _hhmm(m: int) -> str:
    return f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def _magic_rd(rd, cfg, simbolo: str) -> int:
    clave = (f"RD|{simbolo}|{rd.rd_tz}|{rd.rd_inicio}|{rd.rd_largo}|{rd.rd_antes_min}|{rd.rd_tolerancia}|{rd.rd_setup}|{rd.rd_rsi_umbral}|{rd.rd_ibs_umbral}|{rd.rd_k_bajistas}"
             f"|{rd.rd_sma_tend}|{rd.rd_conf_sma5}|{rd.rd_cortos}|{rd.rd_salida_sma}|{rd.rd_sma_salida}|{rd.rd_salida_rsi}|{rd.rd_rsi_salida}|{rd.rd_dias_max}"
             f"|{rd.rd_sl_k}|{rd.rd_atr_n}|{rd.rd_no_mantener}|{rd.rd_lote_modo}")
    h = 0
    for ch in clave:
        h = (h * 31 + ord(ch)) % 90000
    return 800000 + h                       # mismo rango que la ruptura y la liquidez (800000 a 889999): no choca con los bots de EMA/SMA (710000 a 799999)


_INPUTS = r'''
// ---------------------------- reversion diaria (Connors) --------------------------------------------------
const int             InpRdZona         = @@RD_ZONA@@;    // Bolsa: 0 = EE.UU., 1 = Londres, 2 = Tokio, 3 = Berlin (los horarios son hora local de esa bolsa)
const int             InpRdIni          = @@RD_INI@@;     // Inicio de la sesion, minutos desde las 00:00
const int             InpRdLargo        = @@RD_LARGO@@;   // Largo de la sesion en minutos (390 = contado de un indice de EE.UU.; 1440 = oro 17:00 a 17:00)
const int             InpRdAntes        = @@RD_ANTES@@;   // La decision es la vela que CIERRA estos minutos antes del fin de la sesion
const double          InpRdTol          = @@RD_TOL@@;     // Fraccion minima de velas esperadas para que un dia cuente
const int             InpRdSetup        = @@RD_SETUP@@;   // 0 = RSI(2) bajo el umbral, 1 = IBS bajo el umbral, 2 = K cierres bajistas seguidos
const double          InpRdRsiU         = @@RD_RSIU@@;
const double          InpRdIbsU         = @@RD_IBSU@@;
const int             InpRdK            = @@RD_K@@;
const int             InpRdSmaT         = @@RD_SMAT@@;    // SMA de tendencia (largos: cierre por encima)
const bool            InpRdConf5        = @@RD_CONF5@@;   // Confirmacion: cierre por debajo de la SMA(5)
const bool            InpRdCortos       = @@RD_CORTOS@@;
const bool            InpRdExSma        = @@RD_EXSMA@@;   // Salida: cierre por encima de la SMA de salida
const int             InpRdSmaS         = @@RD_SMAS@@;
const bool            InpRdExRsi        = @@RD_EXRSI@@;   // Salida: RSI(2) por encima del umbral de salida
const double          InpRdRsiS         = @@RD_RSIS@@;
const int             InpRdDias         = @@RD_DIAS@@;    // Maximo de dias habiles abierta
const double          InpRdSlK          = @@RD_SLK@@;     // SL = k x ATR diario (obligatorio)
const int             InpRdAtrN         = @@RD_ATRN@@;
const bool            InpRdFinde        = @@RD_FINDE@@;   // No mantener el fin de semana: el viernes se cierra a la hora de decision y no se abre
const int             InpRdLoteModo     = @@RD_LOTEM@@;   // 0 = lote fijo, 1 = riesgo fijo en US$ por operacion
const double          InpRdRiesgo       = @@RD_RIESGO@@;
const double          InpRdLotMin       = @@RD_LOTMIN@@;
const double          InpRdLotPaso      = @@RD_LOTPASO@@;
const int             InpRdHist         = @@RD_HIST@@;    // Dias cerrados que se usan para los indicadores
'''

_GLOBALES = r'''
// ============================ reversion diaria: estado ========================
int      g_rdDia    = 0;               // fecha local (aaaammdd) de la ultima decision tomada
int      g_rdK0     = 0;               // fecha local en que se abrio la posicion en curso (para contar los dias abierta)
string   g_rdMot    = "";              // motivo del cierre en curso (para el aviso)
double   g_rdC[];                      // dias cerrados, del mas viejo al mas nuevo: cierre, maximo y minimo
double   g_rdH[];
double   g_rdL[];
int      g_avDia    = 0;               // avisos repetidos: solo el primero del dia llega al celular
string   g_avTxt[];
'''

_FUNCIONES = r'''
// ============================ reversion diaria ================================
// Fecha (aaaammdd) de un instante del servidor en la bolsa elegida, minutos de pared (desde 1970) y dia de la semana (0 = domingo), con el horario de verano de esa plaza.
int RdLocal(const datetime ts, long &w, int &dow)
{
   const datetime utc = ServidorAUtc(ts);
   MqlDateTime u;
   TimeToStruct(utc, u);
   double horas = 9.0;                                                    // Tokio
   if(InpRdZona == 0)
   {
      const bool edt = (utc >= NthSunday(u.year, 3, 2) + 7 * 3600 && utc < NthSunday(u.year, 11, 1) + 6 * 3600);
      horas = edt ? -4.0 : -5.0;
   }
   else if(InpRdZona == 1 || InpRdZona == 3)
   {
      const bool dst = (utc >= LastSunday(u.year, 3) + 3600 && utc < LastSunday(u.year, 10) + 3600);
      horas = (InpRdZona == 3 ? 1.0 : 0.0) + (dst ? 1.0 : 0.0);
   }
   const datetime loc = utc + (datetime)(horas * 3600.0);
   MqlDateTime s;
   TimeToStruct(loc, s);
   w = (long)loc / 60;
   dow = s.day_of_week;
   return s.year * 10000 + s.mon * 100 + s.day;
}

// true si la vela b cae dentro de una sesion; sid = numero de sesion y off = minutos desde el inicio de la sesion (igual que el backtest)
bool RdEn(const int b, int &sid, int &off)
{
   long w;
   int dw;
   RdLocal(g_time[b], w, dw);
   const long rel = w - InpRdIni;
   sid = (int)(rel / 1440);
   off = (int)(rel - (long)sid * 1440);
   return off < InpRdLargo;
}

string RdHM(const int m)
{
   return StringSubstr(IntegerToString(100 + m / 60), 1, 2) + ":" + StringSubstr(IntegerToString(100 + m % 60), 1, 2);
}

void RdGuardar()
{
   GlobalVariableSet(g_gv + "RDDIA", (double)g_rdDia);
   GlobalVariableSet(g_gv + "RDK0", (double)g_rdK0);
}

// al arrancar: recupera la ultima decision y el dia de entrada de la posicion abierta (un reinicio no repite la decision del dia)
void RdCargar()
{
   if(GlobalVariableCheck(g_gv + "RDDIA")) g_rdDia = (int)GlobalVariableGet(g_gv + "RDDIA");
   if(GlobalVariableCheck(g_gv + "RDK0"))  g_rdK0  = (int)GlobalVariableGet(g_gv + "RDK0");
}

datetime RdDesdeClave(const int k)
{
   MqlDateTime s;
   s.year = k / 10000; s.mon = (k / 100) % 100; s.day = k % 100; s.hour = 0; s.min = 0; s.sec = 0; s.day_of_week = 0; s.day_of_year = 0;
   return StructToTime(s);
}

// dias habiles (lunes a viernes) en [f0, f1)
int RdDiasHabiles(const int f0, const int f1)
{
   datetime a = RdDesdeClave(f0);
   const datetime b = RdDesdeClave(f1);
   int n = 0;
   while(a < b)
   {
      MqlDateTime s;
      TimeToStruct(a, s);
      if(s.day_of_week >= 1 && s.day_of_week <= 5) n++;
      a += 86400;
   }
   return n;
}

// 1 = compra, -1 = venta, 0 = sin posicion
int RdLadoPos()
{
   for(int k = PositionsTotal() - 1; k >= 0; k--)
      if(PositionGetSymbol(k) == _Symbol && PositionGetInteger(POSITION_MAGIC) == InpMagic)
         return (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
   return 0;
}

// Recorre hacia atras la sesion a la que pertenece la vela j (saltea las velas fuera de sesion) y la consume entera. Devuelve false si no quedan velas.
// hs / ls = maximo y minimo, cs = cierre (el de la vela mas reciente de la sesion), valida = dia completo, fecha = fecha local del cierre de la vela de decision.
// actual = el dia en curso: solo hace falta que lleguen todas las velas hasta la vela de decision (despues no hay datos).
bool RdSesionAtras(int &j, double &hs, double &ls, double &cs, bool &valida, int &fecha, const bool actual)
{
   int sid = 0, off = 0;
   while(j >= 0 && !RdEn(j, sid, off)) j--;
   if(j < 0) return false;
   const int sid0 = sid;
   const int per = PeriodSeconds() / 60;
   const int esp = InpRdLargo / per;
   const int decOff = InpRdLargo - InpRdAntes - per;
   const int nDec = decOff / per + 1;
   int cnt = 0, cntDec = 0, dowDec = 0;
   bool hayDec = false;
   hs = -1.0e300;
   ls = 1.0e300;
   cs = g_c[j];
   fecha = 0;
   while(j >= 0)
   {
      if(RdEn(j, sid, off))
      {
         if(sid != sid0) break;
         cnt++;
         if(g_h[j] > hs) hs = g_h[j];
         if(g_l[j] < ls) ls = g_l[j];
         if(off <= decOff) cntDec++;
         if(off == decOff)
         {
            hayDec = true;
            long w2;
            fecha = RdLocal(g_time[j] + (datetime)(per * 60), w2, dowDec);
         }
      }
      j--;
   }
   valida = hayDec && dowDec >= 1 && dowDec <= 5 && cntDec >= InpRdTol * nDec - 1.0e-9 && (actual || cnt >= InpRdTol * esp - 1.0e-9);
   return true;
}

// Decision del dia: se llama al abrir cada vela nueva con i = ultima vela cerrada. Solo actua cuando i es la vela de decision.
void RdProcesar(const int i)
{
   const int per = PeriodSeconds() / 60;
   const int decOff = InpRdLargo - InpRdAntes - per;
   int sid0, off0;
   if(!RdEn(i, sid0, off0) || off0 != decOff) return;                     // no es la vela de decision
   long w;
   int dw;
   const int key = RdLocal(g_time[i] + (datetime)(per * 60), w, dw);
   if(key == g_rdDia) return;                                              // hoy ya se decidio
   g_rdDia = key;
   RdGuardar();
   if(dw < 1 || dw > 5) return;
   const int dig = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   // dia en curso (provisional): hasta la vela de decision
   int j = i;
   double pH, pL, pC;
   bool ok;
   int f0;
   RdSesionAtras(j, pH, pL, pC, ok, f0, true);
   if(!ok) { Avisar("REVERSION DIARIA: hoy NO se opera: faltan velas del dia hasta la hora de decision (feriado, cierre anticipado o hueco en los datos)."); return; }
   // dias cerrados anteriores completos (del mas nuevo al mas viejo) hasta InpRdHist
   const int need = InpRdHist;
   ArrayResize(g_rdH, need);
   ArrayResize(g_rdL, need);
   ArrayResize(g_rdC, need);
   int m = 0;
   while(j >= 0 && m < need)
   {
      double hs, ls, cs;
      bool v;
      int ff;
      if(!RdSesionAtras(j, hs, ls, cs, v, ff, false)) break;
      if(!v) continue;
      g_rdH[need - 1 - m] = hs; g_rdL[need - 1 - m] = ls; g_rdC[need - 1 - m] = cs;
      m++;
   }
   for(int q = 0; q < m; q++)
   {
      g_rdH[q] = g_rdH[need - m + q]; g_rdL[q] = g_rdL[need - m + q]; g_rdC[q] = g_rdC[need - m + q];
   }
   // ---- indicadores (solo dias cerrados + el cierre provisional de hoy)
   const int minimo = MathMax(MathMax(InpRdSmaT - 1, InpRdAtrN), 3);
   const int minimo2 = (InpRdConf5 || InpRdExSma) ? MathMax(MathMax(InpRdSmaS - 1, 4), minimo) : minimo;
   const bool listo = (m >= minimo2);
   if(m < minimo)
   {
      Avisar("REVERSION DIARIA: hoy NO se opera: todavia no hay " + IntegerToString(minimo) + " dias cerrados completos para los indicadores (hay " + IntegerToString(m) + ").");
      if(!HasPosition()) return;
   }
   double smaT = 0.0, smaS = 0.0, sma5 = 0.0, rsi = 50.0, ibs = -1.0, atr = 0.0;
   if(m >= InpRdSmaT - 1) { double s = pC; for(int q = m - (InpRdSmaT - 1); q < m; q++) s += g_rdC[q]; smaT = s / InpRdSmaT; }
   if(m >= InpRdSmaS - 1) { double s = pC; for(int q = m - (InpRdSmaS - 1); q < m; q++) s += g_rdC[q]; smaS = s / InpRdSmaS; }
   if(m >= 4)             { double s = pC; for(int q = m - 4; q < m; q++) s += g_rdC[q]; sma5 = s / 5.0; }
   if(m >= 3)
   {
      double ag = (MathMax(g_rdC[1] - g_rdC[0], 0.0) + MathMax(g_rdC[2] - g_rdC[1], 0.0)) / 2.0;
      double al = (MathMax(g_rdC[0] - g_rdC[1], 0.0) + MathMax(g_rdC[1] - g_rdC[2], 0.0)) / 2.0;
      for(int q = 3; q < m; q++)
      {
         ag = (ag + MathMax(g_rdC[q] - g_rdC[q - 1], 0.0)) / 2.0;
         al = (al + MathMax(g_rdC[q - 1] - g_rdC[q], 0.0)) / 2.0;
      }
      ag = (ag + MathMax(pC - g_rdC[m - 1], 0.0)) / 2.0;
      al = (al + MathMax(g_rdC[m - 1] - pC, 0.0)) / 2.0;
      rsi = (al == 0.0) ? ((ag == 0.0) ? 50.0 : 100.0) : 100.0 - 100.0 / (1.0 + ag / al);
   }
   if(m >= InpRdAtrN)
   {
      double s = g_rdH[0] - g_rdL[0];
      for(int q = 1; q < InpRdAtrN; q++)
         s += MathMax(g_rdH[q] - g_rdL[q], MathMax(MathAbs(g_rdH[q] - g_rdC[q - 1]), MathAbs(g_rdL[q] - g_rdC[q - 1])));
      atr = s / InpRdAtrN;
      for(int q = InpRdAtrN; q < m; q++)
         atr = (atr * (InpRdAtrN - 1) + MathMax(g_rdH[q] - g_rdL[q], MathMax(MathAbs(g_rdH[q] - g_rdC[q - 1]), MathAbs(g_rdL[q] - g_rdC[q - 1])))) / InpRdAtrN;
   }
   if(pH > pL) ibs = (pC - pL) / (pH - pL);
   int runB = 0, runA = 0;
   for(int q = m - 1; q >= 1 && g_rdC[q] < g_rdC[q - 1]; q--) runB++;
   for(int q = m - 1; q >= 1 && g_rdC[q] > g_rdC[q - 1]; q--) runA++;
   const double cPrev = (m >= 1) ? g_rdC[m - 1] : pC;
   const bool bajK = (m >= 1) && pC < cPrev && runB >= InpRdK - 1;
   const bool alzK = (m >= 1) && pC > cPrev && runA >= InpRdK - 1;
   bool setL, setS;
   if(InpRdSetup == 0)      { setL = rsi < InpRdRsiU;              setS = rsi > 100.0 - InpRdRsiU; }
   else if(InpRdSetup == 1) { setL = (ibs >= 0.0 && ibs < InpRdIbsU); setS = (ibs >= 0.0 && ibs > 1.0 - InpRdIbsU); }
   else                     { setL = bajK;                         setS = alzK; }
   const bool entL = listo && pC > smaT && setL && (!InpRdConf5 || pC < sma5);
   const bool entS = listo && InpRdCortos && pC < smaT && setS && (!InpRdConf5 || pC > sma5);
   const bool exL = (InpRdExSma && m >= InpRdSmaS - 1 && pC > smaS) || (InpRdExRsi && m >= 3 && rsi > InpRdRsiS);
   const bool exS = (InpRdExSma && m >= InpRdSmaS - 1 && pC < smaS) || (InpRdExRsi && m >= 3 && rsi < 100.0 - InpRdRsiS);
   const string resumen = "REVERSION DIARIA " + IntegerToString(key) + ": cierre provisional " + DoubleToString(pC, dig) + ", SMA(" + IntegerToString(InpRdSmaT) + ") " + DoubleToString(smaT, dig)
                          + ", RSI(2) " + DoubleToString(rsi, 1) + ", ATR(" + IntegerToString(InpRdAtrN) + ") " + DoubleToString(atr, dig) + ", " + IntegerToString(m) + " dias cerrados.";

   // ---- posicion abierta: salidas a la hora de decision (mismo orden que el backtest: fin de semana, tiempo, señal; el SL ya esta en la orden)
   const int lado0 = RdLadoPos();
   if(lado0 != 0)
   {
      if(g_rdK0 == 0) { g_rdK0 = key; RdGuardar(); }
      const int dias = RdDiasHabiles(g_rdK0, key);
      string mot = "";
      if(InpRdFinde && dw == 5)                 mot = "CIERRE DE FIN DE SEMANA: hoy es el ultimo dia de la semana y no se mantiene el fin de semana.";
      else if(dias >= InpRdDias)                mot = "CIERRE POR TIEMPO: lleva " + IntegerToString(dias) + " dias habiles abierta (maximo " + IntegerToString(InpRdDias) + ").";
      else if(lado0 == 1 ? exL : exS)           mot = "SALIDA POR SENAL: el cierre provisional o el RSI(2) cumplen la salida.";
      if(mot != "")
      {
         g_rdMot = mot;
         Avisar(resumen + " " + mot + " Se cierra la operacion a mercado.");
         CloseAll();
      }
      else
         Print(resumen + " Posicion abierta (" + IntegerToString(dias) + " dias habiles): se mantiene.");
      return;
   }

   // ---- sin posicion: entrada
   const int lado = entL ? 1 : (entS ? -1 : 0);
   if(lado == 0) { Print(resumen + " Sin señal de entrada."); return; }
   const string quien = string(lado == 1 ? "REVERSION DIARIA: COMPRA tras la caida dentro de la tendencia. " : "REVERSION DIARIA: VENTA tras el rebote dentro de la tendencia. ") + resumen;
   if(InpRdFinde && dw == 5) { Avisar(quien + " Descartada: hoy es viernes y no se mantiene el fin de semana (no se abre)."); return; }
   if(!DirectionAllows(lado)) { Avisar(quien + " Descartada: direccion no permitida."); return; }
   if(NewsBlockEntry(iTime(_Symbol, _Period, 0), iTime(_Symbol, _Period, 0))) { Avisar(quien + " Descartada: noticia de alto impacto cerca."); return; }
   if(PauseBlocks(i, lado)) { Avisar(quien + " Descartada: dentro del tiempo minimo tras una operacion perdedora."); return; }
   const double px = (lado == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   const double d = InpRdSlK * atr;
   if(!(d > 0.0)) { Avisar(quien + " Descartada: el ATR diario no es valido."); return; }
   if(InpRdLoteModo == 1)
   {
      const double u = UsdPerUnit();
      const double paso = (InpRdLotPaso > 0.0) ? InpRdLotPaso : 0.01;
      double lotes = (u > 0.0) ? MathFloor(InpRdRiesgo / (d * u) / paso + 1.0e-9) * paso : 0.0;
      const double vmax = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
      if(vmax > 0.0 && lotes > vmax) lotes = vmax;
      if(lotes < MathMax(InpRdLotMin, paso) - 1.0e-9)
      {
         Avisar(quien + " Descartada: con el riesgo de US$ " + DoubleToString(InpRdRiesgo, 2) + " el lote queda por debajo del minimo.");
         return;
      }
      g_curLots = lotes;
   }
   if(!AccountRulesOK(d)) return;
   Avisar(quien + " Entrada a mercado, SL a " + DoubleToString(d, dig) + " del precio (" + DoubleToString(InpRdSlK, 2) + " x ATR), sin TP, " + DoubleToString(g_curLots, 2) + " lotes.");
   if(MarketEntry(lado, d))
   {
      g_rdK0 = key;
      RdGuardar();
   }
}
'''

_ON_TRADE_RD = r'''      if(g_rdMot != "" && motivo == DEAL_REASON_EXPERT) que = g_rdMot;
      g_rdMot = "";
'''


def generar_mq5_reversion_diaria(cfg, rd, simbolo: str, tf: str, veredicto: Optional[dict] = None, fecha: Optional[datetime] = None,
                                 capital: float = 0.0, limite_pct: float = 10.0, nombre: str = "", lote_min: Optional[float] = None,
                                 lote_paso: Optional[float] = None) -> str:
    """cfg: engine.Config (cuenta, costos, noticias) y rd: reversion_diaria.ConfigRD tal como los arma la pantalla. Mismos requisitos que generar_bot.generar_mq5
    (veredicto que lo respalde). La velas del grafico tienen que ser M5 (o de otro tamaño que divida la sesion y la hora de decision)."""
    rd.validar(cfg)
    if rd.rd_tz not in ZONAS:
        raise ValueError(f"El bot solo conoce las zonas {', '.join(ZONAS)}: «{rd.rd_tz}» no esta (el backtest si la acepta, el bot no).")
    if rd.rd_entrada != "decision":
        raise ValueError("El bot por ahora solo implementa la entrada a la hora de decision; la de «apertura de la sesion siguiente» solo existe en el backtest.")
    if rd.rd_tp_r > 0:
        raise ValueError("El TP opcional es solo para pruebas del backtest: el bot opera sin TP (apagalo para generar el bot).")
    per = gbr._PER_MIN.get(tf)
    if per is None or per > 60:
        raise ValueError("Falta la temporalidad: el bot arma las velas diarias desde velas de 1 a 60 minutos (se recomienda M5).")
    if rd.rd_largo % per or (rd.rd_largo - rd.rd_antes_min) % per:
        raise ValueError(f"Con velas de {per} minutos la sesion y la hora de decision tienen que ser multiplos de la vela.")
    zona = ZONAS[rd.rd_tz]
    NOM, COR = _NOMBRES[zona], _CORTOS[zona]
    _una = gbr._una_base
    lmin = float(lote_min if lote_min is not None else cfg.lote_min)
    lpaso = float(lote_paso if lote_paso is not None else cfg.lote_paso)
    hist = max(rd.rd_sma_tend, rd.rd_sma_salida, 5, rd.rd_atr_n) + 120

    base = dataclasses.replace(cfg, liquidez=None, ruptura=None, sl_modo="atr", sl_valor=1.0, salida_modo="senal", modo_senal="cruce", pullback_activo=False,
                               reentrada_activa=False, direccion="ambas" if rd.rd_cortos else "largos", finde_mantener=True, finde_no_abrir_desde=None,
                               be_activo=False, parcial_activo=False, tstop_activo=False, pausa_gan_activa=False)
    lotes_base = float(rd.rd_lotes) if rd.rd_lote_modo == "fijo" else lpaso
    txt = gb.generar_mq5(base, simbolo, tf, lotes_base, veredicto=veredicto, fecha=fecha, capital=capital, limite_pct=limite_pct,
                         nombre=nombre or f"Reversion diaria {COR}", usd_por_unidad_forzado=float(rd.rd_vu_lote))
    txt = gbr._print_a_avisar(txt)

    txt = _una(txt, "Expert Advisor generado por la app de backtesting (cruce de EMAs)|", f"Expert Advisor de reversion diaria (Connors) en {NOM}|", "titulo")
    txt = _una(txt, '#property description "Cruce de EMAs con filtros, SL/TP, pullback y proteccion de cuenta.',
               f'#property description "Reversion diaria estilo Connors ({NOM}) con SL obligatorio, salidas por señal, tiempo y fin de semana y proteccion de cuenta.', "descripcion")
    setup_txt = {"rsi": f"RSI(2) < {gb._f(rd.rd_rsi_umbral, 1)}", "ibs": f"IBS < {gb._f(rd.rd_ibs_umbral, 2)}", "bajistas": f"{rd.rd_k_bajistas} cierres bajistas seguidos"}[rd.rd_setup]
    salidas = " o ".join(([f"cierre > SMA({rd.rd_sma_salida})"] if rd.rd_salida_sma else []) + ([f"RSI(2) > {gb._f(rd.rd_rsi_salida, 0)}"] if rd.rd_salida_rsi else []))
    cab = [f"// Reversion diaria {NOM} sesion {_hhmm(rd.rd_inicio)} + {rd.rd_largo} min (hora local) | direccion: {'ambas' if rd.rd_cortos else 'largos'} | decision {rd.rd_antes_min} min antes del cierre",
           f"// Tendencia: cierre > SMA({rd.rd_sma_tend}); setup: {setup_txt}" + (" + cierre < SMA(5)" if rd.rd_conf_sma5 else "") + f"; salida: {salidas}; maximo {rd.rd_dias_max} dias; "
           f"SL {gb._f(rd.rd_sl_k, 2)} x ATR({rd.rd_atr_n}) diario (obligatorio); sin TP" + ("; no mantiene el fin de semana" if rd.rd_no_mantener else ""),
           "// Las velas diarias se arman desde las velas del grafico igual que en el backtest. Entrada: a mercado apenas abre la vela siguiente a la de decision "
           "(el backtest entra al cierre de esa vela): ver la guia, diferencias entre backtest y bot.",
           "// Todos los mensajes del registro de MT5 tambien llegan al celular (SendNotification); un mensaje repetido se manda una vez por dia."]
    txt = re.sub(r"^// .*\| direccion: .*\n// SL: .*\n", "\n".join(cab) + "\n", txt, count=1, flags=re.M)
    if f"Reversion diaria {NOM}" not in txt.split("const bool            InpVerdictOK")[0].split("//----", 1)[1]:
        raise RuntimeError("Bot de reversion diaria: no se pudo reemplazar la cabecera.")

    txt = re.sub(r"(const long\s+InpMagic\s+= )\d+;", lambda m: f"{m.group(1)}{_magic_rd(rd, cfg, simbolo)};", txt, count=1)

    mapa = {"RD_ZONA": str(zona), "RD_INI": str(int(rd.rd_inicio)), "RD_LARGO": str(int(rd.rd_largo)), "RD_ANTES": str(int(rd.rd_antes_min)), "RD_TOL": gb._f(rd.rd_tolerancia, 4),
            "RD_SETUP": str(SETUPS.index(rd.rd_setup)), "RD_RSIU": gb._f(rd.rd_rsi_umbral, 4), "RD_IBSU": gb._f(rd.rd_ibs_umbral, 4), "RD_K": str(int(rd.rd_k_bajistas)),
            "RD_SMAT": str(int(rd.rd_sma_tend)), "RD_CONF5": "true" if rd.rd_conf_sma5 else "false", "RD_CORTOS": "true" if rd.rd_cortos else "false",
            "RD_EXSMA": "true" if rd.rd_salida_sma else "false", "RD_SMAS": str(int(rd.rd_sma_salida)), "RD_EXRSI": "true" if rd.rd_salida_rsi else "false",
            "RD_RSIS": gb._f(rd.rd_rsi_salida, 4), "RD_DIAS": str(int(rd.rd_dias_max)), "RD_SLK": gb._f(rd.rd_sl_k, 4), "RD_ATRN": str(int(rd.rd_atr_n)),
            "RD_FINDE": "true" if rd.rd_no_mantener else "false", "RD_LOTEM": "0" if rd.rd_lote_modo == "fijo" else "1", "RD_RIESGO": gb._f(rd.rd_riesgo_usd, 4),
            "RD_LOTMIN": gb._f(lmin, 4), "RD_LOTPASO": gb._f(lpaso, 4), "RD_HIST": str(int(hist))}
    inp = _INPUTS
    for k, v in mapa.items():
        inp = inp.replace(f"@@{k}@@", v)
    txt = _una(txt, "const int             InpDeviation      = 20;             // Deslizamiento maximo permitido (puntos)\n",
               "const int             InpDeviation      = 20;             // Deslizamiento maximo permitido (puntos)\n" + inp, "inputs")

    # ---- historia: dias cerrados + margen de fines de semana y feriados (en velas del grafico)
    txt = _una(txt, "   if(InpVpOn) n = MathMax(n, (int)((InpVpDays + 5) * 86400.0 / PeriodSeconds()) + 200);\n   return n;",
               "   if(InpVpOn) n = MathMax(n, (int)((InpVpDays + 5) * 86400.0 / PeriodSeconds()) + 200);\n"
               "   n = MathMax(n, (int)((InpRdHist + 10) * 1.5 * 86400.0 / PeriodSeconds()) + 300);   // dias cerrados de la reversion diaria\n"
               "   return n;", "historia")

    txt = _una(txt, "bool V(const double x) { return x > -1.0e299; }\n", _GLOBALES + "\nbool V(const double x) { return x > -1.0e299; }\n", "globales")
    txt = _una(txt, "// ============================ indicadores =====================================\n",
               gbr._AVISAR_DIA + "\n// ============================ indicadores =====================================\n", "avisar_dia")
    txt = _una(txt, "void OnNewBar()\n{", _FUNCIONES + "\nvoid OnNewBar()\n{", "funciones")

    # ---- OnNewBar: la decision de la reversion diaria en lugar del cruce de medias; la salida por cruce de medias del bot base se anula
    txt = _una(txt, "   ReTrack(i);                                 // reentrada: el cruce contrario o la caducidad terminan la tendencia\n",
               "   RdProcesar(i);                              // reversion diaria: a la hora de decision, salidas y entrada\n", "decision")
    txt = _una(txt, "      if(InpExitSignal == 1) RevisarSalidaPorSenal();\n", "      // (la salida por señal de este bot la maneja RdProcesar a la hora de decision)\n", "salida_senal")
    ini = txt.index("   const int cr = CrossAt(i);\n   const bool conPullback")
    fin = txt.index("// ============================ eventos =====================================")
    cuerpo = txt[ini:fin]
    if not cuerpo.rstrip().endswith("}"):
        raise RuntimeError("Bot de reversion diaria: no se reconocio el final de OnNewBar.")
    txt = txt[:ini] + "}\n\n" + txt[fin:]

    # ---- OnInit: validaciones (el control del desfase se saltea en el probador de estrategias) y recuperacion del estado
    txt = _una(txt, "   if(InpExpectedSymbol != _Symbol)\n",
               "   {\n"
               "      const int perm = PeriodSeconds() / 60;\n"
               "      if(perm < 1 || perm > 60 || (InpRdLargo % perm) != 0 || ((InpRdLargo - InpRdAntes) % perm) != 0)\n"
               "      {\n"
               "         Avisar(\"RECHAZADO: con velas de \" + IntegerToString(perm) + \" minutos no se pueden armar la sesion y la hora de decision.\");\n"
               "         return INIT_PARAMETERS_INCORRECT;\n"
               "      }\n"
               "      if(!MQLInfoInteger(MQL_TESTER))\n"
               "      {\n"
               "         const datetime srvR = TimeTradeServer();\n"
               "         const double medidoR = MathRound((double)(srvR - TimeGMT()) / 3600.0);\n"
               "         const double esperadoR = InpServerOffset + ((InpServerDST && UsDstServidor(srvR) == 1) ? 1.0 : 0.0);\n"
               "         if(MathAbs(medidoR - esperadoR) > 0.01)\n"
               "         {\n"
               "            Avisar(\"RECHAZADO: el desfase del servidor (\" + DoubleToString(medidoR, 0) + \" h) no coincide con el del backtest (\" + DoubleToString(esperadoR, 0) + \" h): la sesion quedaria mal ubicada. Revisa el desfase en la app y regenera el bot.\");\n"
               "            return INIT_FAILED;\n"
               "         }\n"
               "      }\n"
               "   }\n"
               "   if(InpExpectedSymbol != _Symbol)\n", "init_validar")
    txt = _una(txt, "   g_dayKey = DayKeyNow();\n", "   g_dayKey = DayKeyNow();\n   RdCargar();                                    // ultima decision y dia de entrada\n", "init_cargar")
    txt = _una(txt, '      Avisar(que + ". Operando con los parametros del backtest.");',
               '      Avisar(que + ". Reversion diaria, sesion " + RdHM(InpRdIni) + " + " + IntegerToString(InpRdLargo) + " min, decision " + IntegerToString(InpRdAntes)\n'
               '             + " min antes del cierre (hora de la bolsa). Operando con los parametros del backtest.");', "init_aviso")
    txt = _una(txt, "      g_salidaSenal = false;\n      g_beCerrar = false;\n", _ON_TRADE_RD + "      g_salidaSenal = false;\n      g_beCerrar = false;\n", "ontrade")

    pend = re.findall(r"@@[A-Z_]+@@", txt)
    if pend:
        raise RuntimeError(f"Quedaron campos sin completar en la plantilla: {sorted(set(pend))}")
    if txt.count("{") != txt.count("}"):
        raise RuntimeError("Bot de reversion diaria: llaves desbalanceadas.")
    return txt
