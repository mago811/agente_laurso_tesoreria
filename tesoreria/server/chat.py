"""Panel «Hablar con el agente»: respuestas sobre los casos a partir de la base local, sin LLM.

Las consultas del panel tocan datos derivados del Excel (importes, filas, motivos) y al LLM en la nube solo
puede ir el comprobante (spec, respuesta a Seguridad). Por eso el chat reconoce consultas frecuentes por
palabras clave y responde con plantillas; lo demás recibe la lista de consultas disponibles.
Respuestas en español de España, registro formal.
"""
from __future__ import annotations

import re
import unicodedata

from data.db import Repositorio
from graph.state import Status
from server.consultas import ETIQUETA_ESTADO, ETIQUETA_MEDIO, kpis
from servicedesk.motivos import FIRMA

MAX_LISTADO = 15

AYUDA = (
    "Puedo responderle sobre los casos que gestiono. Pruebe con:\n"
    "· «resumen» — totales por resultado\n"
    "· «¿qué requiere revisión?» — escalados, conflictos y errores\n"
    "· «pendientes» — pagos que esperan actualización de movimientos o cartera\n"
    "· «echeqs» — pedidos recibidos por eCheq\n"
    "· «conflictos» — marcas a revisar\n"
    "· «estado del ticket T-1003» — detalle de un caso\n"
    "· «¿cuándo es el próximo ciclo?»"
)


def _normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sin_tildes.casefold()


def _motivo_corto(motivo: str | None, largo: int = 140) -> str:
    texto = " ".join((motivo or "").replace(FIRMA, "").split())
    return texto if len(texto) <= largo else texto[: largo - 1] + "…"


def _listado(repo: Repositorio, estados: tuple[str, ...], titulo: str, vacio: str) -> str:
    filas = repo.listar_casos(estados)
    if not filas:
        return vacio
    lineas = [f"{titulo} ({len(filas)}):"]
    for c in filas[:MAX_LISTADO]:
        lineas.append(f"· {c['ticket_id']} — {ETIQUETA_ESTADO.get(c['estado'], c['estado'])}"
                      + (f" · {c['veredicto']}" if c["veredicto"] else "")
                      + (f": {_motivo_corto(c['motivo'], 90)}" if c["motivo"] else ""))
    if len(filas) > MAX_LISTADO:
        lineas.append(f"… y {len(filas) - MAX_LISTADO} más en la tabla del panel.")
    return "\n".join(lineas)


def _detalle(c: dict) -> str:
    lineas = [f"Ticket {c['ticket_id']}: {ETIQUETA_ESTADO.get(c['estado'], c['estado'])}."]
    if c.get("medio_pago"):
        lineas.append(f"Medio: {ETIQUETA_MEDIO.get(c['medio_pago'], c['medio_pago'])}.")
    if c["veredicto"]:
        lineas.append(f"Veredicto: {c['veredicto']}" + (f" · acción: {c['accion']}" if c["accion"] else "") + ".")
    if c["motivo"]:
        lineas.append(f"Motivo: {_motivo_corto(c['motivo'], 400)}")
    if c["confirmado_en_ticket"]:
        lineas.append(f"Pago confirmado anteriormente en: {c['confirmado_en_ticket']}.")
    lineas.append(f"Recibido: {c['recibido_en']} · última actualización: {c['actualizado_en']}.")
    return "\n".join(lineas)


def _resumen(repo: Repositorio) -> str:
    k = kpis(repo)
    if not k["total"]:
        return "Todavía no he procesado ningún pedido."
    return (
        f"He gestionado {k['total']} pedidos: {k['aprobados']} aprobados y {k['rechazados']} rechazados "
        f"({k['duplicados']} por duplicado, {k['no_figura']} porque el pago no figura, {k['ilegibles']} por "
        f"comprobante ilegible).\n"
        f"Requieren a Tesorería: {k['escalados']} escalados ({k['dudosos']} dudosos), {k['conflictos']} en conflicto "
        f"y {k['errores']} con error técnico.\n"
        f"En espera de la carga del Excel: {k['pendientes']} · sin comprobante: {k['sin_comprobante']}."
    )


