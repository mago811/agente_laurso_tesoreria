"""Normalizadores deterministas: importes a Decimal, fechas, CBU/CUIT y nombres de contraparte."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENTAVO = Decimal("0.01")
_EPOCH_EXCEL = date(1899, 12, 30)
_FORMATOS_FECHA = ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%y", "%d.%m.%Y")
_SUFIJOS_SOCIETARIOS = {"SA", "SRL", "SAS", "SAU", "SACI", "SACIF", "SCA", "SH", "LTDA", "INC", "LLC", "SGR"}
_PALABRAS_VACIAS = {"DE", "DEL", "LA", "LAS", "EL", "LOS", "Y"}


def a_importe(valor) -> Decimal | None:
    """Convierte un valor de celda o texto a Decimal con 2 decimales.

    Acepta formato argentino ("1.234,56"), anglosajón ("1,234.56"), números de Excel y
    negativos con "-" o entre paréntesis. Devuelve None si no hay número.
    """
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, Decimal):
        d = valor
    elif isinstance(valor, int):
        d = Decimal(valor)
    elif isinstance(valor, float):
        d = Decimal(repr(valor))
    else:
        texto = str(valor).strip()
        negativo = "-" in texto or (texto.startswith("(") and texto.endswith(")"))
        texto = re.sub(r"[^\d.,]", "", texto)
        if not re.search(r"\d", texto):
            return None
        if "," in texto and "." in texto:
            if texto.rfind(",") > texto.rfind("."):
                texto = texto.replace(".", "").replace(",", ".")
            else:
                texto = texto.replace(",", "")
        elif "," in texto:
            texto = texto.replace(",", ".") if texto.count(",") == 1 else texto.replace(",", "")
        elif texto.count(".") > 1 or re.fullmatch(r"\d{1,3}(\.\d{3})+", texto):
            texto = texto.replace(".", "")
        try:
            d = Decimal(texto)
        except InvalidOperation:
            return None
        if negativo:
            d = -d
    return d.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def a_fecha(valor) -> date | None:
    """Convierte celda/texto a date (día primero). Acepta seriales numéricos de Excel."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, (int, float)):
        return _EPOCH_EXCEL + timedelta(days=int(valor))
    texto = str(valor).strip()
    for formato in _FORMATOS_FECHA:
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    return None


def solo_digitos(valor) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def normalizar_texto(valor) -> str:
    """Mayúsculas, sin tildes, sin puntuación ("S.A." → "SA"), espacios colapsados."""
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c)).upper()
    texto = texto.replace(".", "")
    texto = re.sub(r"[^A-Z0-9]+", " ", texto)
    return " ".join(texto.split())


def _tokens_nombre(valor) -> set[str]:
    return {
        t for t in normalizar_texto(valor).split()
        if t not in _SUFIJOS_SOCIETARIOS and t not in _PALABRAS_VACIAS and not t.isdigit()
    }


def _cuits(valor) -> set[str]:
    texto = re.sub(r"(?<=\d)[-\s](?=\d)", "", str(valor or ""))
    return set(re.findall(r"(?<!\d)\d{11}(?!\d)", texto))


def comparten_cuit(a, b) -> bool:
    return bool(_cuits(a) & _cuits(b))


def contraparte_coincide(a, b) -> bool:
    """Coincidencia de contraparte: mismo CUIT, o los tokens de un nombre contenidos en el otro.

    El conjunto más chico debe ser significativo (≥2 tokens o un token de ≥4 letras) para no
    matchear nombres sueltos como "MARIA".
    """
    cuits_a, cuits_b = _cuits(a), _cuits(b)
    if cuits_a and cuits_b and cuits_a & cuits_b:
        return True
    ta, tb = _tokens_nombre(a), _tokens_nombre(b)
    if not ta or not tb:
        return False
    menor, mayor = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(menor) == 1 and len(next(iter(menor))) < 4:
        return False
    return menor <= mayor


def cuenta_coincide(a, b) -> bool:
    """CBU/CVU/nro de cuenta (dígitos, ≥6, uno contenido en el otro) o alias (texto exacto)."""
    a_txt, b_txt = str(a or "").strip(), str(b or "").strip()
    if not a_txt or not b_txt:
        return False
    if re.search(r"[A-Za-z]", a_txt) or re.search(r"[A-Za-z]", b_txt):
        return a_txt.lower() == b_txt.lower()
    da, db = solo_digitos(a_txt), solo_digitos(b_txt)
    if len(da) < 6 or len(db) < 6:
        return False
    corto, largo = (da, db) if len(da) <= len(db) else (db, da)
    return corto in largo


def normalizar_referencia(valor) -> str:
    return re.sub(r"[^A-Z0-9]", "", normalizar_texto(valor)).lstrip("0")


def referencia_coincide(a, b) -> bool:
    ra, rb = normalizar_referencia(a), normalizar_referencia(b)
    return bool(ra) and ra == rb
