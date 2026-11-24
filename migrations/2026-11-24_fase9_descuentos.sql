-- Fase 9: descuento y orden sin IVA.
-- Idempotente. No recalcula órdenes existentes: sin descuento y con IVA la
-- cuenta es la misma de siempre.
--
-- subtotal  = suma de las partidas (antes del descuento, como en el CFDI)
-- descuento = por importe (tope: el subtotal) o por porcentaje del subtotal
-- iva       = 16 % de (subtotal - descuento), o 0 si la orden va sin IVA
-- total     = subtotal - descuento + iva

alter table public.ordenes_compra
  add column if not exists descuento_tipo  text,
  add column if not exists descuento_valor numeric(14,4) not null default 0,
  add column if not exists descuento       numeric(14,2) not null default 0,
  add column if not exists con_iva         boolean not null default true;

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'ordenes_compra_descuento_ck') then
    alter table public.ordenes_compra add constraint ordenes_compra_descuento_ck check (
      descuento_valor >= 0
      and (descuento_tipo is null or descuento_tipo in ('importe', 'porcentaje'))
      and (descuento_tipo is distinct from 'porcentaje' or descuento_valor <= 100)
    );
  end if;
end $$;

comment on column public.ordenes_compra.descuento_tipo  is 'importe | porcentaje | null (sin descuento)';
comment on column public.ordenes_compra.descuento_valor is 'Lo capturado: pesos si es importe, % si es porcentaje';
comment on column public.ordenes_compra.descuento       is 'Descuento en pesos ya calculado (se resta antes del IVA)';
comment on column public.ordenes_compra.con_iva         is 'false: la orden se captura o paga sin IVA';

-- El trigger de partidas ya considera descuento e IVA.
create or replace function public.recalcular_totales_orden()
returns trigger
language plpgsql
as $function$
declare
  v_orden_id  uuid;
  v_subtotal  numeric(14,2);
  v_descuento numeric(14,2);
  v_iva       numeric(14,2);
  o           record;
begin
  if (tg_op = 'DELETE') then
    v_orden_id := old.orden_id;
  else
    v_orden_id := new.orden_id;
  end if;

  select coalesce(sum(importe), 0) into v_subtotal
    from public.partidas where orden_id = v_orden_id;

  select descuento_tipo, descuento_valor, con_iva into o
    from public.ordenes_compra where id = v_orden_id;

  v_descuento := case o.descuento_tipo
    when 'porcentaje' then round(v_subtotal * least(o.descuento_valor, 100) / 100, 2)
    when 'importe'    then least(round(o.descuento_valor, 2), v_subtotal)
    else 0 end;
  v_iva := case when coalesce(o.con_iva, true)
    then round((v_subtotal - v_descuento) * 0.16, 2) else 0 end;

  update public.ordenes_compra
     set subtotal  = v_subtotal,
         descuento = v_descuento,
         iva       = v_iva,
         total     = v_subtotal - v_descuento + v_iva
   where id = v_orden_id;

  return coalesce(new, old);
end;
$function$;

notify pgrst, 'reload schema';
