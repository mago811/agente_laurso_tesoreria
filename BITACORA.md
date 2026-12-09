# Bitácora — Agente Tesorería

Una entrada por sesión de trabajo: qué se pidió, qué se cambió, qué puede afectar y cómo volver atrás.

---

## 2026-12-07 — Diseño del soporte de eCheqs (sesión Antigravity)

- **Pedido:** retomar el proyecto desde `TRASPASO_ANTIGRAVITY.md` y abrir un PR con el trabajo.
- **Estado de partida:** las notas del 06/12 ya estaban commiteadas en `main` (`a6cde59`), así que el
  paso 1 del traspaso ya estaba hecho. Se arrancó por el paso 2: diseñar los eCheqs antes de codear.
- **Cambios (rama `diseno/echeqs`):**
  - `tesoreria/tests/test_extractor.py`: agregado `headers={}` al `SimpleNamespace` de `request` en
    `test_fallo_de_api_es_error_tecnico_no_ilegible` por compatibilidad con la versión actual de `openai`
    (168 tests en verde).
  - `tesoreria/docs/diseno/echeqs.md`: propuesta de diseño (extractor con `medio_pago` y campos de eCheq,
    interfaz `CarteraEcheqs` con adaptador mock, `matcher_echeq.py`, dedup en la tabla local
    `confirmaciones_echeq`, textos del ticket, escenarios de prueba y orden de implementación en 5 PRs).
  - `tesoreria/docs/NOTES_PARA_DEFINIR.md`: sección nueva con las preguntas abiertas del diseño.
  - `README.md`: enlace a la propuesta de diseño y a esta bitácora.
  - `BITACORA.md`: este archivo (lo pide el traspaso).
- **Qué puede afectar:** no se tocó código productivo; solo documentación y un mock en un test. Suite completa en verde (168 passed).
- **Cómo volver atrás:** no mergear el PR, o revertir su commit de merge en `main`.
- **Pendiente:** OK del diseño (y respuestas de §12) → implementar el paso 1 del orden propuesto.
