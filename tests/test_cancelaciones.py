"""Solicitudes de cancelación: cualquiera pide, contabilidad decide."""

import pytest
from pydantic import ValidationError

from app.api import cancelaciones, requerimientos
from app.roles import ROLES_CONTABILIDAD, ROLES_TODOS
from app.utils import cancelaciones as cc

UUID_VALIDO = "11111111-1111-1111-1111-111111111111"


def _roles(router, path, metodo):
    ruta = next(r for r in router.routes if r.path == path and metodo in r.methods)
    return [c.cell_contents for d in ruta.dependant.dependencies for c in (d.call.__closure__ or ())]


def test_cualquiera_pide_y_solo_contabilidad_resuelve():
    assert ROLES_TODOS in _roles(cancelaciones.router, "/cancelaciones", "POST")
    assert ROLES_TODOS in _roles(cancelaciones.router, "/cancelaciones", "GET")
    assert ROLES_CONTABILIDAD in _roles(cancelaciones.router, "/cancelaciones/{solicitud_id}/resolver", "POST")
    for rol in ("almacen", "compras"):
        assert rol in ROLES_TODOS and rol not in ROLES_CONTABILIDAD


def test_cancelar_requerimiento_directo_es_de_contabilidad():
    assert ROLES_CONTABILIDAD in _roles(requerimientos.router, "/requerimientos/{req_id}", "DELETE")


def test_select_sin_saltos_de_linea():
    assert "\n" not in cancelaciones.SELECT_SOLICITUD
    assert "orden:orden_id(" in cancelaciones.SELECT_SOLICITUD


@pytest.mark.parametrize("motivo", ["", "   "])
def test_solicitud_exige_motivo(motivo):
    with pytest.raises(ValidationError):
        cancelaciones.SolicitudCreate(tipo="orden", id=UUID_VALIDO, motivo=motivo)


@pytest.mark.parametrize("datos", [
    {"tipo": "partida", "id": UUID_VALIDO, "motivo": "x"},
    {"tipo": "orden", "id": "no-es-uuid", "motivo": "x"},
])
def test_solicitud_mal_formada(datos):
    with pytest.raises(ValidationError):
        cancelaciones.SolicitudCreate(**datos)


def test_solicitud_recorta_motivo():
    s = cancelaciones.SolicitudCreate(tipo="requerimiento", id=UUID_VALIDO, motivo="  ya no se ocupa  ")
    assert s.motivo == "ya no se ocupa"


def test_rechazar_exige_respuesta_y_aprobar_no():
    with pytest.raises(ValidationError):
        cancelaciones.Resolucion(aprobar=False, respuesta="  ")
    assert cancelaciones.Resolucion(aprobar=True).respuesta is None
    assert cancelaciones.Resolucion(aprobar=False, respuesta=" sí se ocupa ").respuesta == "sí se ocupa"


@pytest.mark.parametrize("estado", ["borrador", "autorizacion", "autorizada"])
def test_orden_cancelable(estado):
    assert cc.bloqueo_orden(estado) is None


@pytest.mark.parametrize("estado", ["pagada", "recoleccion", "comprobacion", "cerrada", "rechazada"])
def test_orden_no_cancelable(estado):
    assert cc.bloqueo_orden(estado)


def test_estados_cancelables_son_los_de_contabilidad():
    from app.api import ordenes
    assert set(cc.ESTADOS_ORDEN_CANCELABLE) == ordenes.TRANSICIONES["rechazada"][0]
    assert set(cc.ETIQUETA_ESTADO) == set(ordenes.ESTADOS_ORDEN)


def test_se_permiten_varias_solicitudes_pendientes():
    from pathlib import Path
    sql = (Path(__file__).resolve().parent.parent / "migrations" / "2026-12-22_fase11_cancelaciones.sql").read_text("utf-8")
    assert "create unique index" not in sql.lower()


def test_requerimiento_cancelable_solo_pendiente():
    assert cc.bloqueo_requerimiento({"estado": "pendiente"}) is None
    assert "cancelado" in cc.bloqueo_requerimiento({"estado": "cancelado"})
    assert "#870" in cc.bloqueo_requerimiento({"estado": "en_orden", "orden": {"folio": 870}})
