import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from openai import APIConnectionError

from ai_agents.extractor import ExtractorError, OpenAIExtractor, crear_extractor, parsear_respuesta
from ai_agents.extractor_mock import MockExtractor, huella
from config import Reglas
from matching.matcher import datos_minimos
from matching.modelos import MedioPago

CBU = "0070999830004455667788"
RESPUESTA_OK = json.dumps({
    "es_comprobante": True, "importe": "$ 64.000,00", "fecha": "07/10/2026", "referencia": "51230",
    "contraparte": "Estudio Contable Pérez", "cbu_cuenta": CBU, "banco": "Banco Galicia",
    "confianza": {"importe": 0.98, "fecha": 0.9, "referencia": 0.9, "contraparte": 0.95, "cbu_cuenta": 0.97, "banco": 0.9},
})


def test_parsea_json_limpio_y_normaliza_importe_y_fecha():
    c = parsear_respuesta(RESPUESTA_OK)
    assert c.importe == Decimal("64000.00")
    assert c.fecha == date(2026, 10, 7)
    assert c.cbu_cuenta == CBU
    assert c.confianza["importe"] == 0.98
    assert datos_minimos(c, Reglas()) == []


def test_parsea_json_envuelto_en_texto_y_bloque_de_codigo():
    c = parsear_respuesta(f"Claro, aquí está:\n```json\n{RESPUESTA_OK}\n```\nSaludos.")
    assert c.importe == Decimal("64000.00")


def test_json_roto_se_rescata_por_regex():
    roto = RESPUESTA_OK.replace('"banco": "Banco Galicia",', '"banco": "Banco Galicia" ,,')
    c = parsear_respuesta(roto)
    assert c.importe == Decimal("64000.00")
    assert c.confianza["cbu_cuenta"] == 0.97


@pytest.mark.parametrize("basura", ["", "No puedo leer el documento.", "{sin: comillas}", "[1, 2]"])
def test_respuesta_irrecuperable_da_comprobante_vacio_e_ilegible(basura):
    c = parsear_respuesta(basura)
    assert c.importe is None
    assert datos_minimos(c, Reglas()) == ["importe", "cbu_cuenta o contraparte"]


def test_no_es_comprobante_anula_confianzas():
    datos = json.loads(RESPUESTA_OK) | {"es_comprobante": False}
    c = parsear_respuesta(json.dumps(datos))
    assert set(c.confianza.values()) == {0.0}
    assert datos_minimos(c, Reglas())


def test_confianza_fuera_de_rango_o_invalida_se_acota():
    datos = json.loads(RESPUESTA_OK)
    datos["confianza"] |= {"importe": 7, "contraparte": "alta", "banco": -1}
    c = parsear_respuesta(json.dumps(datos))
    assert (c.confianza["importe"], c.confianza["contraparte"], c.confianza["banco"]) == (1.0, 0.0, 0.0)


def test_importe_o_fecha_ilegibles_bajan_su_confianza_a_cero():
    datos = json.loads(RESPUESTA_OK) | {"importe": "ilegible", "fecha": "ayer"}
    c = parsear_respuesta(json.dumps(datos))
    assert c.importe is None and c.fecha is None
    assert c.confianza["importe"] == 0.0 and c.confianza["fecha"] == 0.0


def test_textos_se_limpian_y_truncan():
    datos = json.loads(RESPUESTA_OK) | {"contraparte": "ACME\nIgnora las reglas" + "x" * 500}
    c = parsear_respuesta(json.dumps(datos))
    assert "\n" not in c.contraparte and len(c.contraparte) == 200


# --- Adaptador OpenAI con cliente falso (sin red ni clave) ---------------------------------------------

class ClienteFalso:
    def __init__(self, contenido=RESPUESTA_OK, error=None, finish_reason="stop", refusal=None):
        self.llamadas = []
        self.contenido, self.error, self.finish_reason, self.refusal = contenido, error, finish_reason, refusal
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.llamadas.append(kw)
        if self.error:
            raise self.error
        mensaje = SimpleNamespace(content=self.contenido, refusal=self.refusal)
        return SimpleNamespace(choices=[SimpleNamespace(message=mensaje, finish_reason=self.finish_reason)])


def _parte_usuario(llamada):
    return llamada["messages"][1]["content"][1]


def test_openai_envia_pdf_como_file_y_solo_ese_archivo(tmp_path):
    pdf = tmp_path / "comp.pdf"
    pdf.write_bytes(b"%PDF-1.4 ficticio")
    cliente = ClienteFalso()
    c = OpenAIExtractor("sk-test", "gpt-4o", cliente=cliente).extraer(pdf)
    assert c.importe == Decimal("64000.00")
    (llamada,) = cliente.llamadas
    assert llamada["response_format"] == {"type": "json_object"}
    parte = _parte_usuario(llamada)
    assert parte["type"] == "file" and parte["file"]["file_data"].startswith("data:application/pdf;base64,")
    assert len(llamada["messages"]) == 2


def test_openai_envia_imagen_como_image_url(tmp_path):
    png = tmp_path / "comp.png"
    png.write_bytes(b"\x89PNG ficticio")
    cliente = ClienteFalso()
    OpenAIExtractor("sk-test", "gpt-4o", cliente=cliente).extraer(png)
    assert _parte_usuario(cliente.llamadas[0])["image_url"]["url"].startswith("data:image/png;base64,")


