# Pendientes del proyecto

## Para desarrollar (nuevos)
1. ~~**Filtro de tendencia mayor.**~~ Hecho (dos filtros con SMA, temporalidad elegible). Queda probarlo en la app y en MetaEditor. Detalle original: Operar una señal de M5 solo si M15 y H1 (o H4) apuntan en el mismo sentido.
   - Definir: qué cuenta como tendencia (precio vs media o cruce de medias), qué temporalidades se pueden elegir, usar solo la última vela cerrada de cada temporalidad (sin mirar el futuro).
   - Backtest: armar M15/H1/H4 a partir de M5. Bot: leer esas velas con `iMA` o `CopyRates`.
   - Medirlo con la ablación: tiene que mejorar la expectativa, no solo el win rate.
2. **SL por cruce de ADX.** Salir de la operación cuando el ADX cruza un nivel.
   - Definir: qué cruce dispara la salida (ADX bajando de un nivel, cruce de +DI/−DI en contra, o las dos), si reemplaza al SL fijo o convive con él, y que salga al cierre de la vela del cruce (como la salida por señal).
   - Bot: calcular el ADX y chequear la condición en cada vela cerrada.
3. ~~**Breakeven.**~~ **HECHO (primera versión).** Activación en múltiplos de R, US$ fijos o % del camino al TP; el SL pasa a la entrada más un nivel en R o US$ (mínimo 0). Por tick en el bot; en el backtest, peor caso dentro de la vela. Cierre «BE» neutro para win rate, RR, rachas y pausas, pero su dinero entra a balance, equity y expectativa. Sección «Breakeven» en los resultados, paso «+ Breakeven» en la ablación y casilla opcional «el breakeven también activa la pausa tras pérdida» (apagada). Queda probarlo en la app y compilar el bot en MetaEditor.
   - Límite conocido: el anillo «% TP vs. equilibrio» y la probabilidad de ventaja de la conclusión cuentan solo TP y SL (suponen un pago fijo); con breakeven son una aproximación. Se podría recalcularlos.
4. ~~**Volume profile.**~~ **HECHO** (cerrado por el usuario). Perfil de N días CE(S)T, volumen de ticks, escalón editable, reglas A/B/C, también en el bot. Queda probar la compilación del bot en MetaEditor.
   *Ideas sueltas, sin fecha (no son pendientes):* toma de liquidez (barrida de máximos o mínimos con cierre de vuelta en 1 a 3 velas), nodos de bajo volumen como filtro y niveles del perfil como SL o TP.

5. ~~**Cierre parcial.**~~ **HECHO (primera versión).** Menú 3 (entre TP y Breakeven), motor, resultados («Cierre parcial», win rate por resultado) y bot MQL5 (por tick, variables globales, push). Queda probarlo en la app y compilar el bot en MetaEditor. No se hizo MFE / MAE (se descartó a pedido).

6. ~~**Consistencia en los retiros + sugerencia de lotaje y RR.**~~ **HECHO (primera versión).** Campo «Consistencia» en «Lotaje y dinero» (junto al objetivo de retiro), umbral dinámico en el motor, columnas en «Ver cada retiro», sección «Lotaje y RR para la consistencia». Queda probarlo en la app con tus datos reales. Pendiente de diseño: no hay tope de ganancia diaria en el bot ni consistencia en la versión teórica «Objetivo y retiros» (la que se ve sin simular la cuenta).

## Decisiones abiertas
- **Piso trailing después de un retiro.** Hoy se mantiene en el máximo anterior y, con retiros, la cuenta puede quedar sin margen para operar (ahora hay un aviso). Decidir si se recalcula el piso o se deja como está.

## Postergados por pedido
- Filtro de noticias (FX Street u otra fuente).
- Renombrar la carpeta del proyecto.
- (hecho) Neutralizar los textos "FTMO".
- Problema del scroll de la barra lateral.
- Análisis de volatilidad por hora.
- Selector de perfiles de broker (Instant Funding, Goat, etc.). No se quiere por ahora.

