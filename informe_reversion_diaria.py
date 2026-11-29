"""Informe .zip de la reversion diaria: informe.md + operaciones.csv + resultados_por_tramo.csv (mismo formato que las otras paginas)."""
from datetime import date

import numpy as np
import pandas as pd

import exportar_ia as xia
from exportar_ia import _tabla, _clave_valor, _v
import reversion_diaria as rdm


def _params(rd) -> dict:
    p = {"Sesión": f"{rdm.hhmm(rd.rd_inicio)} + {rd.rd_largo} min ({rd.rd_tz})", "Decisión": f"vela que cierra {rd.rd_antes_min} min antes del fin de la sesión",
         "Entrada": "a la hora de decisión (cierre provisional del día)" if rd.rd_entrada == "decision" else "apertura de la sesión siguiente (señal con el día cerrado)",
         "Tolerancia de velas completas": rd.rd_tolerancia, "Filtro de tendencia": f"cierre {'>' if True else '<'} SMA({rd.rd_sma_tend}) (largos)",
         "Setup": {"rsi": f"RSI(2) < {rd.rd_rsi_umbral:g}", "ibs": f"IBS < {rd.rd_ibs_umbral:g}", "bajistas": f"{rd.rd_k_bajistas} cierres bajistas seguidos"}[rd.rd_setup],
         "Confirmación SMA(5)": rd.rd_conf_sma5, "Cortos": rd.rd_cortos,
         "Salida por SMA": f"cierre > SMA({rd.rd_sma_salida})" if rd.rd_salida_sma else "no", "Salida por RSI(2)": f"> {rd.rd_rsi_salida:g}" if rd.rd_salida_rsi else "no",
         "Máximo de días abierta": rd.rd_dias_max, "SL (obligatorio)": f"{rd.rd_sl_k:g} × ATR({rd.rd_atr_n}) diario", "TP en R": rd.rd_tp_r or "sin TP",
         "No mantener el fin de semana": rd.rd_no_mantener, "Swap largo / corto (US$ por lote por noche)": f"{rd.rd_swap_largo:g} / {rd.rd_swap_corto:g}",
         "Triple (día de la semana, 0 = lunes)": rd.rd_triple_dia, "Rollover": f"{rdm.hhmm(rd.rd_roll_min)} ({rd.rd_roll_tz})",
         "Lote": f"fijo {rd.rd_lotes:g}" if rd.rd_lote_modo == "fijo" else f"riesgo fijo US${rd.rd_riesgo_usd:g} por operación",
         "US$ por 1,00 de precio y por lote": rd.rd_vu_lote, "Comisión por lote": rd.rd_comision_lote}
    return p


def informe(r: dict, cfg, rd, simbolo: str, meta: dict, veredicto: dict = None, grilla: pd.DataFrame = None, nombre_app: str = "ACPTester"):
    """Devuelve (informe.md, operaciones.csv, resultados_por_tramo.csv)."""
    t = r["tabla"]
    tr = r["trades"]
    L = [f"# {nombre_app}: reversión diaria (estilo Connors), {simbolo}", "",
         f"Generado el {date.today():%Y-%m-%d}. Velas de {meta.get('tf', 'M5')} → días armados con la sesión indicada. "
         f"Datos: {meta.get('desde', '')} a {meta.get('hasta', '')}.", ""]
    if veredicto:
        L += ["## Veredicto", f"**{veredicto['titulo']}**", "", veredicto.get("siguiente_paso", ""), ""]
        L += ["| Control | Estado | Detalle |", "|---|---|---|"] + [f"| {n} | {e} | {d} |" for e, n, d in veredicto["checks"]] + [""]
        for nota in veredicto.get("notas", []):
            L.append(f"- {nota}")
        L.append("")
    L += ["## Estrategia y parámetros", _clave_valor(_params(rd)), "",
          "Las señales se calculan con la vela M5 de decisión (cierre provisional del día) y la entrada es a ese mismo precio más el spread; "
          "nunca se usa el cierre final del día. Los indicadores diarios (SMA, RSI de Wilder, ATR de Wilder) salen de días cerrados. "
          "Una vela que abre más allá del SL cierra al precio de apertura (gap).", "",
          "## Resultados por tramo", _tabla(t[[c for c in ("resueltas", "TP", "SL", "abiertas", "exp_R", "exp_R_sinswap", "R_total", "maxDD_R", "racha_SL", "azar_exp_R", "mejor_que_%azar",
                                                           "cruces", "tomados", "ignoradas") if c in t.columns]], 3, "tramo"), "",
          "exp_R es el resultado neto en R (con spread, costo extra, comisión y swap). exp_R_sinswap es lo que se compara con el azar (que no incluye swap).", ""]
    pr = r.get("propias", {})
    if pr:
        L += ["## Métricas propias", _tabla(pd.DataFrame({k: {x: v for x, v in m.items() if x != "por_motivo"} for k, m in pr.items()}).T, 3, "tramo"), "",
              "Cierres por motivo (tramo Todo): " + _v(pr.get("Todo", {}).get("por_motivo", {})), ""]
        g = pr.get("Todo", {})
        L += [f"- Operaciones cerradas por gap: **{g.get('gap_n', 0)}**; pérdida de más por el gap: {g.get('gap_extra_R', 0):.2f} R (≈ US${g.get('gap_extra_usd', 0):.0f}).",
              f"- Noches abiertas: {g.get('noches', 0)}; swap total US${g.get('swap_total', 0):.2f} (por operación US${g.get('swap_por_op', float('nan')):.2f}); "
              f"tiempo con posición abierta {g.get('pct_tiempo', 0):.1f}% de las velas; días promedio abierta {g.get('dias_prom', float('nan')):.2f}.", ""]
    L += ["## Embudo de días", _clave_valor(r["embudo"]), "", "## Señales y descartes", _clave_valor(r["contadores"]), ""]
    if r.get("cuenta"):
        L += ["## Reglas de cuenta", _clave_valor({k: v for k, v in r["cuenta"].items() if not isinstance(v, list)}), ""]
    if len(r.get("por_anio", [])):
        L += ["## Resultados por año", _tabla(r["por_anio"], 3, "año"), ""]
    if grilla is not None and len(grilla):
        L += ["## Grilla de robustez (81 combinaciones, cada una cuenta como una prueba)", _tabla(grilla.sort_values(["estable", "exp_R_OOS"], ascending=False).head(40), 3), "",
              f"Celdas estables: {int(grilla['estable'].sum())} de {len(grilla)}. Una celda es estable si gana in-sample y out-of-sample y la mayoría de sus vecinas también: "
              "importa la zona, no el mejor valor aislado.", ""]
    if r.get("avisos"):
        L += ["## Avisos"] + [f"- {a}" for a in r["avisos"]] + [""]
    L += ["## Qué no cubre", "- Las noticias solo bloquean entradas (no cierran posiciones abiertas).",
          "- Las reglas de cuenta cuentan el balance realizado; el piso se controla con el límite de pérdida al entrar.",
          "- El swap y el rollover son los que se cargaron: el del broker real puede diferir.", ""]
    ops = tr.copy()
    if len(ops):
        for c in ("fecha_entrada", "fecha_salida"):
            if c in ops:
                ops[c] = ops[c].astype(str)
    csv_ops = ops.to_csv(index=False)
    csv_res = t.reset_index().to_csv(index=False)
    return "\n".join(L), csv_ops, csv_res


def zip_informe(md, ops, res):
    return xia.zip_informe(md, ops, res)
