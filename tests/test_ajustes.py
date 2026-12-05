"""Edición de órdenes, surtido parcial y órdenes complementarias."""

import pytest

from app.api import ajustes as api_ajustes, ordenes, requerimientos
from app.roles import ROLES_OPERACION
from app.utils import ajustes

TELA = {"id": "p1", "concepto": "Tela tergal", "cantidad": 40, "unidad": "MTR", "precio_unitario": 85,
        "contrato": "EV-114", "req_id": "r1"}
HILO = {"id": "p2", "concepto": "Hilo", "cantidad": 2, "unidad": "CAJA", "precio_unitario": 50,
        "contrato": None, "req_id": None}


def test_totales_con_iva():
    assert ajustes.totales([TELA, HILO]) == {"subtotal": 3500.0, "descuento": 0.0, "iva": 560.0, "total": 4060.0}


def test_descuento_por_porcentaje_se_resta_antes_del_iva():
    t = ajustes.totales([TELA, HILO], {"descuento_tipo": "porcentaje", "descuento_valor": 10, "con_iva": True})
    assert t == {"subtotal": 3500.0, "descuento": 350.0, "iva": 504.0, "total": 3654.0}


def test_descuento_por_importe_y_tope_en_el_subtotal():
    t = ajustes.totales([TELA, HILO], {"descuento_tipo": "importe", "descuento_valor": 500})
    assert t == {"subtotal": 3500.0, "descuento": 500.0, "iva": 480.0, "total": 3480.0}
    assert ajustes.calcular_descuento(100.0, "importe", 250) == 100.0
    assert ajustes.calcular_descuento(100.0, "porcentaje", 150) == 100.0
    assert ajustes.calcular_descuento(100.0, None, 30) == 0.0


def test_orden_sin_iva():
    t = ajustes.totales([TELA, HILO], {"descuento_tipo": "porcentaje", "descuento_valor": 10, "con_iva": False})
    assert t == {"subtotal": 3500.0, "descuento": 350.0, "iva": 0.0, "total": 3150.0}


def test_redondeo_de_centavos_como_postgres():
    # 33.335 → 33.34 (mitad hacia arriba), no 33.33 como el round() bancario.
    assert ajustes.calcular_descuento(333.35, "porcentaje", 10) == 33.34


def test_texto_descuento():
    assert ajustes.texto_descuento("porcentaje", 12.5) == "12.5 %"
    assert ajustes.texto_descuento("importe", 1250) == "$1,250.00"
    assert ajustes.texto_descuento(None, 0) == "sin descuento"


def _edicion(**kw):
    partida = {k: v for k, v in TELA.items() if k not in ("id", "req_id")}
    return api_ajustes.EdicionOrden(partidas=[partida], **kw)


def test_edicion_valida_el_descuento():
    with pytest.raises(Exception, match="100 %"):
        _edicion(descuento_tipo="porcentaje", descuento_valor=120)
    with pytest.raises(Exception, match="monto o porcentaje"):
        _edicion(descuento_tipo="importe")
    with pytest.raises(Exception):
        _edicion(descuento_tipo="regalo", descuento_valor=5)


def test_config_descuento_describe_los_cambios():
    orden = {"descuento_tipo": None, "descuento_valor": 0, "con_iva": True}
    cambios, lineas = api_ajustes._config_descuento(orden, _edicion(descuento_tipo="porcentaje", descuento_valor=10, con_iva=False))
    assert cambios == {"descuento_tipo": "porcentaje", "descuento_valor": 10.0, "con_iva": False}
    assert lineas == ["Descuento: sin descuento → 10 %", "IVA: más IVA 16 % → sin IVA"]

    orden = {"descuento_tipo": "importe", "descuento_valor": 200, "con_iva": False}
    cambios, lineas = api_ajustes._config_descuento(orden, _edicion(descuento_tipo="ninguno", con_iva=True))
    assert cambios == {"descuento_tipo": None, "descuento_valor": 0.0, "con_iva": True}
    assert lineas == ["Descuento: $200.00 → sin descuento", "IVA: sin IVA → más IVA 16 %"]


def test_config_descuento_sin_cambios_y_sin_migracion():
    orden = {"descuento_tipo": "importe", "descuento_valor": 200, "con_iva": True}
    assert api_ajustes._config_descuento(orden, _edicion(descuento_tipo="importe", descuento_valor=200, con_iva=True)) == ({}, [])
    assert api_ajustes._config_descuento({}, _edicion()) == ({}, [])
    with pytest.raises(Exception) as e:
        api_ajustes._config_descuento({}, _edicion(con_iva=False))
    assert e.value.status_code == 503