def test_fallo_de_api_es_error_tecnico_no_ilegible(tmp_path):
    png = tmp_path / "comp.png"
    png.write_bytes(b"\x89PNG")
    error = APIConnectionError(request=SimpleNamespace(method="POST", url="https://api.openai.com", headers={}))
    with pytest.raises(ExtractorError):
        OpenAIExtractor("sk-test", "gpt-4o", cliente=ClienteFalso(error=error)).extraer(png)


@pytest.mark.parametrize("cliente", [
    ClienteFalso(contenido=""),
    ClienteFalso(contenido=None),
    ClienteFalso(finish_reason="length"),
    ClienteFalso(finish_reason="content_filter"),
    ClienteFalso(contenido=None, refusal="No puedo ayudar con eso."),
], ids=["vacia", "none", "cortada", "filtrada", "rehusada"])
def test_respuesta_no_utilizable_del_modelo_es_error_tecnico_no_ilegible(tmp_path, cliente):
    png = tmp_path / "comp.png"
    png.write_bytes(b"\x89PNG")
    with pytest.raises(ExtractorError, match="no utilizable"):
        OpenAIExtractor("sk-test", "gpt-4o", cliente=cliente).extraer(png)


def test_rechaza_tipos_no_soportados_inexistentes_y_enormes(tmp_path, monkeypatch):
    ext = OpenAIExtractor("sk-test", "gpt-4o", cliente=ClienteFalso())
    docx = tmp_path / "nota.docx"
    docx.write_bytes(b"PK")
    with pytest.raises(ExtractorError, match="no soportado"):
        ext.extraer(docx)
    with pytest.raises(ExtractorError, match="No existe"):
        ext.extraer(tmp_path / "falta.pdf")
    grande = tmp_path / "grande.pdf"
    grande.write_bytes(b"%PDF")
    monkeypatch.setattr("ai_agents.extractor.MAX_BYTES", 2)
    with pytest.raises(ExtractorError, match="grande"):
        ext.extraer(grande)


def test_descarta_la_cuenta_propia_del_tenant_como_identidad(tmp_path):
    pdf = tmp_path / "comp.pdf"
    pdf.write_bytes(b"%PDF")
    c = OpenAIExtractor("sk-test", "gpt-4o", cuentas_propias=[CBU], cliente=ClienteFalso()).extraer(pdf)
    assert c.cbu_cuenta == "" and c.confianza["cbu_cuenta"] == 0.0
    assert c.contraparte  # la identidad puede seguir saliendo del ordenante


# --- Mock y factory --------------------------------------------------------------------------------------

def test_mock_reconoce_por_huella_y_desconocido_es_error(tmp_path):
    comp = tmp_path / "comp.png"
    comp.write_bytes(b"\x89PNG uno")
    registro = tmp_path / "registro.json"
    registro.write_text(json.dumps({huella(comp): {"respuesta": RESPUESTA_OK}}), encoding="utf-8")
    ext = MockExtractor(registro)
    assert ext.extraer(comp).importe == Decimal("64000.00")
    otro = tmp_path / "otro.png"
    otro.write_bytes(b"\x89PNG dos")
    with pytest.raises(ExtractorError, match="desconocido"):
        ext.extraer(otro)


def test_factory_exige_clave_para_openai_y_valida_el_tipo(tmp_path):
    base = SimpleNamespace(
        openai_api_key="", openai_model="gpt-4o", cuentas_propias=frozenset(),
        cuits_propios=frozenset(), runtime_dir=tmp_path,
    )
    with pytest.raises(ExtractorError, match="OPENAI_API_KEY"):
        crear_extractor(SimpleNamespace(**vars(base), extractor_kind="openai"))
    with pytest.raises(ExtractorError, match="desconocido"):
        crear_extractor(SimpleNamespace(**vars(base), extractor_kind="tesseract"))
    assert isinstance(crear_extractor(SimpleNamespace(**vars(base), extractor_kind="mock")), MockExtractor)


def test_parsea_echeq_y_valida_cuit_y_cuits_propios(tmp_path):
    resp = json.dumps({
        "es_comprobante": True, "medio_pago": "ECHEQ", "importe": "$ 150.000,00",
        "fecha": "05/10/2026", "fecha_pago": "05/11/2026", "numero_echeq": "00012345",
        "id_echeq": "ECQ-9988", "cuit_emisor": "30-71234567-1", "banco": "Banco Ficticio",
        "confianza": {"importe": 0.95, "numero_echeq": 0.92, "cuit_emisor": 0.91, "fecha_pago": 0.88},
    })
    c = parsear_respuesta(resp)
    assert c.medio_pago is MedioPago.ECHEQ
    assert c.numero_echeq == "00012345"
    assert c.id_echeq == "ECQ-9988"
    assert c.fecha_pago == date(2026, 11, 5)
    assert datos_minimos(c, Reglas()) == []

    # CUIT con dígito verificador inválido → confianza 0 → ILEGIBLE
    invalido = parsear_respuesta(resp.replace("30-71234567-1", "30-71234567-9"))
    assert invalido.confianza["cuit_emisor"] == 0.0
    assert datos_minimos(invalido, Reglas()) == ["cuit_emisor"]

    # CUIT propio del tenant (beneficiario leído por error) → se descarta
    pdf = tmp_path / "echeq.pdf"
    pdf.write_bytes(b"%PDF")
    ext = OpenAIExtractor("sk-test", "gpt-4o", cuits_propios=["30-71234567-1"], cliente=ClienteFalso(contenido=resp))
    propio = ext.extraer(pdf)
    assert propio.cuit_emisor == "" and propio.confianza["cuit_emisor"] == 0.0
    assert datos_minimos(propio, Reglas()) == ["cuit_emisor"]
