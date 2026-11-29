"""Bot de MT5 de la estrategia «Toma de liquidez en la apertura» (liquidity sweep: Nueva York, Berlin, Tokio o Londres).

No duplica el bot de EMA: parte del bot que genera generar_bot.generar_mq5 (protecciones de cuenta, riesgo por operacion, pausas, breakeven, parcial,
cierre por tiempo, fin de semana, noticias, filtros, magic, avisos al celular, variables globales) con una configuracion base sin senal propia, y le
cambia SOLO lo de la liquidez con reemplazos anclados: cada ancla tiene que existir exactamente una vez (si la plantilla cambia, falla fuerte en
lugar de generar un bot distinto del esperado). generar_bot.py y generar_bot_ruptura.py no se tocan.

Lo que agrega al bot (todo en la hora local de la bolsa elegida, con InpServerOffset / InpServerDST):
  - niveles del dia: rango previo (desde `liq_rango_desde` hasta la apertura) y/o maximo / minimo de la sesion de contado completa del dia habil
    anterior; ATR diario con las ultimas sesiones de contado cerradas; el dia se saltea si falta la vela de apertura, la historia o los niveles;
  - barrida: una vela supera un nivel dentro de la ventana, el extremo de la mecha queda entre la barrida minima y la maxima y, dentro de N velas
    (desde la primera que supera el nivel), una vela CIERRA de vuelta adentro; se entra a mercado apenas abre la vela siguiente (el backtest entra
    al cierre de la vela de confirmacion), en contra de la barrida;
  - SL mas alla de la mecha + margen; TP en el extremo opuesto, la mitad del rango o RR fijo, con RR minimo (se descarta) y maximo (tope);
  - operaciones por dia, cierre forzado a la hora local («CIERRE POR HORA»), estado del dia en variables globales (un reinicio no duplica entradas);
  - todos los mensajes que el bot escribe en el registro de MT5 llegan tambien al celular (una vez por dia por mensaje repetido).
"""
import dataclasses
import re
from datetime import datetime
from typing import Optional

import generar_bot as gb
import generar_bot_ruptura as gbr
import liquidez as liq_mod

ZONAS = {"America/New_York": 0, "Europe/London": 1, "Asia/Tokyo": 2, "Europe/Berlin": 3}
_NOMBRES = {0: "Nueva York", 1: "Londres", 2: "Tokio", 3: "Berlin"}
_CORTOS = {0: "NY", 1: "Londres", 2: "Tokio", 3: "Berlin"}
MAX_ATR_SESIONES = 60


def _hhmm(m: int) -> str:
    return f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def _magic_liquidez(cfg, simbolo: str) -> int:
    lq = cfg.liquidez
    clave = (f"LIQ|{simbolo}|{lq.liq_tz}|{lq.liq_apertura}|{lq.liq_rango_desde}|{lq.liq_cierre_contado}|{lq.liq_niveles}|{lq.liq_rango_min_atr}|{lq.liq_rango_max_atr}"
             f"|{lq.liq_ventana_min}|{lq.liq_barrida_min_atr}|{lq.liq_barrida_max_atr}|{lq.liq_velas_retorno}|{lq.liq_sl_margen_atr}|{lq.liq_objetivo}|{lq.liq_rr}"
             f"|{lq.liq_rr_min}|{lq.liq_rr_max}|{lq.liq_cierre_forzado}|{lq.liq_max_ops_dia}|{lq.liq_atr_periodo}|{cfg.direccion}")
    h = 0
    for ch in clave:
        h = (h * 31 + ord(ch)) % 90000
    return 800000 + h                       # mismo rango que la ruptura (800000 a 889999): no choca con los bots de EMA/SMA (710000 a 799999)