def test_describe_cambios_agregadas_quitadas_y_editadas():
    despues = [
        {**TELA, "cantidad": 20, "precio_unitario": 90},
        {"id": None, "concepto": "Botones", "cantidad": 100, "unidad": "PZA", "precio_unitario": 1.5, "contrato": None},
    ]
    lineas = ajustes.describir_cambios([TELA, HILO], despues)
    assert "Tela tergal: 40 MTR → 20 MTR, precio $85.00 → $90.00" in lineas
    assert any(l.startswith("Agregada: Botones") for l in lineas)
    assert "Quitada: Hilo (2 CAJA)" in lineas


def test_sin_cambios_no_describe_nada():
    assert ajustes.describir_cambios([TELA], [dict(TELA)]) == []


def test_surtido_mitad_y_complemento():
    plan = ajustes.plan_surtido([TELA, HILO], [
        {"partida_id": "p1", "cantidad_surtida": 20, "faltante": "complemento"},
    ], precios={"p1": 95})
    (aj,) = plan["ajustes"]
    assert (aj["cantidad"], aj["faltante"], aj["cantidad_original"]) == (20, 20, 40)
    (comp,) = plan["complemento"]
    assert comp == {"partida_origen_id": "p1", "req_id": "r1", "concepto": "Tela tergal", "cantidad": 20,
                    "unidad": "MTR", "precio_unitario": 95, "contrato": "EV-114"}


def test_surtido_conserva_la_cantidad_original_de_un_ajuste_previo():
    ya_ajustada = {**TELA, "cantidad": 20, "cantidad_original": 40}
    plan = ajustes.plan_surtido([ya_ajustada], [{"partida_id": "p1", "cantidad_surtida": 10, "faltante": "cancelar"}])
    assert plan["ajustes"][0]["cantidad_original"] == 40
    assert plan["canceladas"] == ["Tela tergal"] and plan["complemento"] == []


def test_partida_sin_surtir_no_liga_partida_de_origen():
    plan = ajustes.plan_surtido([TELA, HILO], [{"partida_id": "p2", "cantidad_surtida": 0}])
    assert plan["complemento"][0]["partida_origen_id"] is None


@pytest.mark.parametrize("entradas, mensaje", [
    ([{"partida_id": "p1", "cantidad_surtida": 41}], "entre 0 y 40"),
    ([{"partida_id": "zz", "cantidad_surtida": 1}], "no pertenece"),
    ([{"partida_id": "p1", "cantidad_surtida": 40}], "Ninguna partida tiene faltante"),
    ([{"partida_id": "p1", "cantidad_surtida": 0}, {"partida_id": "p2", "cantidad_surtida": 0}], "no surte nada"),
])
def test_surtido_invalido(entradas, mensaje):
    with pytest.raises(ajustes.ErrorSurtido, match=mensaje):
        ajustes.plan_surtido([TELA, HILO], entradas)


def test_reparto_50_50():
    raiz = {**TELA, "cantidad": 20, "cantidad_original": 40,
            "orden": {"id": "o1", "folio": 100, "estado": "pagada", "proveedor": {"nombre": "Parisina"}}}
    hijo = {"id": "p9", "cantidad": 20, "partida_origen_id": "p1",
            "orden": {"id": "o2", "folio": 101, "estado": "autorizacion", "proveedor": {"nombre": "Tapicero"}}}
    r = ajustes.reparto(raiz, [hijo], actual_id="p9")
    assert [(p["folio"], p["porcentaje"], p["actual"]) for p in r["partes"]] == [(100, 50, False), (101, 50, True)]
    assert r["sin_surtir"] == 0


def test_reparto_con_faltante_cancelado():
    raiz = {**TELA, "cantidad": 30, "cantidad_original": 40, "orden": {"folio": 100}}
    r = ajustes.reparto(raiz, [], actual_id="p1")
    assert (r["sin_surtir"], r["porcentaje_sin_surtir"]) == (10, 25)


def test_editar_fuera_de_borrador_pide_motivo_y_valida_partidas():
    body = api_ajustes.EdicionOrden(partidas=[ordenes.PartidaInput(
        concepto=" Tela ", cantidad=1, unidad="MTR", precio_unitario=10).model_dump()], motivo="  ")
    assert body.motivo is None
    assert body.partidas[0].concepto == "Tela"


def test_surtido_con_complemento_exige_proveedor():
    with pytest.raises(Exception, match="proveedor"):
        api_ajustes.SurtidoParcial(motivo="Solo tenían la mitad",
                                   partidas=[{"partida_id": "p1", "cantidad_surtida": 20}])