## Para probar de tu lado (no se pudo en el entorno de desarrollo)
- Streamlit (parcial): casilla «Cierre parcial (opcional)» y su «⚙ Parámetros» en el menú 3, el texto con los lotes reales y la sección «Cierre parcial» de los resultados. MetaEditor: que compile el bot con `ManageParcial` y los inputs `InpPar…`; probar en el Probador que cobra el parcial una sola vez.
- Streamlit: menús 4 a 7 reordenados, acordeón de filtros (botón «⚙ Parámetros»), líneas divisorias en Gestión de riesgo, sección «Retiros de la cuenta» (monto ideal, retiro sugerido, aviso «sin margen»), gráfico de equity con la zona de out-of-sample, portada.
- MetaEditor: que el bot compile con la pausa tras ganancia/pérdida, el sentido, el retroceso y el vencimiento, el Volume Profile y el breakeven (modificar el SL de la posición abierta, distancia mínima del broker, cierre inmediato si el precio ya volvió al nivel).
- Streamlit (breakeven): el control en el menú 3, la casilla en el menú 9 y la sección «Breakeven» de los resultados.
- Streamlit (menú 3 en acordeón): los bloques Pullback, SL, TP y Breakeven con «⚙ Parámetros». Streamlit (menú 6): el recorte de horario por sesión (casilla, Desde/Hasta, equivalencia local, aviso si cae fuera de la sesión).
- Streamlit (portada): el cartel rojo de cambio de horario (marzo completo: Londres / NY; 20 al 31 de octubre: Londres; 1 al 7 de noviembre: NY). Hoy (8/11) no se ve; para verlo antes hay que probar con una fecha dentro de esas ventanas.
- Streamlit (fin de semana): casilla «Mantener posición el fin de semana» al final del menú 8, la hora opcional del viernes (14:00 ART por defecto) y la sección «Fin de semana» de los resultados.
- MetaEditor: que compile el bot con `ManageFinde`, `FindeBloqueaEntrada` y los inputs `InpFinde…` (el viernes 16:59 de Nueva York cierra posiciones y cancela pendientes).
- MetaEditor: que compile el bot con los inputs de recorte por sesión (`Inp...Corte`, `...CIni`, `...CFin`).

## Auditoria (chequeo exhaustivo) - cambios que alteran resultados
- Pullback con SL en ATR o %: la distancia del SL usa la vela anterior al llenado (la que conocia la orden), no la vela del llenado (miraba el futuro).
- Pullback con reglas de cuenta: el limite diario se evalua en el dia del llenado, no en el de la señal.
- Mejor/peor dia (resumen y exportacion IA) usa el dia de Europa Central, igual que los limites de la cuenta.
- Veredicto con cierre parcial: PARC_SL cuenta como operacion cerrada.
- Limites conocidos sin corregir: semilla del ADX vs MT5, %equilibrio ignora BE/parcial, DST aproximado por dia, operacion abierta en medianoche no se reevalua contra el nuevo limite diario, ultima vela incompleta de MT5, duplicados en CSV, LIM ignora ganancia parcial cobrada.

## Reentrada (nueva)
- Hecha: motor, pantalla (menú 3), resultados, guía, bot MQL5 y tests (test_reentrada.py, test_reentrada_bot.py).
- A probar por el usuario: con datos reales, comparar con y sin reentrada (también fuera de muestra); compilar el bot en MetaEditor y probarlo en el probador de estrategias (la lógica de ReAttempt no se pudo simular acá, solo el ADX/DI y la confirmación).
- Hecho después: SL, TP (R:R) y lotaje propios de la reentrada (lote recalculado a igual riesgo, tope de lotaje; motor, pantalla, bot y tests: test_reentrada_propia.py). A probar: en MT5 el lote y el R:R de una reentrada abierta se guardan en variables globales y se restauran al reiniciar el bot; el volumen real depende del paso/mínimo del broker.
- Ideas aparte (no hechas): TP propio en dólares fijos, apilar posiciones, aviso en pantalla cuando se activan dos filtros que se solapan.

## Valor del tick mal informado (Funding Pips)
- Hecho: la app (data.corregir_tick_value) y el bot (UsdPerUnit) usan el tamaño del contrato para forex/CFD con beneficio en la moneda de la cuenta; avisan si el tick value informado no cuadra. test_tick_value.py.
- A confirmar con el usuario: si la comision de 5 USD por lote es por lado o ida y vuelta (la app carga la comision por lote y por operacion completa).

