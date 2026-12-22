"""
app/api/cancelaciones.py
------------------------
Solicitudes de cancelación de órdenes y requerimientos.

Cualquier usuario la pide con un motivo; contabilidad (admin o pagos) la
aprueba, y entonces se cancela igual que si lo hubiera hecho directo, o la
rechaza diciendo por qué. Quien la pidió recibe el resultado en la campana.
"""

from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator

from app.auth import requiere_rol
from app.database import supabase, una_fila
from app.roles import ROLES_CONTABILIDAD, ROLES_TODOS
from app.utils import bandeja, notificaciones
from app.utils import cancelaciones as cc
from app.api import ordenes

router = APIRouter(prefix="/cancelaciones", tags=["Cancelaciones"])

# Una sola línea: PostgREST descarta los embeds de un select multilínea.
SELECT_SOLICITUD = (
    "*,solicitante:solicitado_por(id,nombre),resolvio:resuelto_por(id,nombre),"
    "orden:orden_id(id,folio,estado,total,proveedor:proveedor_id(nombre)),"
    "requerimiento:req_id(id,descripcion,cantidad,unidad,contrato,estado)"
)


def _uuid(valor: str) -> str:
    try:
        return str(UUID(str(valor)))
    except (ValueError, AttributeError, TypeError):
        raise ValueError("no es un identificador válido")


class SolicitudCreate(BaseModel):
    tipo: Literal["orden", "requerimiento"]
    id: str
    motivo: str = Field(max_length=500)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        return _uuid(v)

    @field_validator("motivo")
    @classmethod
    def _motivo(cls, v: str) -> str:
        limpio = (v or "").strip()
        if not limpio:
            raise ValueError("indica el motivo de la cancelación")
        return limpio


class Resolucion(BaseModel):
    aprobar: bool
    respuesta: Optional[str] = Field(default=None, max_length=500)

    @field_validator("respuesta")
    @classmethod
    def _respuesta(cls, v: Optional[str]) -> Optional[str]:
        return (v or "").strip() or None

    @model_validator(mode="after")
    def _motivo_al_rechazar(self):
        if not self.aprobar and not self.respuesta:
            raise ValueError("indica por qué se rechaza la cancelación")
        return self


def _sin_tabla(e: Exception) -> None:
    if bandeja.falta_tabla(e):
        raise HTTPException(status_code=503, detail=cc.FALTA_MIGRACION)
    raise e


def _objetivo(tipo: str, objetivo_id: str) -> dict:
    """La orden o el requerimiento, con lo necesario para validar y avisar."""
    if tipo == "orden":
        fila = una_fila(supabase.table("ordenes_compra").select("id,folio,estado,creado_por").eq("id", objetivo_id))
        if not fila:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        return fila
    fila = una_fila(
        supabase.table("requerimientos")
        .select("id,descripcion,estado,solicitante_id,orden:orden_id(folio)").eq("id", objetivo_id)
    )
    if not fila:
        raise HTTPException(status_code=404, detail="Requerimiento no encontrado")
    return fila


def _bloqueo(tipo: str, objetivo: dict) -> Optional[str]:
    return cc.bloqueo_orden(objetivo["estado"]) if tipo == "orden" else cc.bloqueo_requerimiento(objetivo)


def _nombre(tipo: str, objetivo: dict) -> str:
    if tipo == "orden":
        return f"la orden #{objetivo.get('folio')}"
    return f"el requerimiento «{objetivo.get('descripcion') or ''}»"


@router.get("")
def listar(
    estado: Optional[str] = Query("pendiente"),
    usuario=Depends(requiere_rol(*ROLES_TODOS)),
):
    """Contabilidad ve todas; los demás, solo las que pidieron."""
    query = supabase.table(cc.TABLA).select(SELECT_SOLICITUD).order("created_at", desc=True).limit(200)
    if estado and estado != "todas":
        query = query.eq("estado", estado)
    if usuario["rol"] not in ROLES_CONTABILIDAD:
        query = query.eq("solicitado_por", usuario["id"])
    try:
        filas = query.execute().data or []
    except Exception as e:
        if bandeja.falta_tabla(e):
            return {"solicitudes": [], "disponible": False}
        raise
    return {"solicitudes": filas, "disponible": True}