def test_surtido_exige_motivo():
    with pytest.raises(Exception):
        api_ajustes.SurtidoParcial(motivo=" ", partidas=[{"partida_id": "p1", "cantidad_surtida": 20,
                                                          "faltante": "cancelar"}])


def test_canceladas_no_se_editan_ni_cerradas_se_surten():
    assert "rechazada" not in ajustes.ESTADOS_EDITABLES
    assert "cerrada" in ajustes.ESTADOS_EDITABLES and "cerrada" not in ajustes.ESTADOS_SURTIDO
    assert set(ajustes.ESTADOS_EDITABLES) <= set(ordenes.ESTADOS_ORDEN)


def test_almacen_crea_requerimientos_y_edita_ordenes():
    assert "almacen" in ROLES_OPERACION
    crear = next(r for r in requerimientos.router.routes if r.path == "/requerimientos" and "POST" in r.methods)
    cierres = [c.cell_contents for d in crear.dependant.dependencies for c in (d.call.__closure__ or ())]
    assert ROLES_OPERACION in cierres


def test_descarga_masiva_valida_ids_y_formato():
    uno = "11111111-1111-1111-1111-111111111111"
    body = ordenes.DescargaMasiva(ids=[uno, uno])
    assert body.ids == [uno] and body.formato == "zip"
    with pytest.raises(Exception):
        ordenes.DescargaMasiva(ids=[])
    with pytest.raises(Exception):
        ordenes.DescargaMasiva(ids=[uno], formato="rar")
    with pytest.raises(Exception):
        ordenes.DescargaMasiva(ids=["no-es-uuid"])
    assert ordenes._nombre_archivo('TELAS / ASIS: "S.A."') == "TELAS ASIS S.A."


def test_pdf_unido_una_hoja_por_orden_con_contratos():
    from app.utils.pdf import generar_pdf_ordenes
    orden = lambda folio: {"folio": folio, "estado": "autorizada", "proveedor": {"nombre": "PARISINA"},
                           "partidas": [{**TELA, "importe": 3400}], "subtotal": 3400, "iva": 544, "total": 3944}
    pdf = generar_pdf_ordenes([orden(901), orden(902)]).getvalue()
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") >= 2


# ── IVA incluido en los precios (fase 10) ─────────────

def test_iva_incluido_separa_el_iva_del_total():
    t = ajustes.totales([TELA, HILO], {"con_iva": True, "iva_incluido": True})
    assert t == {"subtotal": 3017.24, "descuento": 0.0, "iva": 482.76, "total": 3500.0}


def test_iva_incluido_con_descuento_cuadra():
    t = ajustes.totales([TELA, HILO], {"con_iva": True, "iva_incluido": True,
                                       "descuento_tipo": "porcentaje", "descuento_valor": 10})
    assert t["total"] == 3150.0
    assert round(t["subtotal"] - t["descuento"] + t["iva"], 2) == t["total"]
    assert t == {"subtotal": 3017.24, "descuento": 301.72, "iva": 434.48, "total": 3150.0}


def test_iva_incluido_no_aplica_si_la_orden_va_sin_iva():
    t = ajustes.totales([TELA, HILO], {"con_iva": False, "iva_incluido": True})
    assert t == {"subtotal": 3500.0, "descuento": 0.0, "iva": 0.0, "total": 3500.0}


def test_modo_iva_en_el_historial():
    orden = {"con_iva": True, "iva_incluido": False, "descuento_tipo": None, "descuento_valor": 0}
    body = api_ajustes.EdicionOrden(partidas=[{**TELA, "id": None, "req_id": None}], iva_incluido=True)
    cambios, lineas = api_ajustes._config_descuento(orden, body)
    assert cambios == {"iva_incluido": True}
    assert lineas == ["IVA: más IVA 16 % → IVA incluido en los precios"]
    body = api_ajustes.EdicionOrden(partidas=[{**TELA, "id": None, "req_id": None}], con_iva=False, iva_incluido=False)
    cambios, lineas = api_ajustes._config_descuento({**orden, "iva_incluido": True}, body)
    assert cambios == {"con_iva": False, "iva_incluido": False}
    assert lineas == ["IVA: IVA incluido en los precios → sin IVA"]


def test_iva_incluido_sin_migracion_avisa():
    orden = {"con_iva": True, "descuento_tipo": None, "descuento_valor": 0}
    body = api_ajustes.EdicionOrden(partidas=[{**TELA, "id": None, "req_id": None}], iva_incluido=True)
    with pytest.raises(api_ajustes.HTTPException) as e:
        api_ajustes._config_descuento(orden, body)
    assert e.value.status_code == 503 and "fase10" in e.value.detail