## Datos: hora, calidad y valor por unidad (agregado)
- Hecho: corrección de hora (hasta 2 tramos, apagada), aviso de salto de huso, velas sospechosas (aviso + excluir opcional), campo para forzar el valor por 1,00 de precio (app y bot). test_datos_calidad.py, test_tick_value.py.
- A probar por el usuario con datos reales de Funding Pips: que el aviso detecte el salto del 2025-03-09 y que tras corregir ya no avise; comparar la corrida con y sin corrección (esperado: 192 operaciones / +96,3R con corrección en la configuración que me pasó).
- Límite conocido: el umbral de volumen para las velas sospechosas es 5x la mediana de su hora (no 10x) porque el patrón de minuto ya filtra las noticias; ajustable en data.velas_sospechosas.
- Cierre por tiempo (hecho): motor, pantalla, informe, export para IA, ablación, bot y tests (test_tstop.py). A probar en MT5: la vela en que se evalúa en entradas por orden límite (una más que a mercado), el cierre a mercado y el aviso «CIERRE POR TIEMPO»; el motor decide con el cierre de la vela N y el bot con el cierre de la última vela cerrada más el spread actual, así que pueden diferir por una fracción de punto en el umbral.
- Trading de noticias (hecho): módulo noticias.py, motor (regla 1: descarte de señales, reentradas y órdenes límite; regla 2: cierre antes de la ventana), pantalla en el menú 8, sección de resultados, informe, export para IA, ablación, bot y tests (test_noticias.py, con paridad en g++ de las ventanas y del cierre). A probar por el usuario con datos reales: que con la detección en velas y N=5 salgan ~135 operaciones / ~140,0 R (sin regla 2) y ~140,4 R con regla 2 (−0,5 R, 2 cierres); compilar el bot en MetaEditor y probarlo en demo con el calendario real.
- Límites conocidos de noticias: (1) la detección en velas es a posteriori (sesgo optimista frente al calendario real); (2) solo cubre operaciones abiertas cerca de la noticia: si Funding Pips también excluye las ganancias de operaciones CERRADAS dentro de ±5 min, haría falta cerrar todas las posiciones antes de la noticia (no está hecho); (3) el bot cierra con el último cierre de vela y el spread actual, el motor con el spread de la vela, y el bot además evalúa a nivel de tick (red de seguridad), así que puede cerrar alguna operación más que el backtest; (4) en el probador de estrategias de MT5 el calendario no existe y el filtro se apaga solo; (5) no hay script para exportar el calendario a CSV (se puede agregar si hace falta).

## Reversión a la media (en curso, por fases)
- Fase 1 (hecha): reversion.py (variantes A y B, riesgo fijo en US$, horario/cierre por tiempo/breakeven propios, ajuste y verificación por fechas, ablación), parámetros gated tp_dist / vu_sig en engine.simular (apagados = resultados idénticos: test_golden_ema.py), menú 10 en las páginas EMA y SMA (Costos pasó a 11 y Control de sobreajuste a 12), sección de resultados, informe para IA y guía. test_reversion.py.
- Pendiente: Fase 2 (cartera: una posición por estrategia, nunca opuestas, reglas de cuenta compartidas, «la EMA manda», informe de cartera con correlación mensual) y Fase 3 (bot MQL5 de la reversión y reglas de cartera en el bot).
- A probar por el usuario: la pantalla del menú 10 (no se pudo correr Streamlit acá); con la variante B y TP en el punto medio de ayer el R:R es muy alto con SL ajustado (en datos sintéticos ~13): conviene mirarlo con datos reales y, si hace falta, usar R:R fijo o discutir un tope.
- No hecho: azar de referencia (aleatorizar entradas) para la reversión; el breakeven de la reversión solo admite múltiplos de R.