# ----------------------------------------------------------------------------------------------------------------------------
# MQL5 que se agrega (inputs, estado, funciones). Mensajes en ASCII, como el resto del bot.
# ----------------------------------------------------------------------------------------------------------------------------
_INPUTS = r'''
// ---------------------------- toma de liquidez en la apertura ---------------------------------------------
const bool            InpLiqOn          = true;           // Estrategia de toma de liquidez (siempre activa en este bot)
const int             InpLiqZona        = @@LQ_ZONA@@;    // Bolsa: 0 = EE.UU., 1 = Londres, 2 = Tokio, 3 = Berlin (todos los horarios de abajo son hora local de esa bolsa)
const int             InpLiqAp          = @@LQ_AP@@;      // Apertura del contado, minutos desde las 00:00
const int             InpLiqDesde       = @@LQ_DESDE@@;   // Inicio del rango previo (del dia habil anterior si es >= la apertura; si no, del mismo dia)
const int             InpLiqCC          = @@LQ_CC@@;      // Cierre del contado (define la sesion del dia anterior y el ATR diario)
const int             InpLiqCF          = @@LQ_CF@@;      // Cierre forzado a mercado
const int             InpLiqNiv         = @@LQ_NIV@@;     // Niveles: 0 = rango previo, 1 = dia anterior, 2 = ambos
const double          InpLiqRMin        = @@LQ_RMIN@@;    // Tamano del rango del nivel en ATR diarios (0 = sin limite)
const double          InpLiqRMax        = @@LQ_RMAX@@;
const int             InpLiqVent        = @@LQ_VENT@@;    // Minutos tras la apertura en los que puede empezar una barrida
const double          InpLiqBMin        = @@LQ_BMIN@@;    // Barrida minima y maxima (ATR diarios, medida en el extremo de la mecha)
const double          InpLiqBMax        = @@LQ_BMAX@@;
const int             InpLiqVRet        = @@LQ_VRET@@;    // Velas (desde la primera que supera el nivel) para volver a cerrar adentro
const double          InpLiqSLM         = @@LQ_SLM@@;     // Margen del SL mas alla de la mecha (ATR diarios)
const int             InpLiqObj         = @@LQ_OBJ@@;     // Objetivo: 0 = extremo opuesto, 1 = mitad del rango, 2 = RR fijo
const double          InpLiqRR          = @@LQ_RR@@;      // RR del objetivo fijo
const double          InpLiqRRMin       = @@LQ_RRMIN@@;   // RR minimo: por debajo se descarta
const double          InpLiqRRMax       = @@LQ_RRMAX@@;   // RR maximo (0 = sin tope)
const int             InpLiqOps         = @@LQ_OPS@@;     // Operaciones por dia
const int             InpLiqATRp        = @@LQ_ATRP@@;    // Sesiones de contado del ATR diario
'''

_GLOBALES = r'''
// ============================ liquidez: estado del dia ========================
int      g_lqDia    = 0;               // fecha local (aaaammdd) a la que pertenece el estado de abajo
int      g_lqEst    = 0;               // 0 = sin evaluar, 1 = dia evaluable, 2 = falta la vela de apertura, 3 = sin historia para el ATR diario, 4 = sin niveles
double   g_lqAtr    = 0.0;             // ATR diario (promedio del rango verdadero de las ultimas sesiones de contado cerradas)
bool     g_lqOn[2];                    // nivel 0 = rango previo, 1 = dia anterior: disponible y con tamano valido
double   g_lqH[2];
double   g_lqL[2];
double   g_lqTam[2];
int      g_lqN      = 0;               // operaciones hechas hoy
bool     g_lqHora   = false;           // el cierre en curso es el cierre forzado por hora (para el aviso)
int      g_lqFH     = 0;               // dia en que ya se aviso una confirmacion fuera del horario
int      g_avDia    = 0;               // avisos repetidos: solo el primero del dia llega al celular
string   g_avTxt[];
'''

