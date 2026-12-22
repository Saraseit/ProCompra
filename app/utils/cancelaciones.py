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


def pendiente_de(columna: str, valor: str) -> Optional[dict]:
    """Solicitud pendiente de una orden (orden_id) o requerimiento (req_id)."""
    try:
        filas = (
            supabase.table(TABLA)
            .select("id,motivo,created_at,solicitante:solicitado_por(id,nombre)")
            .eq(columna, valor).eq("estado", "pendiente").limit(1).execute()
        ).data or []
    except Exception as e:
        if falta_tabla(e):
            return None
        raise
    return filas[0] if filas else None


def pendientes_de_requerimientos(ids: list[str]) -> dict[str, dict]:
    """req_id → solicitud pendiente, para marcar la lista de requerimientos."""
    resultado: dict[str, dict] = {}
    ids = list(ids)
    try:
        for i in range(0, len(ids), 50):
            for f in (
                supabase.table(TABLA)
                .select("id,req_id,motivo,created_at,solicitante:solicitado_por(id,nombre)")
                .in_("req_id", ids[i:i + 50]).eq("estado", "pendiente").execute()
            ).data or []:
                resultado[f["req_id"]] = f
    except Exception as e:
        if not falta_tabla(e):
            print(f"[CANCELACIONES] no se leyeron las pendientes: {e}")
        return {}
    return resultado


def cerrar_pendientes(columna: str, valor: str, usuario_id: str, respuesta: str) -> None:
    """Contabilidad canceló directamente: la solicitud pendiente queda aprobada."""
    try:
        supabase.table(TABLA).update({
            "estado": "aprobada",
            "resuelto_por": usuario_id,
            "respuesta": respuesta,
            "resuelto_at": datetime.now(timezone.utc).isoformat(),
        }).eq(columna, valor).eq("estado", "pendiente").execute()
    except Exception as e:
        if not falta_tabla(e):
            print(f"[CANCELACIONES] no se cerró la solicitud de {columna}={valor}: {e}")