## Walk-forward (WFA) — descartado por ahora
- Se evaluó y se dejó sin hacer: con ~135 operaciones y la configuración fija, el análisis por ventanas móviles sería muy ruidoso y aportaría poco frente al resultado por año y por mes que ya existe.
- Retomar si se ajustan más parámetros (por ejemplo los de la reversión): ahí un WFA con reoptimización (ventanas de ajuste y verificación, eficiencia OOS/IS, estabilidad de parámetros) sí agrega información.
- Idea relacionada no hecha: remuestreo (bootstrap) o permutación de las operaciones para estimar el peor drawdown posible.

## Backtester Ruptura (rango de apertura de NY) — por tramos
- Tramo 1 (hecho): ruptura.py (rango, señales, embudo, estadísticas), parámetros gated `hcierre` y `grupo` en engine.simular, `Config.ruptura`, página `app_backtest_ruptura.py` (menú 3 propio, sección «Rango de apertura»), tarjeta en la portada (reemplaza a «Generar bot (.mq5)», que no hacía nada), veredicto e informe para IA, ablación «Ruptura sola», test_ruptura.py, test_ruptura_ui.py y test_golden_sma.py (EMA y SMA idénticos).
- Tramo 2 (hecho): `generar_bot_ruptura.py` (parte del bot de EMA generado y cambia solo lo de la ruptura con reemplazos anclados; `generar_bot.py` no se toca), botón «Generar bot» habilitado en la página de Ruptura, todos los mensajes del registro de MT5 también por push (`AvisarDia`: uno por día por mensaje repetido), estado del día en variables globales, cierre forzado «CIERRE POR HORA», guía con las diferencias backtest–bot, test_ruptura_bot.py (contenido del código y paridad con el backtest compilando con g++ contra un stub: validez del día, tamaño, vela de señal, SL, TP, cierre forzado, segunda entrada, reinicio, cambio de hora de EE.UU.).
- Bolsas (hecho): selector Nueva York / Londres / Tokio (`ConfigRup.bolsa`, horarios por defecto editables, conversión a hora Argentina debajo del rango y del horario), motor y bot con zona propia y magic distinto; tests de paridad bot-backtest con Londres y Tokio en los cambios de hora. A probar: que los horarios por defecto de Londres y Tokio sean los que querés y los datos reales de GER40 y Nikkei (velas dentro de la ventana de cada bolsa, desfase del servidor).
- No hecho: comparación contra el azar para la ruptura (no hay un azar comparable).
- A probar por el usuario: la pantalla completa de la página de Ruptura en Streamlit real (no se pudo correr Streamlit acá; se ejecutó con un Streamlit simulado que solo detecta errores de Python), el clic en la tarjeta de la portada, el resultado con datos reales M5 de un índice (por ejemplo US30), que el rango de las 9:30 NY coincida con el gráfico de MT5 (desfase del servidor) y los días sin vela de apertura.
- A probar por el usuario (bot): que compile en MetaEditor (F7) sin errores ni advertencias nuevas (se compiló con g++ contra un stub de MQL5, no con MetaEditor); el probador de estrategias de MT5 en M5 con datos de ticks reales (comparar rango, entradas y cierre por hora con la app); las notificaciones push en el celular (MetaQuotes ID configurado) y que no lleguen en exceso; el cierre forzado con una posición abierta; un reinicio del terminal a mitad del día (variables globales `BOT<magic>_RUP...` con F3).

## Menús anchos (idea A)
- Hecho: `menu_ancho.py` (CSS + script), conectado en `app.py` (interruptor «Menús anchos» en el botón de Estilo) y `ui_estilo.py`. Al abrir cualquier menú de la barra lateral se despliega un panel hacia la derecha, sobre los resultados, con los campos en columnas; se cierra con «✕ Cerrar», Esc o tocando fuera.
- No se pudo probar en Streamlit real (no está instalado acá): solo contra una página que imita su estructura, en Chromium. A probar por el usuario: que el panel se vea bien en cada página (EMA, SMA, Ruptura, Sesiones), que las listas desplegables y los botones «⚙ Parámetros» funcionen dentro del panel, el reparto en columnas de los menús largos y el modo noche. Si algo se ve mal, apagá «Menús anchos» y avisame qué menú.

