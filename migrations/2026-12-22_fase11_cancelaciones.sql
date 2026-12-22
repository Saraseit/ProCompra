-- Fase 11: solicitudes de cancelación.
-- Cualquier usuario pide cancelar una orden o un requerimiento con un motivo;
-- contabilidad (admin o pagos) la aprueba o la rechaza.
-- Idempotente: se puede correr más de una vez.

create table if not exists public.solicitudes_cancelacion (
  id              uuid primary key default gen_random_uuid(),
  tipo            text not null check (tipo in ('orden', 'requerimiento')),
  orden_id        uuid references public.ordenes_compra(id) on delete cascade,
  req_id          uuid references public.requerimientos(id) on delete cascade,
  motivo          text not null,
  estado          text not null default 'pendiente'
                  check (estado in ('pendiente', 'aprobada', 'rechazada')),
  solicitado_por  uuid references public.usuarios(id) on delete set null,
  resuelto_por    uuid references public.usuarios(id) on delete set null,
  respuesta       text,
  resuelto_at     timestamptz,
  created_at      timestamptz not null default now(),
  constraint solicitudes_cancelacion_objetivo check (
    (tipo = 'orden' and orden_id is not null and req_id is null) or
    (tipo = 'requerimiento' and req_id is not null and orden_id is null)
  )
);

-- Una sola solicitud pendiente por orden y por requerimiento.
create unique index if not exists solicitudes_cancelacion_orden_pendiente
  on public.solicitudes_cancelacion(orden_id) where estado = 'pendiente' and orden_id is not null;
create unique index if not exists solicitudes_cancelacion_req_pendiente
  on public.solicitudes_cancelacion(req_id) where estado = 'pendiente' and req_id is not null;
create index if not exists solicitudes_cancelacion_estado_idx
  on public.solicitudes_cancelacion(estado, created_at desc);

-- El backend usa la service_role key; sin políticas, nadie más puede leerla.
alter table public.solicitudes_cancelacion enable row level security;

notify pgrst, 'reload schema';