def _ciclo(estado_ciclo: dict) -> str:
    partes = []
    ultimo = estado_ciclo.get("ultimo_ciclo")
    if ultimo:
        d = ultimo.get("detalle") or {}
        if ultimo["evento"] == "CICLO":
            partes.append(f"La última corrida terminó el {d.get('fin', ultimo['ts'])}: {d.get('tickets', 0)} tickets "
                          f"en cola, {d.get('procesados', 0)} procesados y {d.get('errores', 0)} con error.")
        elif ultimo["evento"] == "CICLO_FALLIDO":
            partes.append(f"La última corrida ({ultimo['ts']}) falló; se reintentará en la próxima hora.")
        else:
            partes.append(f"La última corrida programada ({ultimo['ts']}) se omitió porque ya había otra en curso.")
    else:
        partes.append("Todavía no se ha ejecutado ninguna corrida.")
    if estado_ciclo.get("en_curso"):
        partes.append("Ahora mismo hay una corrida en curso.")
    proxima = estado_ciclo.get("proxima_corrida")
    partes.append(f"La próxima corrida programada es el {proxima}." if proxima
                  else "No hay ninguna corrida programada en este momento.")
    return " ".join(partes)


def _ticket_citado(repo: Repositorio, mensaje: str) -> tuple[str | None, dict | None]:
    """Busca en el mensaje un identificador de ticket con caso registrado."""
    candidato = None
    for token in re.findall(r"#?([A-Za-z0-9][\w./-]*\w|\d+)", mensaje):
        if not any(ch.isdigit() for ch in token):
            continue
        for variante in (token, token.upper()):
            caso = repo.caso(variante)
            if caso:
                return variante, caso
        candidato = candidato or token
    return candidato, None


def responder(repo: Repositorio, mensaje: str, estado_ciclo: dict | None = None) -> str:
    texto = _normalizar(mensaje)
    if not texto.strip():
        return AYUDA
    ticket, caso = _ticket_citado(repo, mensaje)
    if caso:
        return _detalle(caso)
    if ticket and "ticket" in texto:
        return f"No consta ningún caso con el ticket {ticket}."
    if "echeq" in texto:
        echeqs = [c for c in repo.listar_casos() if c.get("medio_pago") == "ECHEQ"]
        if not echeqs:
            return "No hay pedidos de eCheq registrados todavía."
        lineas = [f"Pedidos con eCheq ({len(echeqs)}):"]
        for c in echeqs[:MAX_LISTADO]:
            lineas.append(f"· {c['ticket_id']} — {ETIQUETA_ESTADO.get(c['estado'], c['estado'])}"
                          + (f" · {c['veredicto']}" if c["veredicto"] else ""))
        return "\n".join(lineas)
    if "conflict" in texto:
        return _listado(repo, (Status.CONFLICTO.value,), "Casos en conflicto",
                        "No hay ningún caso en conflicto.")
    if "pendient" in texto:
        return _listado(repo, (Status.PENDIENTE.value,), "Pagos pendientes de la carga del Excel",
                        "No hay pagos pendientes de la carga del Excel.")
    if re.search(r"error|fall", texto):
        return _listado(repo, (Status.ERROR.value,), "Casos con error técnico", "No hay casos con error técnico.")
    if re.search(r"revis|escal|atencion|dudos|tesoreria", texto):
        return _listado(repo, (Status.ESCALADO.value, Status.CONFLICTO.value, Status.ERROR.value),
                        "Casos que requieren a Tesorería", "Ningún caso requiere ahora la intervención de Tesorería.")
    if re.search(r"ciclo|corrida|poll|proxim", texto):
        return _ciclo(estado_ciclo or {})
    if re.search(r"resumen|hoy|total|indicador|como va|cuant", texto):
        return _resumen(repo)
    return AYUDA