## Backtester Liquidez (toma de liquidez en la apertura)
- Hecho: `liquidez.py` (ConfigLiq con los campos `liq_*`, presets Nasdaq 100 / DAX / Nikkei, niveles de rango previo y día anterior, ATR diario de sesiones de contado cerradas, barrida mínima y máxima, retorno en N velas, SL, tres objetivos con RR mínimo y tope `liq_rr_max`, cierre forzado, máximo de operaciones por día, embudo y estadísticas), `Config.liquidez` y el modo `grupo.cualquiera` / `tp_dist` por señal en el motor (apagado = EMA, SMA y ruptura idénticos), azar equivalente (entrada al azar en la misma ventana, SL y RR sacados de las operaciones reales), veredicto e informe para IA (columnas extra en operaciones.csv), página `app_backtest_liquidez.py`, tarjeta en la portada (la portada pasó a tres filas), `generar_bot_liquidez.py` y tests (`test_liquidez.py`, `test_liquidez_bot.py` con paridad en g++ contra un stub, `test_liquidez_ui.py`).
- No hecho: confirmación por «estructura» (haría falta `liq_swing_velas`); fase 2 (tres instrumentos en una misma cuenta); ablación específica de la liquidez.
- A probar por el usuario: la pantalla completa en Streamlit real (no se pudo correr acá), guardar y cargar una configuración real de esta página, que compile el bot en MetaEditor (se compiló con g++ contra un stub), el probador de estrategias de MT5, las notificaciones push, y datos reales M5 (símbolos `.cash`, horarios reales de la bolsa del broker, desfase del servidor, feriados y cierres anticipados).
- Límites conocidos: (1) el ATR diario del bot usa la historia que carga el gráfico (≈ N + 1 sesiones más márgen); (2) el bot entra a la apertura de la vela siguiente, el backtest al cierre; (3) la sesión del día anterior solo es nivel si está completa; (4) el bot solo reconoce las zonas Nueva York, Londres, Tokio y Berlín; (5) con velas de más de 60 minutos no se puede armar la sesión.

## Backtester Reversión diaria (Connors) — NDX100 y oro
- Hecho: `reversion_diaria.py` (velas diarias desde M5, indicadores sin mirar el futuro, simulador propio con SL k×ATR vela por vela, gap a la apertura, swap por noches con día triple, regla de fin de semana, lote por riesgo, reglas de cuenta reimplementadas, azar, tramos, grilla de 81), `informe_reversion_diaria.py` (.zip con informe.md + operaciones.csv + resultados_por_tramo.csv), página `app_backtest_reversion_diaria.py`, tarjeta en la portada y entrada en el menú, `generar_bot_reversion_diaria.py`, y tests (`test_reversion_diaria.py`, `test_reversion_diaria_bot.py` con paridad g++ contra el stub, `test_reversion_diaria_ui.py`).
- Desvío del diseño: página y módulo separados; NO se modificó `app_backtest.py`, `engine.py`, `reversion.py`, `metrics.py`, `veredicto.py` ni `exportar_ia.py` (se reutiliza `veredicto.evaluar_veredicto` tal cual).
- Límites del bot: solo entrada «a la hora de decisión» (entra a mercado en la apertura de la vela siguiente); sin TP; el swap no entra en el bot; el jueves anterior a un viernes feriado no se cierra por fin de semana; el control del desfase del servidor se saltea en el probador; hace falta mucha historia M5 (≈130.000 velas para SMA 200 en oro); solo zonas Nueva York, Londres, Tokio y Berlín; velas del gráfico de 1 a 60 minutos.
- Reglas de cuenta no soportadas (error claro): pausa tras ganancia, retiros/consistencia, breakeven, parcial, reentrada, pullback.
- A probar por el usuario: la pantalla en Streamlit real (solo se corrió con un Streamlit simulado), que el bot compile en MetaEditor (F7; se probó con g++ contra un stub), el probador de estrategias de MT5, push al celular, datos reales M5 (¿incluyen la noche? cambia la cantidad de gaps; para oro, el corte 17:00 NY), valores reales de swap y rollover del broker, la entrada «apertura siguiente» (solo backtest), y el azar y la grilla con datos reales.