@router.post("", status_code=201)
def solicitar(body: SolicitudCreate, usuario=Depends(requiere_rol(*ROLES_TODOS))):
    objetivo = _objetivo(body.tipo, body.id)
    motivo = _bloqueo(body.tipo, objetivo)
    if motivo:
        raise HTTPException(status_code=409, detail=motivo)

    # Puede haber varias pendientes del mismo objetivo: cada quien deja su motivo.
    columna = "orden_id" if body.tipo == "orden" else "req_id"
    try:
        res = supabase.table(cc.TABLA).insert({
            "tipo": body.tipo,
            columna: body.id,
            "motivo": body.motivo,
            "solicitado_por": usuario["id"],
        }).execute()
    except Exception as e:
        _sin_tabla(e)

    nombre_usuario = usuario.get("nombre") or "Alguien"
    if body.tipo == "orden":
        ordenes.registrar_evento(body.id, "Cancelación solicitada", detalle=body.motivo, usuario_id=usuario["id"])
    bandeja.avisar_finanzas(
        f"{nombre_usuario} pide cancelar {_nombre(body.tipo, objetivo)}",
        body.motivo,
        orden_id=body.id if body.tipo == "orden" else None,
        tipo="cancelacion",
        actor=usuario["id"],
    )
    return res.data[0]


@router.post("/{solicitud_id}/resolver")
def resolver(
    solicitud_id: str,
    body: Resolucion,
    tareas: BackgroundTasks,
    usuario=Depends(requiere_rol(*ROLES_CONTABILIDAD)),
):
    try:
        sol = una_fila(
            supabase.table(cc.TABLA)
            .select("*,solicitante:solicitado_por(id,nombre)").eq("id", _uuid(solicitud_id))
        )
    except ValueError:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    except Exception as e:
        _sin_tabla(e)
    if not sol:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    if sol["estado"] != "pendiente":
        raise HTTPException(status_code=409, detail="Esta solicitud ya se resolvió")

    tipo = sol["tipo"]
    objetivo_id = sol["orden_id"] if tipo == "orden" else sol["req_id"]
    objetivo = _objetivo(tipo, objetivo_id)
    if body.aprobar:
        bloqueo = _bloqueo(tipo, objetivo)
        if bloqueo:
            raise HTTPException(status_code=409, detail=f"{bloqueo}. Rechaza la solicitud para cerrarla.")

    # Se marca primero, condicionado a que siga pendiente: dos personas que
    # resuelven a la vez no cancelan dos veces.
    marcada = supabase.table(cc.TABLA).update({
        "estado": "aprobada" if body.aprobar else "rechazada",
        "resuelto_por": usuario["id"],
        "respuesta": body.respuesta,
        "resuelto_at": datetime.now(timezone.utc).isoformat(),
    }).eq("id", sol["id"]).eq("estado", "pendiente").execute()
    if not marcada.data:
        raise HTTPException(status_code=409, detail="Esta solicitud ya se resolvió")

    solicitante = (sol.get("solicitante") or {}).get("nombre") or "un usuario"
    if body.aprobar:
        detalle = f"Solicitada por {solicitante}: {sol['motivo']}"
        if body.respuesta:
            detalle += f" · {body.respuesta}"
        if tipo == "orden":
            supabase.table("ordenes_compra").update({"estado": "rechazada"}).eq("id", objetivo_id).execute()
            ordenes._liberar_requerimientos(objetivo_id)
            ordenes.registrar_evento(objetivo_id, "Cancelada", detalle=detalle, usuario_id=usuario["id"])
            ordenes._avisar(tareas, notificaciones.resultado_autorizacion, objetivo_id, "cancelada", sol["motivo"])
        else:
            supabase.table("requerimientos").update({"estado": "cancelado"}) \
                .eq("id", objetivo_id).eq("estado", "pendiente").execute()
    elif tipo == "orden":
        ordenes.registrar_evento(objetivo_id, "Cancelación rechazada", detalle=body.respuesta, usuario_id=usuario["id"])

    # Al cancelar, las demás solicitudes del mismo objetivo quedan aprobadas también.
    resueltas = [sol]
    if body.aprobar:
        columna = "orden_id" if tipo == "orden" else "req_id"
        resueltas += cc.cerrar_pendientes(columna, objetivo_id, usuario["id"],
                                          body.respuesta or "Cancelada por otra solicitud")

    resultado = "aprobó" if body.aprobar else "rechazó"
    avisados = {usuario["id"]}
    for s in resueltas:
        quien = s.get("solicitado_por")
        if not quien or quien in avisados:
            continue
        avisados.add(quien)
        bandeja.avisar(
            [quien],
            f"{usuario.get('nombre') or 'Contabilidad'} {resultado} cancelar {_nombre(tipo, objetivo)}",
            body.respuesta or s["motivo"],
            orden_id=objetivo_id if tipo == "orden" else None,
            tipo="cancelacion",
            creado_por=usuario["id"],
        )
    return marcada.data[0]
