-- Fase 10: precios con IVA incluido.
-- Idempotente. No recalcula órdenes existentes (todas quedan iva_incluido = false,
-- que es la cuenta de siempre).
--
-- iva_incluido = false (lo de siempre):
--   subtotal  = suma de las partidas
--   descuento = por importe o porcentaje del subtotal
--   iva       = 16 % de (subtotal - descuento), o 0 si con_iva = false
--   total     = subtotal - descuento + iva
--
-- iva_incluido = true (los precios de las partidas ya traen IVA):
--   bruto     = suma de las partidas (con IVA)
--   total     = bruto - descuento capturado (también con IVA)
--   base      = total / 1.16;  iva = total - base
--   subtotal  = bruto / 1.16;  descuento = subtotal - base   (ambos sin IVA)
--   Así se sigue cumpliendo total = subtotal - descuento + iva.

alter table public.ordenes_compra
  add column if not exists iva_incluido boolean not null default false;

comment on column public.ordenes_compra.iva_incluido is
  'true: los precios de las partidas ya incluyen el IVA (solo aplica si con_iva)';

create or replace function public.recalcular_totales_orden()
returns trigger
language plpgsql
as $function$
declare
  v_orden_id  uuid;
  v_suma      numeric(14,2);
  v_subtotal  numeric(14,2);
  v_descuento numeric(14,2);
  v_iva       numeric(14,2);
  v_total     numeric(14,2);
  v_base      numeric(14,2);
  o           record;
begin
  if (tg_op = 'DELETE') then
    v_orden_id := old.orden_id;
  else
    v_orden_id := new.orden_id;
  end if;

  select coalesce(sum(importe), 0) into v_suma
    from public.partidas where orden_id = v_orden_id;

  select descuento_tipo, descuento_valor, con_iva, iva_incluido into o
    from public.ordenes_compra where id = v_orden_id;

  v_descuento := case o.descuento_tipo
    when 'porcentaje' then round(v_suma * least(o.descuento_valor, 100) / 100, 2)
    when 'importe'    then least(round(o.descuento_valor, 2), v_suma)
    else 0 end;

  if coalesce(o.con_iva, true) and coalesce(o.iva_incluido, false) then
    v_total     := v_suma - v_descuento;
    v_base      := round(v_total / 1.16, 2);
    v_iva       := v_total - v_base;
    v_subtotal  := round(v_suma / 1.16, 2);
    v_descuento := v_subtotal - v_base;
  else
    v_subtotal := v_suma;
    v_iva := case when coalesce(o.con_iva, true)
      then round((v_subtotal - v_descuento) * 0.16, 2) else 0 end;
    v_total := v_subtotal - v_descuento + v_iva;
  end if;

  update public.ordenes_compra
     set subtotal  = v_subtotal,
         descuento = v_descuento,
         iva       = v_iva,
         total     = v_total
   where id = v_orden_id;

  return coalesce(new, old);
end;
$function$;

notify pgrst, 'reload schema';
