"""
app/utils/cancelaciones.py
--------------------------
Solicitudes de cancelación: cualquier usuario pide cancelar una orden o un
requerimiento con un motivo y contabilidad la aprueba o la rechaza.

Todo lo que lee la tabla tolera que falte la migración (fase 11): sin ella
las pantallas se ven como antes y solo pedir una cancelación avisa que falta.
"""

from datetime import datetime, timezone
from typing import Optional

from app.database import supabase
from app.utils import bandeja
from app.utils.bandeja import falta_tabla

TABLA = "solicitudes_cancelacion"

FALTA_MIGRACION = (
    "Falta crear la tabla de solicitudes de cancelación (migración fase 11). "
    "Pide al administrador que la corra."
)

# Mismos estados desde los que contabilidad cancela una orden directamente.
ESTADOS_ORDEN_CANCELABLE = ("borrador", "autorizacion", "autorizada")

ETIQUETA_ESTADO = {
    "borrador": "borrador", "autorizacion": "en autorización", "autorizada": "autorizada",
    "pagada": "pagada", "recoleccion": "en logística", "comprobacion": "por comprobar",
    "cerrada": "cerrada", "rechazada": "cancelada",
}


def bloqueo_orden(estado: str) -> Optional[str]:
    """Por qué no se puede cancelar una orden en este estado (None si sí se puede)."""
    if estado == "rechazada":
        return "La orden ya está cancelada"
    if estado not in ESTADOS_ORDEN_CANCELABLE:
        return (
            f"La orden ya está {ETIQUETA_ESTADO.get(estado, estado)}: solo se cancelan órdenes "
            "en borrador, en autorización o autorizadas que aún no se pagan"
        )
    return None


def bloqueo_requerimiento(req: dict) -> Optional[str]:
    estado = req.get("estado")
    if estado == "cancelado":
        return "El requerimiento ya está cancelado"
    if estado == "en_orden":
        folio = (req.get("orden") or {}).get("folio")
        donde = f"la orden #{folio}" if folio else "una orden"
        return f"El requerimiento ya está en {donde}: pide cancelar la orden o quítalo de ella"
    if estado != "pendiente":
        return f"El requerimiento está en '{estado}' y no se puede cancelar"
    return None


def pendientes_de(columna: str, valor: str) -> list[dict]:
    """Solicitudes pendientes de una orden (orden_id) o requerimiento (req_id), la más antigua primero."""
    try:
        return (
            supabase.table(TABLA)
            .select("id,motivo,created_at,solicitante:solicitado_por(id,nombre)")
            .eq(columna, valor).eq("estado", "pendiente").order("created_at").execute()
        ).data or []
    except Exception as e:
        if falta_tabla(e):
            return []
        raise


def pendientes_de_requerimientos(ids: list[str]) -> dict[str, list[dict]]:
    """req_id → sus solicitudes pendientes, para marcar la lista de requerimientos."""
    resultado: dict[str, list[dict]] = {}
    ids = list(ids)
    try:
        for i in range(0, len(ids), 50):
            for f in (
                supabase.table(TABLA)
                .select("id,req_id,motivo,created_at,solicitante:solicitado_por(id,nombre)")
                .in_("req_id", ids[i:i + 50]).eq("estado", "pendiente").order("created_at").execute()
            ).data or []:
                resultado.setdefault(f["req_id"], []).append(f)
    except Exception as e:
        if not falta_tabla(e):
            print(f"[CANCELACIONES] no se leyeron las pendientes: {e}")
        return {}
    return resultado


def cerrar_pendientes(columna: str, valor: str, usuario_id: str, respuesta: str) -> list[dict]:
    """Ya se canceló: las solicitudes que seguían pendientes quedan aprobadas.

    Devuelve las que cerró, para avisar a quienes las pidieron.
    """
    try:
        return supabase.table(TABLA).update({
            "estado": "aprobada",
            "resuelto_por": usuario_id,
            "respuesta": respuesta,
            "resuelto_at": datetime.now(timezone.utc).isoformat(),
        }).eq(columna, valor).eq("estado", "pendiente").execute().data or []
    except Exception as e:
        if not falta_tabla(e):
            print(f"[CANCELACIONES] no se cerró la solicitud de {columna}={valor}: {e}")
        return []


def cerrar_y_avisar(columna: str, valor: str, usuario: dict, que: str, orden_id: str = None) -> None:
    """Cancelación directa: cierra las solicitudes pendientes y avisa a quienes las pidieron."""
    cerradas = cerrar_pendientes(columna, valor, usuario["id"], "Cancelada directamente por contabilidad")
    quienes = {s.get("solicitado_por") for s in cerradas} - {None, usuario["id"]}
    if quienes:
        bandeja.avisar(list(quienes), f"{usuario.get('nombre') or 'Contabilidad'} canceló {que}",
                       "Atendió tu solicitud de cancelación", orden_id=orden_id,
                       tipo="cancelacion", creado_por=usuario["id"])