_FUNCIONES = r'''
// ============================ toma de liquidez en la apertura =================
// Fecha (aaaammdd), minuto del dia (0 a 1439) y dia de la semana (0 = domingo) en la bolsa elegida de un instante del servidor, con el horario de verano de esa plaza:
// EE.UU., Londres / Berlin (ultimo domingo de marzo a ultimo de octubre, 01:00 UTC), Tokio (UTC+9, sin cambio).
int LqFecha(const datetime ts, int &minutos, int &dow)
{
   const datetime utc = ServidorAUtc(ts);
   MqlDateTime u;
   TimeToStruct(utc, u);
   double horas = 9.0;                                                    // Tokio
   if(InpLiqZona == 0)
   {
      const bool edt = (utc >= NthSunday(u.year, 3, 2) + 7 * 3600 && utc < NthSunday(u.year, 11, 1) + 6 * 3600);
      horas = edt ? -4.0 : -5.0;
   }
   else if(InpLiqZona == 1 || InpLiqZona == 3)
   {
      const bool dst = (utc >= LastSunday(u.year, 3) + 3600 && utc < LastSunday(u.year, 10) + 3600);
      horas = (InpLiqZona == 3 ? 1.0 : 0.0) + (dst ? 1.0 : 0.0);
   }
   const datetime loc = utc + (datetime)(horas * 3600.0);
   MqlDateTime s;
   TimeToStruct(loc, s);
   minutos = s.hour * 60 + s.min;
   dow = s.day_of_week;
   return s.year * 10000 + s.mon * 100 + s.day;
}

string LqHM(const int m)
{
   return StringSubstr(IntegerToString(100 + m / 60), 1, 2) + ":" + StringSubstr(IntegerToString(100 + m % 60), 1, 2);
}

void LqGuardar()
{
   GlobalVariableSet(g_gv + "LQDIA", (double)g_lqDia);
   GlobalVariableSet(g_gv + "LQN", (double)g_lqN);
}

// al arrancar: recupera la fecha y las operaciones del dia para que un reinicio no duplique entradas (los niveles se rearman con la historia)
void LqCargar()
{
   if(!GlobalVariableCheck(g_gv + "LQDIA")) return;
   g_lqDia = (int)GlobalVariableGet(g_gv + "LQDIA");
   g_lqN   = GlobalVariableCheck(g_gv + "LQN") ? (int)GlobalVariableGet(g_gv + "LQN") : 0;
}

// primera vela del dia local al que pertenece la vela b
int LqInicioDia(const int b)
{
   int mm, dw;
   const int key = LqFecha(g_time[b], mm, dw);
   int a = b;
   while(a > 0)
   {
      int m2, d2;
      if(LqFecha(g_time[a - 1], m2, d2) != key) break;
      a--;
   }
   return a;
}

// Sesion de contado de las velas pa..pb (un dia local): completa si tiene todas las velas entre la apertura y el cierre del contado y la primera abre en la apertura.
bool LqSesion(const int pa, const int pb, double &hs, double &ls, double &cs)
{
   const int per = PeriodSeconds() / 60;
   const int esperadas = (InpLiqCC - InpLiqAp) / per;
   int cnt = 0, primero = -1;
   hs = -1.0e300;
   ls = 1.0e300;
   cs = 0.0;
   for(int k = pa; k <= pb; k++)
   {
      int mm, dw;
      LqFecha(g_time[k], mm, dw);
      if(mm >= InpLiqAp && mm < InpLiqCC)
      {
         if(cnt == 0) primero = mm;
         cnt++;
         if(g_h[k] > hs) hs = g_h[k];
         if(g_l[k] < ls) ls = g_l[k];
         cs = g_c[k];
      }
   }
   return (cnt == esperadas && cnt > 0 && primero == InpLiqAp);
}

// Arma el dia de la vela i (cuando ya abrio la sesion): vela de apertura, ATR diario y niveles. Todo con velas anteriores a la apertura o sesiones ya cerradas.
void LqEvaluarDia(const int i)
{
   int mm, dw;
   LqFecha(g_time[i], mm, dw);
   const int a = LqInicioDia(i);
   int iOpen = -1;
   for(int k = a; k <= i; k++)
   {
      int m2, d2;
      LqFecha(g_time[k], m2, d2);
      if(m2 == InpLiqAp) { iOpen = k; break; }
   }
   g_lqOn[0] = false; g_lqOn[1] = false;
   if(iOpen < 0) { g_lqEst = 2; return; }
   // sesiones de contado completas anteriores (la mas reciente primero), hasta tener InpLiqATRp + 1
   double sh[62], sl2[62], sc[62];
   int ns = 0, bloques = 0, pa1 = -1, pb1 = -1;
   bool prevOk = false;
   double pdH = 0.0, pdL = 0.0;
   int p = a - 1;
   while(p >= 0 && ns < InpLiqATRp + 1)
   {
      int m3, d3;
      LqFecha(g_time[p], m3, d3);
      const int pa = LqInicioDia(p);
      if(d3 >= 1 && d3 <= 5)
      {
         bloques++;
         double hh, ll, cc;
         const bool comp = LqSesion(pa, p, hh, ll, cc);
         if(bloques == 1) { pa1 = pa; pb1 = p; prevOk = comp; pdH = hh; pdL = ll; }
         if(comp) { sh[ns] = hh; sl2[ns] = ll; sc[ns] = cc; ns++; }
      }
      p = pa - 1;
   }
   if(ns < InpLiqATRp + 1) { g_lqEst = 3; return; }
   double suma = 0.0;
   for(int k = 0; k < InpLiqATRp; k++)
      suma += MathMax(sh[k] - sl2[k], MathMax(MathAbs(sh[k] - sc[k + 1]), MathAbs(sl2[k] - sc[k + 1])));
   g_lqAtr = suma / InpLiqATRp;
   // rango previo: desde InpLiqDesde del dia habil anterior (o del mismo dia si es antes de la apertura) hasta la vela anterior a la apertura
   int iIni = -1;
   if(InpLiqDesde >= InpLiqAp)
   {
      if(pa1 >= 0)
         for(int k = pa1; k <= pb1; k++)
         {
            int m4, d4;
            LqFecha(g_time[k], m4, d4);
            if(m4 >= InpLiqDesde) { iIni = k; break; }
         }
   }
   else
      for(int k = a; k < iOpen; k++)
      {
         int m4, d4;
         LqFecha(g_time[k], m4, d4);
         if(m4 >= InpLiqDesde) { iIni = k; break; }
      }
   bool hay = false;
   if((InpLiqNiv == 0 || InpLiqNiv == 2) && iIni >= 0 && iIni < iOpen)
   {
      double hh = -1.0e300, ll = 1.0e300;
      for(int k = iIni; k < iOpen; k++) { if(g_h[k] > hh) hh = g_h[k]; if(g_l[k] < ll) ll = g_l[k]; }
      g_lqH[0] = hh; g_lqL[0] = ll; g_lqTam[0] = (hh - ll) / g_lqAtr; g_lqOn[0] = true; hay = true;
   }
   if((InpLiqNiv == 1 || InpLiqNiv == 2) && prevOk)
   {
      g_lqH[1] = pdH; g_lqL[1] = pdL; g_lqTam[1] = (pdH - pdL) / g_lqAtr; g_lqOn[1] = true; hay = true;
   }
   if(!hay) { g_lqEst = 4; return; }
   for(int v = 0; v < 2; v++)           // filtro de tamano del rango (por nivel)
      if(g_lqOn[v] && ((InpLiqRMin > 0.0 && g_lqTam[v] < InpLiqRMin) || (InpLiqRMax > 0.0 && g_lqTam[v] > InpLiqRMax)))
         g_lqOn[v] = false;
   g_lqEst = 1;
}

// Estado del dia de la vela i: una vez por dia, cuando ya abrio la sesion. Devuelve true si el dia es evaluable y queda algun nivel.
bool LqPrepararDia(const int i)
{
   int mm, dw;
   const int key = LqFecha(g_time[i], mm, dw);
   if(key != g_lqDia)                        // dia nuevo: se reinicia todo
   {
      g_lqDia = key;
      g_lqEst = 0;
      g_lqN = 0;
      g_lqHora = false;
      LqGuardar();
   }
   if(g_lqEst != 0) return g_lqEst == 1 && (g_lqOn[0] || g_lqOn[1]);
   if(mm < InpLiqAp) return false;           // todavia no abrio la sesion
   LqEvaluarDia(i);
   const int dig = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   if(g_lqEst == 2)
      Avisar("LIQUIDEZ: hoy NO se opera: falta la vela de apertura de las " + LqHM(InpLiqAp) + " (feriado, cierre anticipado o hueco en los datos).");
   else if(g_lqEst == 3)
      Avisar("LIQUIDEZ: hoy NO se opera: todavia no hay " + IntegerToString(InpLiqATRp + 1) + " sesiones de contado completas para el ATR diario.");
   else if(g_lqEst == 4)
      Avisar("LIQUIDEZ: hoy NO se opera: no hay rango previo ni sesion anterior completa.");
   else
   {
      string t = "LIQUIDEZ: dia armado, ATR diario " + DoubleToString(g_lqAtr, dig) + ".";
      if(g_lqOn[0]) t += " Rango previo " + DoubleToString(g_lqL[0], dig) + " - " + DoubleToString(g_lqH[0], dig) + " (" + DoubleToString(g_lqTam[0], 2) + " ATR).";
      if(g_lqOn[1]) t += " Dia anterior " + DoubleToString(g_lqL[1], dig) + " - " + DoubleToString(g_lqH[1], dig) + " (" + DoubleToString(g_lqTam[1], 2) + " ATR).";
      if(!g_lqOn[0] && !g_lqOn[1]) t += " Los rangos quedaron fuera del tamano pedido: no se opera.";
      else t += " Espera una barrida dentro de los primeros " + IntegerToString(InpLiqVent) + " minutos.";
      Avisar(t);
   }
   return g_lqEst == 1 && (g_lqOn[0] || g_lqOn[1]);
}

// Cierre forzado: a la hora elegida (o si la posicion quedo abierta de un dia anterior) se cierra todo a mercado. true = se pidio el cierre.
bool LqCierreHora(const int i)
{
   if(!HasPosition()) return false;
   int mm, dw;
   const int key = LqFecha(g_time[i], mm, dw);
   bool cerrar = (mm + PeriodSeconds() / 60 >= InpLiqCF);
   if(!cerrar)
      for(int k = PositionsTotal() - 1; k >= 0; k--)
      {
         if(PositionGetSymbol(k) != _Symbol || PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
         int m2, d2;
         if(LqFecha((datetime)PositionGetInteger(POSITION_TIME), m2, d2) != key) cerrar = true;
      }
   if(!cerrar) return false;
   g_lqHora = true;
   Avisar("CIERRE POR HORA: llego el cierre forzado de las " + LqHM(InpLiqCF) + " (hora de la bolsa). Se cierra la operacion a mercado.");
   CloseAll();
   return true;
}

// Barrida de un nivel hasta la vela i. Devuelve que paso EN la vela i: 1 = barrida valida confirmada, 2 = demasiado larga (ruptura), 3 = no volvio a tiempo,
// 4 = confirmada pero fuera del horario, 5 = volvio sin llegar a la barrida minima, 0 = nada. ext = extremo de la mecha (maximo para un nivel alto, minimo para uno bajo).
int LqBarrida(const bool alto, const double nivel, const int iOpen, const int i, double &ext)
{
   const int per = PeriodSeconds() / 60;
   int b = -1;
   ext = 0.0;
   for(int j = iOpen; j <= i; j++)
   {
      int mm, dw;
      LqFecha(g_time[j], mm, dw);
      if(b < 0)
      {
         if(mm >= InpLiqAp + InpLiqVent) return 0;                       // la ventana termino sin barrida
         if(alto ? (g_h[j] > nivel) : (g_l[j] < nivel)) { b = j; ext = alto ? g_h[j] : g_l[j]; }
         else continue;
      }
      else
         ext = alto ? MathMax(ext, g_h[j]) : MathMin(ext, g_l[j]);
      const double exc = alto ? (ext - nivel) : (nivel - ext);
      int ev = 0;
      if(exc > InpLiqBMax * g_lqAtr) ev = 2;
      else
      {
         const bool adentro = alto ? (g_c[j] <= nivel) : (g_c[j] >= nivel);
         if(adentro)
         {
            if(exc >= InpLiqBMin * g_lqAtr) ev = (mm + per >= InpLiqCF) ? 4 : 1;
            else { ev = 5; b = -1; }                                      // volvio, pero no llego a la barrida minima: el nivel sigue vivo
         }
         else if(j - b + 1 >= InpLiqVRet) ev = 3;
      }
      if(ev == 5) { if(j == i) return 5; continue; }
      if(ev != 0) return (j == i) ? ev : 0;
   }
   return 0;
}

// Evalua la ultima vela cerrada (i) como vela de confirmacion de una barrida. Se llama al abrir cada vela nueva, sin posicion abierta.
void LqEvaluar(const int i)
{
   const int per = PeriodSeconds() / 60;
   int mm, dw;
   const int key = LqFecha(g_time[i], mm, dw);
   if(dw == 0 || dw == 6) return;                                          // sabado y domingo no son dias de mercado
   if(mm < InpLiqAp) return;                                               // antes de la apertura
   const int cierreV = mm + per;                                           // minuto local en que cerro la vela
   if(!LqPrepararDia(i)) return;                                           // arma el dia (y avisa) una sola vez
   if(cierreV > InpLiqCF) return;                                          // despues del cierre forzado
   if(g_lqN >= InpLiqOps) return;                                          // ya se hicieron las operaciones del dia
   const int a = LqInicioDia(i);
   int iOpen = -1;
   for(int k = a; k <= i; k++)
   {
      int m2, d2;
      LqFecha(g_time[k], m2, d2);
      if(m2 == InpLiqAp) { iOpen = k; break; }
   }
   if(iOpen < 0) return;
   const int dig = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   // candidatas: nivel 0 (rango previo) y 1 (dia anterior); en cada uno primero el maximo (venta) y despues el minimo (compra); gana la primera que pasa el RR minimo
   int lado = 0, nivSel = -1;
   double extSel = 0.0, slSel = 0.0, rrSel = 0.0;
   bool hubo = false;
   for(int v = 0; v < 2 && lado == 0; v++)
   {
      if(!g_lqOn[v]) continue;
      for(int s = 0; s < 2 && lado == 0; s++)
      {
         const bool alto = (s == 0);
         const double nivel = alto ? g_lqH[v] : g_lqL[v];
         double ext;
         const int ev = LqBarrida(alto, nivel, iOpen, i, ext);
         const string quien = string(alto ? "BARRIDA DEL MAXIMO" : "BARRIDA DEL MINIMO") + " " + string(v == 0 ? "del rango previo " : "del dia anterior ") + DoubleToString(nivel, dig)
                              + " (vela de las " + LqHM(cierreV) + ", mecha hasta " + DoubleToString(ext, dig) + ")";
         if(ev == 2) { AvisarDia(quien + ": se paso del maximo permitido (es una ruptura), no se opera."); continue; }
         if(ev == 3) { AvisarDia("LIQUIDEZ: " + quien + ": no volvio a cerrar adentro a tiempo."); continue; }
         if(ev == 5) { AvisarDia("LIQUIDEZ: " + quien + ": volvio pero sin llegar a la barrida minima."); continue; }
         if(ev == 4)
         {
            if(g_lqFH != key) { g_lqFH = key; AvisarDia(quien + ": confirmada fuera del horario de entrada. No se opera."); }
            continue;
         }
         if(ev != 1) continue;
         hubo = true;
         const int ld = alto ? -1 : 1;
         const double px = (ld == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
         const double slp = alto ? ext + InpLiqSLM * g_lqAtr : ext - InpLiqSLM * g_lqAtr;
         const double d = ld * (px - slp);
         if(!(d > 0.0)) { AvisarDia(quien + ": descartada, el precio ya esta del lado equivocado del SL."); continue; }
         double td;
         if(InpLiqObj == 2) td = d * InpLiqRR;
         else
         {
            const double obj = (InpLiqObj == 1) ? (g_lqH[v] + g_lqL[v]) / 2.0 : (alto ? g_lqL[v] : g_lqH[v]);
            td = (ld == -1) ? (px - obj) : (obj - px);
         }
         double rr = td / d;
         if(InpLiqRRMax > 0.0 && rr > InpLiqRRMax) rr = InpLiqRRMax;
         if(!(rr >= InpLiqRRMin && rr > 0.0))
         {
            AvisarDia(quien + ": descartada por RR insuficiente (" + DoubleToString(rr, 2) + " < " + DoubleToString(InpLiqRRMin, 2) + ").");
            continue;
         }
         lado = ld; nivSel = v; extSel = ext; slSel = slp; rrSel = rr;
      }
   }
   if(lado == 0) return;
   const string quien2 = string(lado == -1 ? "TOMA DE LIQUIDEZ: VENTA tras barrer el maximo " : "TOMA DE LIQUIDEZ: COMPRA tras barrer el minimo ")
                         + string(nivSel == 0 ? "del rango previo" : "del dia anterior") + " (vela de las " + LqHM(cierreV) + ")";
   if(!DirectionAllows(lado)) { AvisarDia(quien2 + ": direccion no permitida, no se opera."); return; }
   if(!PassFilters(i, lado, true)) { AvisarDia(quien2 + ": descartada por los filtros. " + FiltrosTxt(i, lado, true)); return; }
   if(NewsBlockEntry(iTime(_Symbol, _Period, 0), iTime(_Symbol, _Period, 0))) return;
   if(PauseBlocks(i, lado)) { AvisarDia(quien2 + ": descartada, dentro del tiempo minimo tras una operacion perdedora."); return; }
   if(PauseWinBlocks(i, lado)) { AvisarDia(quien2 + ": descartada, dentro del tiempo minimo tras una operacion ganadora."); return; }
   const double px = (lado == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(WinRetraceBlocks(i, lado, px))
   {
      AvisarDia(quien2 + ": descartada, el precio todavia no retrocedio lo pedido desde la ultima ganadora.");
      return;
   }
   const double d = lado * (px - slSel);
   if(!AccountRulesOK(d)) return;
   g_curRR = rrSel;
   Avisar(quien2 + ": entrada a mercado, SL a " + DoubleToString(d, dig) + " del precio (mecha " + DoubleToString(extSel, dig) + "), TP a " + DoubleToString(d * rrSel, dig)
          + " (1:" + DoubleToString(rrSel, 2) + ").");
   if(MarketEntry(lado, d, slSel))
   {
      g_lqN++;
      LqGuardar();
   }
}
'''

