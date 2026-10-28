"""Gate SSO del panel: el agente confía en el pase firmado del portal (spec §11, KB template §4.5).

El portal autentica a la persona y, si tiene derecho a este agente, redirige a `/sso?wf_token=…` con un JWT
HS256 de vida corta firmado con `WF_SSO_SECRET`. Aquí se valida (firma + `agent == "tesoreria"` + cliente
en `WF_ALLOWED_CLIENTS`, obligatoria) y se abre la sesión propia del agente: cookie httpOnly firmada con
`AGENT_SESSION_SECRET`. `/api/*` y `/chat` van detrás de la misma sesión o de `DASHBOARD_TOKEN` (Bearer).

Cerrado por defecto: sin `WF_SSO_SECRET` no entra nadie, salvo `ALLOW_OPEN_ACCESS=1` (solo desarrollo).
Una env olvidada en la VM nunca deja el panel abierto (el panel puede tocar el Excel).
"""
from __future__ import annotations

import hmac
import logging
import os

import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

log = logging.getLogger(__name__)

AGENT_ID = "tesoreria"
COOKIE_SESION = "tesoreria_sesion"
DURACION_SESION_S = 8 * 3600
_avisado_abierto = False


def _env(nombre: str) -> str:
    return os.environ.get(nombre, "").strip()


def gate_activo() -> bool:
    return bool(_env("WF_SSO_SECRET"))


def acceso_abierto() -> bool:
    return not gate_activo() and _env("ALLOW_OPEN_ACCESS") == "1"


def _serializador() -> URLSafeTimedSerializer | None:
    secreto = _env("AGENT_SESSION_SECRET")
    # Sin secreto propio no se firma ni se acepta ninguna sesión: nunca un valor por defecto conocido.
    return URLSafeTimedSerializer(secreto, salt="tesoreria-sesion") if secreto else None


def _clientes_permitidos() -> frozenset[str]:
    return frozenset(c.strip() for c in _env("WF_ALLOWED_CLIENTS").split(",") if c.strip())


def _cliente_permitido(cliente) -> bool:
    """Obligatorio con el gate activo: el slug "tesoreria" puede existir en otros clientes del portal y un pase
    suyo, firmado con el mismo secreto, no debe abrir este panel. Lista vacía = no entra nadie."""
    permitidos = _clientes_permitidos()
    if not permitidos:
        log.error("Gate SSO activo sin WF_ALLOWED_CLIENTS: se rechaza todo acceso por pase.")
        return False
    return cliente in permitidos


def verificar_pase(token: str) -> dict:
    """Valida el pase del portal. Lanza si está vencido, mal firmado, es de otro agente o de otro cliente."""
    datos = jwt.decode(token, _env("WF_SSO_SECRET"), algorithms=["HS256"], leeway=60,
                       options={"require": ["exp"]})
    if datos.get("agent") != AGENT_ID:
        raise PermissionError("pase de otro agente")
    if not _cliente_permitido(datos.get("client")):
        raise PermissionError("cliente no permitido")
    return datos


def _abrir_sesion(resp: Response, datos: dict, serializador: URLSafeTimedSerializer) -> None:
    token = serializador.dumps({"client": datos.get("client"), "user": datos.get("user")})
    resp.set_cookie(COOKIE_SESION, token, max_age=DURACION_SESION_S, httponly=True,
                    secure=_env("SESSION_COOKIE_SECURE") != "0", samesite="lax")


def _leer_sesion(request: Request) -> dict | None:
    serializador = _serializador()
    crudo = request.cookies.get(COOKIE_SESION)
    if not crudo:
        return None
    if serializador is None:
        log.error("Gate SSO activo sin AGENT_SESSION_SECRET: se rechazan todas las sesiones.")
        return None
    try:
        sesion = serializador.loads(crudo, max_age=DURACION_SESION_S)
    except BadSignature:  # incluye SignatureExpired
        return None
    # Se revalida en cada request: quitar un cliente de la lista corta también sus sesiones abiertas.
    return sesion if _cliente_permitido(sesion.get("client")) else None


def _bearer_valido(request: Request) -> bool:
    esperado = _env("DASHBOARD_TOKEN")
    recibido = request.headers.get("Authorization", "")
    return bool(esperado) and hmac.compare_digest(recibido.encode(), f"Bearer {esperado}".encode())


def autorizado(request: Request) -> dict | None:
    """Identidad de quien consulta si pasa el gate; None si no."""
    global _avisado_abierto
    if not gate_activo():
        if acceso_abierto():
            if not _avisado_abierto:
                log.warning("Panel ABIERTO sin login (ALLOW_OPEN_ACCESS=1): solo para desarrollo.")
                _avisado_abierto = True
            return {"client": None, "user": None, "abierto": True}
        return {"client": None, "user": "token"} if _bearer_valido(request) else None
    sesion = _leer_sesion(request)
    if sesion:
        return sesion
    return {"client": None, "user": "token"} if _bearer_valido(request) else None


def exigir_sesion(request: Request) -> dict:
    """Dependencia de `/api/*` y `/chat`: 401 sin sesión ni token."""
    identidad = autorizado(request)
    if identidad is None:
        raise HTTPException(status_code=401, detail="No autorizado.")
    return identidad


router = APIRouter()


@router.get("/sso", include_in_schema=False)
def sso(wf_token: str | None = None):
    if not wf_token or not gate_activo():
        return RedirectResponse("/acceso-denegado", status_code=303)
    try:
        datos = verificar_pase(wf_token)
    except (jwt.PyJWTError, PermissionError) as e:
        log.warning("Pase del portal rechazado: %s", e)
        return RedirectResponse("/acceso-denegado", status_code=303)
    serializador = _serializador()
    if serializador is None:
        log.error("/sso con el gate activo pero sin AGENT_SESSION_SECRET: no se abre sesión.")
        raise HTTPException(status_code=503, detail="Configuración incompleta del servidor.")
    resp = RedirectResponse("/dashboard", status_code=303)
    _abrir_sesion(resp, datos, serializador)
    return resp


@router.get("/acceso-denegado", response_class=HTMLResponse, include_in_schema=False)
def acceso_denegado():
    return HTMLResponse(
        "<!doctype html><html lang='es'><meta charset='utf-8'><title>Acceso denegado</title>"
        "<body style='background:#0F0F14;color:#ECECEF;font-family:Segoe UI,Arial,sans-serif;text-align:center;"
        "padding:80px 16px'><h1>Acceso denegado</h1>"
        "<p>Acceda al panel del Agente de Tesorería desde el portal Workforce AI.</p></body></html>",
        status_code=403,
    )