_ON_TRADE_LQ = r'''      if(g_lqHora && motivo == DEAL_REASON_EXPERT) que = "CIERRE POR HORA (cierre forzado de la toma de liquidez)";
      g_lqHora = false;
'''


def generar_mq5_liquidez(cfg, simbolo: str, tf: str, lotes: float, veredicto: Optional[dict] = None, fecha: Optional[datetime] = None,
                         capital: float = 0.0, limite_pct: float = 10.0, nombre: str = "", usd_por_unidad_forzado: float = 0.0) -> str:
    """cfg: engine.Config con `liquidez` (ConfigLiq) tal como lo arma la pantalla. Mismos requisitos que generar_bot.generar_mq5 (veredicto que lo respalde)."""
    lq = getattr(cfg, "liquidez", None)
    if lq is None:
        raise ValueError("Este generador es solo para la estrategia de toma de liquidez (falta su configuracion).")
    cfg.validar()
    if lq.liq_tz not in ZONAS:
        raise ValueError(f"El bot solo conoce las zonas {', '.join(ZONAS)}: «{lq.liq_tz}» no esta (el backtest si la acepta, el bot no).")
    if lq.liq_atr_periodo > MAX_ATR_SESIONES:
        raise ValueError(f"El bot admite hasta {MAX_ATR_SESIONES} sesiones para el ATR diario.")
    per = gbr._PER_MIN.get(tf)
    if per is None:
        raise ValueError("Falta la temporalidad: elegí una en «Datos» o en «Remuestrear a».")
    if per > 60 or (lq.liq_cierre_contado - lq.liq_apertura) % per or lq.liq_ventana_min < per:
        raise ValueError(f"Con velas de {per} minutos no se pueden armar la sesion y la ventana de la apertura: usá M1 a M30 y que el contado dure un multiplo de la vela.")
    zona = ZONAS[lq.liq_tz]
    NOM, COR = _NOMBRES[zona], _CORTOS[zona]
    _una = gbr._una_base

    base = dataclasses.replace(cfg, liquidez=None, sl_modo="atr", sl_valor=1.0, salida_modo="rr", modo_senal="cruce", pullback_activo=False, reentrada_activa=False)
    txt = gb.generar_mq5(base, simbolo, tf, lotes, veredicto=veredicto, fecha=fecha, capital=capital, limite_pct=limite_pct,
                         nombre=nombre or f"Liquidez {COR}", usd_por_unidad_forzado=usd_por_unidad_forzado)

    # ---- todo lo que el bot escribe en el registro llega tambien al celular (antes de agregar el codigo propio, que ya usa Avisar/AvisarDia)
    txt = gbr._print_a_avisar(txt)

    # ---- cabecera y nombre
    txt = _una(txt, "Expert Advisor generado por la app de backtesting (cruce de EMAs)|", f"Expert Advisor de toma de liquidez en la apertura de {NOM}|", "titulo")
    txt = _una(txt, '#property description "Cruce de EMAs con filtros, SL/TP, pullback y proteccion de cuenta.',
               f'#property description "Toma de liquidez en la apertura de {NOM} con filtros, SL/TP y proteccion de cuenta.', "descripcion")
    obj_txt = {"extremo_opuesto": "TP en el extremo opuesto del rango", "mitad_rango": "TP en la mitad del rango", "rr": f"TP a 1:{gb._f(lq.liq_rr, 2)}"}[lq.liq_objetivo]
    cab = [f"// Toma de liquidez en la apertura de {NOM} {_hhmm(lq.liq_apertura)} (hora local) | direccion: {cfg.direccion} | niveles: {lq.liq_niveles} | lotes {gb._f(lotes, 2)}",
           f"// Barrida de {gb._f(lq.liq_barrida_min_atr, 3)} a {gb._f(lq.liq_barrida_max_atr, 3)} ATR diarios dentro de {lq.liq_ventana_min} min, vuelta a cerrar adentro en "
           f"{lq.liq_velas_retorno} velas; SL {gb._f(lq.liq_sl_margen_atr, 3)} ATR mas alla de la mecha; {obj_txt}; RR minimo {gb._f(lq.liq_rr_min, 2)}"
           + (f", tope {gb._f(lq.liq_rr_max, 2)}" if lq.liq_rr_max else "") + f"; {lq.liq_max_ops_dia} operacion(es) por dia; cierre forzado {_hhmm(lq.liq_cierre_forzado)}",
           "// Entrada: una vela CIERRA de vuelta dentro del nivel barrido; el bot entra a mercado apenas abre la vela siguiente (el backtest entra al cierre de esa vela: "
           "ver la guia, diferencias entre backtest y bot).",
           "// Todos los mensajes del registro de MT5 tambien llegan al celular (SendNotification); un mensaje repetido se manda una vez por dia."]
    txt = re.sub(r"^// .*\| direccion: .*\n// SL: .*\n", "\n".join(cab) + "\n", txt, count=1, flags=re.M)
    if f"Toma de liquidez en la apertura de {NOM}" not in txt.split("const bool            InpVerdictOK")[0].split("//----", 1)[1]:
        raise RuntimeError("Bot de liquidez: no se pudo reemplazar la cabecera.")

    # ---- magic propio
    txt = re.sub(r"(const long\s+InpMagic\s+= )\d+;", lambda m: f"{m.group(1)}{_magic_liquidez(cfg, simbolo)};", txt, count=1)

    # ---- inputs
    mapa = {"LQ_ZONA": str(zona), "LQ_AP": str(int(lq.liq_apertura)), "LQ_DESDE": str(int(lq.liq_rango_desde)), "LQ_CC": str(int(lq.liq_cierre_contado)),
            "LQ_CF": str(int(lq.liq_cierre_forzado)), "LQ_NIV": str(("rango_previo", "dia_anterior", "ambos").index(lq.liq_niveles)),
            "LQ_RMIN": gb._f(lq.liq_rango_min_atr, 4), "LQ_RMAX": gb._f(lq.liq_rango_max_atr, 4), "LQ_VENT": str(int(lq.liq_ventana_min)),
            "LQ_BMIN": gb._f(lq.liq_barrida_min_atr, 4), "LQ_BMAX": gb._f(lq.liq_barrida_max_atr, 4), "LQ_VRET": str(int(lq.liq_velas_retorno)),
            "LQ_SLM": gb._f(lq.liq_sl_margen_atr, 4), "LQ_OBJ": str(("extremo_opuesto", "mitad_rango", "rr").index(lq.liq_objetivo)), "LQ_RR": gb._f(lq.liq_rr, 4),
            "LQ_RRMIN": gb._f(lq.liq_rr_min, 4), "LQ_RRMAX": gb._f(lq.liq_rr_max, 4), "LQ_OPS": str(int(lq.liq_max_ops_dia)), "LQ_ATRP": str(int(lq.liq_atr_periodo))}
    inp = _INPUTS
    for k, v in mapa.items():
        inp = inp.replace(f"@@{k}@@", v)
    txt = _una(txt, "const int             InpDeviation      = 20;             // Deslizamiento maximo permitido (puntos)\n",
               "const int             InpDeviation      = 20;             // Deslizamiento maximo permitido (puntos)\n" + inp, "inputs")

    # ---- historia: ATR diario (N + 1 sesiones) y niveles del dia anterior
    txt = _una(txt, "   if(InpVpOn) n = MathMax(n, (int)((InpVpDays + 5) * 86400.0 / PeriodSeconds()) + 200);\n   return n;",
               "   if(InpVpOn) n = MathMax(n, (int)((InpVpDays + 5) * 86400.0 / PeriodSeconds()) + 200);\n"
               "   if(InpLiqOn) n = MathMax(n, (int)(((InpLiqATRp + 1) * 1.6 + 8.0) * 86400.0 / PeriodSeconds()) + 300);   // sesiones de contado anteriores del ATR diario\n"
               "   return n;", "historia")

    # ---- estado, AvisarDia y funciones
    txt = _una(txt, "bool V(const double x) { return x > -1.0e299; }\n", _GLOBALES + "\nbool V(const double x) { return x > -1.0e299; }\n", "globales")
    txt = _una(txt, "// ============================ indicadores =====================================\n",
               gbr._AVISAR_DIA + "\n// ============================ indicadores =====================================\n", "avisar_dia")
    txt = _una(txt, "void OnNewBar()\n{", _FUNCIONES + "\nvoid OnNewBar()\n{", "funciones")

    # ---- OnNewBar: cierre forzado al principio y señal de la liquidez en lugar del cruce de medias
    txt = _una(txt, "   ReTrack(i);                                 // reentrada: el cruce contrario o la caducidad terminan la tendencia\n",
               "   if(LqCierreHora(i)) return;                 // cierre forzado por hora (o posicion de un dia anterior)\n", "cierre_hora")
    ini = txt.index("   const int cr = CrossAt(i);\n   const bool conPullback")
    fin = txt.index("// ============================ eventos =====================================")
    cuerpo = txt[ini:fin]
    if not cuerpo.rstrip().endswith("}"):
        raise RuntimeError("Bot de liquidez: no se reconocio el final de OnNewBar.")
    txt = txt[:ini] + "   LqEvaluar(i);                               // toma de liquidez: ultima vela cerrada\n}\n\n" + txt[fin:]

    # ---- OnInit: validaciones y recuperacion del estado
    txt = _una(txt, "   if(InpExpectedSymbol != _Symbol)\n",
               "   {\n"
               "      const int perm = PeriodSeconds() / 60;\n"
               "      if(perm < 1 || perm > 60 || ((InpLiqCC - InpLiqAp) % perm) != 0 || InpLiqVent < perm)\n"
               "      {\n"
               "         Avisar(\"RECHAZADO: con velas de \" + IntegerToString(perm) + \" minutos no se pueden armar la sesion de contado y la ventana de la apertura.\");\n"
               "         return INIT_PARAMETERS_INCORRECT;\n"
               "      }\n"
               "      const datetime srvR = TimeTradeServer();\n"
               "      const double medidoR = MathRound((double)(srvR - TimeGMT()) / 3600.0);\n"
               "      const double esperadoR = InpServerOffset + ((InpServerDST && UsDstServidor(srvR) == 1) ? 1.0 : 0.0);\n"
               "      if(MathAbs(medidoR - esperadoR) > 0.01)\n"
               "      {\n"
               "         Avisar(\"RECHAZADO: el desfase del servidor (\" + DoubleToString(medidoR, 0) + \" h) no coincide con el del backtest (\" + DoubleToString(esperadoR, 0) + \" h): la apertura quedaria mal ubicada. Revisa el desfase en la app y regenera el bot.\");\n"
               "         return INIT_FAILED;\n"
               "      }\n"
               "   }\n"
               "   if(InpExpectedSymbol != _Symbol)\n", "init_validar")
    txt = _una(txt, "   g_dayKey = DayKeyNow();\n", "   g_dayKey = DayKeyNow();\n   LqCargar();                                    // fecha y operaciones del dia\n", "init_cargar")
    txt = _una(txt, '      Avisar(que + ". Operando con los parametros del backtest.");',
               '      Avisar(que + ". Toma de liquidez, apertura " + LqHM(InpLiqAp) + ", ventana " + IntegerToString(InpLiqVent) + " min, cierre forzado " + LqHM(InpLiqCF)\n'
               '             + " (hora de la bolsa). Operando con los parametros del backtest.");', "init_aviso")

    # ---- OnTradeTransaction: cierre por hora
    txt = _una(txt, "      g_salidaSenal = false;\n      g_beCerrar = false;\n", _ON_TRADE_LQ + "      g_salidaSenal = false;\n      g_beCerrar = false;\n", "ontrade")

    pend = re.findall(r"@@[A-Z_]+@@", txt)
    if pend:
        raise RuntimeError(f"Quedaron campos sin completar en la plantilla: {sorted(set(pend))}")
    if txt.count("{") != txt.count("}"):
        raise RuntimeError("Bot de liquidez: llaves desbalanceadas.")
    return txt
