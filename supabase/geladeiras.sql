-- =====================================================================================
-- Portal Execução – aba GELADEIRAS (CPI, venda zero por cliente, tratativas e supervisores)
-- Rode este arquivo inteiro em: Supabase (projeto do PORTAL) → SQL Editor → New query → Run
-- Pode rodar mais de uma vez: não apaga dados. Depende do schema.sql já aplicado.
-- =====================================================================================

-- ---------- tabelas ----------
create table if not exists public.gel_sv (sv text primary key, gc text not null references public.gerencias(gc) on update cascade);
create table if not exists public.usuario_sv (             -- supervisor: enxerga só as supervisões vinculadas
  usuario_id uuid not null references public.perfis(id) on delete cascade,
  sv text not null references public.gel_sv(sv),
  primary key (usuario_id, sv)
);
create table if not exists public.gel_cargas (
  data date not null, tipo text not null check (tipo in ('VZ', 'CPI')), arquivo text not null default '', linhas int not null,
  enviado_em timestamptz not null default now(), enviado_por uuid default auth.uid(), primary key (data, tipo)
);
alter table public.gel_cargas drop constraint if exists gel_cargas_tipo_check;
alter table public.gel_cargas add constraint gel_cargas_tipo_check check (tipo in ('VZ', 'CPI', 'SV', 'RT'));   -- SV = base por supervisão, RT = base por rota
alter table public.gel_cargas add column if not exists meta_total numeric;     -- CPI: meta da empresa (linha Totais da planilha)
create table if not exists public.gel_vz (                 -- lista de venda zero de cada dia (guarda 62 dias)
  data date not null, cod text not null, nome text not null, gc text not null references public.gerencias(gc) on update cascade, sv text not null,
  rota text not null default '', dia text not null default '', lote text not null default '', ult date, q int not null check (q > 0),
  desde date not null,                                     -- primeiro dia seguido em que o cliente aparece na lista
  primary key (data, cod)
);
create table if not exists public.gel_vz_dia (             -- totais por dia e supervisão (guarda sempre: é a evolução)
  data date not null, gc text not null references public.gerencias(gc) on update cascade, sv text not null, clientes int not null, q int not null, primary key (data, sv)
);
create table if not exists public.gel_saidas (             -- quem saiu da lista (preenchida sozinha a cada carga)
  id bigserial primary key, data date not null, cod text not null, nome text not null, gc text not null references public.gerencias(gc) on update cascade, sv text not null, q int not null,
  unique (data, cod)
);
alter table public.gel_saidas drop column if exists motivo, drop column if exists por_nome, drop column if exists em;   -- versão anterior pedia o motivo à mão
drop function if exists public.gel_motivo_saida(bigint[], text);
create table if not exists public.gel_trat (               -- tratativas: cada gravação é uma linha (histórico); vale a última
  id bigserial primary key, cod text not null, gc text not null references public.gerencias(gc) on update cascade, sv text not null,
  motivo text not null default '', acao text not null default '', responsavel text not null default '', prazo date,
  situacao text not null check (situacao in ('Pendente', 'Em andamento', 'Resolvida')), obs text not null default '',
  criado_em timestamptz not null default now(), criado_por uuid default auth.uid(), criado_por_nome text not null default ''
);
create index if not exists gel_trat_cod on public.gel_trat (cod, id desc);
alter table public.gel_trat add column if not exists nome text not null default '';      -- nome, geladeiras e rota no dia da tratativa: o cliente pode sair da lista depois
alter table public.gel_trat add column if not exists q int;
alter table public.gel_trat add column if not exists rota text not null default '';
create table if not exists public.gel_cpi (
  data date not null, gc text not null references public.gerencias(gc) on update cascade, base int not null check (base > 0), vz int not null, perdidas int not null,
  meta numeric not null, meta_vz numeric not null default 0, inst_liq int not null default 0, meta_inst numeric not null default 0, primary key (data, gc)
);
create table if not exists public.gel_base_sv (             -- página SUPERVISOR do relatório: base instalada por supervisão (dá o % de venda zero)
  data date not null, sv text not null, gc text not null references public.gerencias(gc) on update cascade, base int not null check (base > 0), vz int not null,
  inst_liq int not null default 0, perdidas int, primary key (data, sv)   -- perdidas: só se um dia a coluna vier na planilha
);
create table if not exists public.gel_base_rota (           -- página ROTA do relatório: base instalada por rota
  data date not null, rota text not null, sv text not null, gc text not null references public.gerencias(gc) on update cascade, base int not null check (base > 0), vz int not null,
  inst_liq int not null default 0, primary key (data, rota)
);
create table if not exists public.usuario_gdm (             -- perfil "Consulta GDM": vê todas as gerências só nos Indicadores GDM, sem gravar nada
  usuario_id uuid primary key references public.perfis(id) on delete cascade
);

-- ---------- quem enxerga o quê ----------
create or replace function public.minhas_svs() returns setof text language sql stable security definer set search_path = public as $$
  select us.sv from usuario_sv us join perfis p on p.id = us.usuario_id where p.id = auth.uid() and p.ativo and p.pode_ver $$;
-- só para leitura: não entra em gel_pode, que libera gravar tratativa
create or replace function public.gel_ve_tudo() returns boolean language sql stable security definer set search_path = public as $$
  select exists (select 1 from usuario_gdm u join perfis p on p.id = u.usuario_id where p.id = auth.uid() and p.ativo and p.pode_ver) $$;
create or replace function public.gel_pode(g text, s text) returns boolean language sql stable security definer set search_path = public as $$
  select public.eh_admin() or (public.pode_ver() and (g in (select public.minhas_gcs()) or s in (select public.minhas_svs()))) $$;

do $$ declare t text; begin
  foreach t in array array['gel_sv','usuario_sv','usuario_gdm','gel_cargas','gel_vz','gel_vz_dia','gel_saidas','gel_trat','gel_cpi','gel_base_sv','gel_base_rota'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from anon, authenticated', t);
    execute format('grant select on public.%I to authenticated', t);
    execute format('grant all on public.%I to service_role', t);
  end loop;
  foreach t in array array['gel_vz','gel_vz_dia','gel_saidas','gel_trat','gel_base_sv','gel_base_rota'] loop
    execute format('drop policy if exists %I on public.%I', t || '_ler', t);
    execute format('create policy %I on public.%I for select to authenticated using ((select public.eh_admin()) or (select public.gel_ve_tudo()) or ((select public.pode_ver()) and (gc in (select public.minhas_gcs()) or sv in (select public.minhas_svs()))))', t || '_ler', t);
  end loop;
end $$;
grant insert, delete on public.usuario_sv, public.usuario_gdm to authenticated;
drop policy if exists ugd_ler on public.usuario_gdm;       create policy ugd_ler on public.usuario_gdm for select to authenticated using (usuario_id = auth.uid() or public.eh_admin());
drop policy if exists ugd_criar on public.usuario_gdm;     create policy ugd_criar on public.usuario_gdm for insert to authenticated with check (public.eh_admin());
drop policy if exists ugd_excluir on public.usuario_gdm;   create policy ugd_excluir on public.usuario_gdm for delete to authenticated using (public.eh_admin());
drop policy if exists gel_cpi_ler on public.gel_cpi;       create policy gel_cpi_ler on public.gel_cpi for select to authenticated using ((select public.eh_admin()) or (select public.gel_ve_tudo()) or ((select public.pode_ver()) and gc in (select public.minhas_gcs())));
drop policy if exists gel_cargas_ler on public.gel_cargas; create policy gel_cargas_ler on public.gel_cargas for select to authenticated using (true);
drop policy if exists gel_sv_ler on public.gel_sv;         create policy gel_sv_ler on public.gel_sv for select to authenticated using ((select public.eh_admin()));
drop policy if exists usv_ler on public.usuario_sv;        create policy usv_ler on public.usuario_sv for select to authenticated using (usuario_id = auth.uid() or public.eh_admin());
drop policy if exists usv_criar on public.usuario_sv;      create policy usv_criar on public.usuario_sv for insert to authenticated with check (public.eh_admin());
drop policy if exists usv_excluir on public.usuario_sv;    create policy usv_excluir on public.usuario_sv for delete to authenticated using (public.eh_admin());
-- as demais tabelas só são gravadas pelas funções abaixo, que conferem a permissão

-- ---------- cargas (só administrador) ----------
-- administrador no portal ou o robô do GitHub (chave service_role, que só existe nos segredos do repositório)
create or replace function public.gel_pode_carregar() returns boolean language sql stable security definer set search_path = public as $$
  select public.eh_admin() or coalesce(nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'role', '') = 'service_role' or coalesce(current_setting('role', true), '') = 'service_role' $$;

-- aceita lista de qualquer dia já passado. Lista retroativa entra no meio do histórico: refaz "quem saiu" e "na lista desde" do dia seguinte,
-- e a lista que o portal mostra continua sendo a mais nova
create or replace function public.gel_carregar_vz(p_data date, p_arquivo text, p_linhas jsonb) returns jsonb language plpgsql security definer set search_path = public as $$
declare v_ant date; v_prox date; v_max date; v_seg date; v_novo int; v_saiu int := 0; v_mes_ant boolean; v_mes_prox boolean;
begin
  if not public.gel_pode_carregar() then raise exception 'Só o administrador pode enviar planilhas.'; end if;
  perform pg_advisory_xact_lock(7302901);
  if p_data > (now() at time zone 'America/Sao_Paulo')::date then raise exception 'A data da planilha está no futuro.'; end if;
  if jsonb_typeof(p_linhas) <> 'array' or jsonb_array_length(p_linhas) = 0 then raise exception 'A planilha não tem clientes.'; end if;
  select max(data) into v_ant from gel_cargas where tipo = 'VZ' and data < p_data;
  select min(data) into v_prox from gel_cargas where tipo = 'VZ' and data > p_data;
  v_mes_ant := coalesce(date_trunc('month', v_ant) = date_trunc('month', p_data), false);
  -- o dia seguinte só é refeito se o detalhe dele ainda estiver guardado
  if v_prox is not null and not exists (select 1 from gel_vz where data = v_prox) then v_prox := null; end if;
  v_mes_prox := coalesce(date_trunc('month', v_prox) = date_trunc('month', p_data), false);

  create temp table _n on commit drop as
    select x.cod, x.nome, x.gc, x.sv, coalesce(x.rota, '') rota, coalesce(x.dia, '') dia, coalesce(x.lote, '') lote, x.ult, x.q, coalesce(a.desde, m.desde, p_data) desde
    from jsonb_to_recordset(p_linhas) x(cod text, nome text, gc text, sv text, rota text, dia text, lote text, ult date, q int)
    left join gel_vz a on a.data = v_ant and a.cod = x.cod left join gel_vz m on m.data = p_data and m.cod = x.cod;
  if exists (select 1 from gel_cargas where data > p_data) then      -- retroativa: não troca a gerência de supervisão já conhecida
    insert into gel_sv (sv, gc) select distinct on (sv) sv, gc from _n order by sv on conflict (sv) do nothing;
  else
    insert into gel_sv (sv, gc) select distinct on (sv) sv, gc from _n order by sv on conflict (sv) do update set gc = excluded.gc;
  end if;

  -- saiu nesta data: estava na lista anterior do mesmo mês, ou na versão anterior desta mesma data (reenvio). Virada do mês: a lista recomeça
  insert into gel_saidas (data, cod, nome, gc, sv, q)
    select distinct on (a.cod) p_data, a.cod, a.nome, a.gc, a.sv, a.q from gel_vz a
    where (a.data = p_data or (a.data = v_ant and v_mes_ant)) and not exists (select 1 from _n where _n.cod = a.cod) order by a.cod, a.data desc
    on conflict (data, cod) do nothing;
  get diagnostics v_saiu = row_count;
  delete from gel_saidas s using _n where s.data = p_data and s.cod = _n.cod;   -- reenvio no mesmo dia: quem voltou não saiu

  if v_prox is not null then
    if v_mes_prox then
      delete from gel_saidas s where s.data = v_prox and exists (select 1 from gel_saidas x where x.data = p_data and x.cod = s.cod);   -- já tinha saído nesta data
      insert into gel_saidas (data, cod, nome, gc, sv, q)
        select v_prox, n.cod, n.nome, n.gc, n.sv, n.q from _n n where not exists (select 1 from gel_vz v where v.data = v_prox and v.cod = n.cod) on conflict (data, cod) do nothing;
    end if;
    update gel_vz g set desde = z.novo
      from (select p.cod, p.desde velho, coalesce(n.desde, v_prox) novo from gel_vz p left join _n n on n.cod = p.cod where p.data = v_prox) z
      where g.cod = z.cod and g.data >= v_prox and g.desde = z.velho and z.novo <> z.velho;
  end if;

  delete from gel_vz where data = p_data; delete from gel_vz_dia where data = p_data;
  insert into gel_vz (data, cod, nome, gc, sv, rota, dia, lote, ult, q, desde) select p_data, cod, nome, gc, sv, rota, dia, lote, ult, q, desde from _n;
  get diagnostics v_novo = row_count;
  insert into gel_vz_dia (data, gc, sv, clientes, q) select p_data, min(gc), sv, count(*), sum(q) from _n group by sv;
  insert into gel_cargas (data, tipo, arquivo, linhas) values (p_data, 'VZ', left(p_arquivo, 200), v_novo)
    on conflict (data, tipo) do update set arquivo = excluded.arquivo, linhas = excluded.linhas, enviado_em = now(), enviado_por = auth.uid();
  -- o detalhe por cliente fica por 62 dias (e sempre o das duas últimas listas); os totais do dia ficam para sempre
  select max(data) into v_max from gel_cargas where tipo = 'VZ'; select max(data) into v_seg from gel_cargas where tipo = 'VZ' and data < v_max;
  delete from gel_vz where data < least(coalesce(v_seg, v_max), v_max - 62);
  drop table _n;
  return jsonb_build_object('clientes', v_novo, 'sairam', v_saiu, 'atual', v_max);
end $$;

create or replace function public.gel_carregar_cpi(p_data date, p_arquivo text, p_linhas jsonb, p_meta numeric default null) returns jsonb language plpgsql security definer set search_path = public as $$
declare v_n int; v_base numeric; v_ref numeric;
begin
  if not public.gel_pode_carregar() then raise exception 'Só o administrador pode enviar planilhas.'; end if;
  perform pg_advisory_xact_lock(7302902);
  if p_data > (now() at time zone 'America/Sao_Paulo')::date then raise exception 'A data da planilha está no futuro.'; end if;
  if jsonb_typeof(p_linhas) <> 'array' or jsonb_array_length(p_linhas) = 0 then raise exception 'A planilha não tem gerências.'; end if;
  select sum((x->>'base')::numeric) into v_base from jsonb_array_elements(p_linhas) x;
  select sum(base) into v_ref from gel_cpi where data = (select max(data) from gel_cpi where data <> p_data);
  if v_ref is not null and v_base not between v_ref * 0.6 and v_ref * 1.6 then
    raise exception 'A base instalada desta planilha (%) é muito diferente da última carga (%). O relatório parece ter saído com filtro.', v_base, v_ref; end if;
  delete from gel_cpi where data = p_data;
  insert into gel_cpi (data, gc, base, vz, perdidas, meta, meta_vz, inst_liq, meta_inst)
    select p_data, x.gc, x.base, x.vz, x.perdidas, x.meta, coalesce(x.meta_vz, 0), coalesce(x.inst_liq, 0), coalesce(x.meta_inst, 0)
    from jsonb_to_recordset(p_linhas) x(gc text, base int, vz int, perdidas int, meta numeric, meta_vz numeric, inst_liq int, meta_inst numeric);
  get diagnostics v_n = row_count;
  insert into gel_cargas (data, tipo, arquivo, linhas, meta_total) values (p_data, 'CPI', left(p_arquivo, 200), v_n, p_meta)
    on conflict (data, tipo) do update set meta_total = excluded.meta_total, arquivo = excluded.arquivo, linhas = excluded.linhas, enviado_em = now(), enviado_por = auth.uid();
  return jsonb_build_object('gerencias', v_n);
end $$;

create or replace function public.gel_carregar_sv(p_data date, p_arquivo text, p_linhas jsonb) returns jsonb language plpgsql security definer set search_path = public as $$
declare v_n int; v_base numeric; v_ref numeric;
begin
  if not public.gel_pode_carregar() then raise exception 'Só o administrador pode enviar planilhas.'; end if;
  perform pg_advisory_xact_lock(7302903);
  if p_data > (now() at time zone 'America/Sao_Paulo')::date then raise exception 'A data da planilha está no futuro.'; end if;
  if jsonb_typeof(p_linhas) <> 'array' or jsonb_array_length(p_linhas) = 0 then raise exception 'A planilha não tem supervisões.'; end if;
  select sum((x->>'base')::numeric) into v_base from jsonb_array_elements(p_linhas) x;
  select sum(base) into v_ref from gel_base_sv where data = (select max(data) from gel_base_sv where data <> p_data);
  if v_ref is not null and v_base not between v_ref * 0.6 and v_ref * 1.6 then
    raise exception 'A base instalada desta planilha (%) é muito diferente da última carga (%). O relatório parece ter saído com filtro.', v_base, v_ref; end if;
  if exists (select 1 from gel_cargas where data > p_data) then      -- retroativa: não troca a gerência de supervisão já conhecida
    insert into gel_sv (sv, gc) select x.sv, x.gc from jsonb_to_recordset(p_linhas) x(sv text, gc text) on conflict (sv) do nothing;
  else
    insert into gel_sv (sv, gc) select x.sv, x.gc from jsonb_to_recordset(p_linhas) x(sv text, gc text) on conflict (sv) do update set gc = excluded.gc;
  end if;
  delete from gel_base_sv where data = p_data;
  insert into gel_base_sv (data, sv, gc, base, vz, inst_liq, perdidas)
    select p_data, x.sv, x.gc, x.base, x.vz, coalesce(x.inst_liq, 0), x.perdidas from jsonb_to_recordset(p_linhas) x(sv text, gc text, base int, vz int, inst_liq int, perdidas int);
  get diagnostics v_n = row_count;
  insert into gel_cargas (data, tipo, arquivo, linhas) values (p_data, 'SV', left(p_arquivo, 200), v_n)
    on conflict (data, tipo) do update set arquivo = excluded.arquivo, linhas = excluded.linhas, enviado_em = now(), enviado_por = auth.uid();
  return jsonb_build_object('supervisoes', v_n);
end $$;

-- página ROTA do relatório: base e venda zero por rota
create or replace function public.gel_carregar_rota(p_data date, p_arquivo text, p_linhas jsonb) returns jsonb language plpgsql security definer set search_path = public as $$
declare v_n int; v_base numeric; v_ref numeric;
begin
  if not public.gel_pode_carregar() then raise exception 'Só o administrador pode enviar planilhas.'; end if;
  perform pg_advisory_xact_lock(7302904);
  if p_data > (now() at time zone 'America/Sao_Paulo')::date then raise exception 'A data da planilha está no futuro.'; end if;
  if jsonb_typeof(p_linhas) <> 'array' or jsonb_array_length(p_linhas) = 0 then raise exception 'A planilha não tem rotas.'; end if;
  select sum((x->>'base')::numeric) into v_base from jsonb_array_elements(p_linhas) x;
  select sum(base) into v_ref from gel_base_rota where data = (select max(data) from gel_base_rota where data <> p_data);
  if v_ref is null then select sum(base) into v_ref from gel_base_sv where data = (select max(data) from gel_base_sv); end if;   -- primeira carga: compara com a dos supervisores
  if v_ref is not null and v_base not between v_ref * 0.6 and v_ref * 1.6 then
    raise exception 'A base instalada desta planilha (%) é muito diferente da última carga (%). O relatório parece ter saído com filtro.', v_base, v_ref; end if;
  if exists (select 1 from gel_cargas where data > p_data) then      -- retroativa: não troca a gerência de supervisão já conhecida
    insert into gel_sv (sv, gc) select distinct on (x.sv) x.sv, x.gc from jsonb_to_recordset(p_linhas) x(sv text, gc text) on conflict (sv) do nothing;
  else
    insert into gel_sv (sv, gc) select distinct on (x.sv) x.sv, x.gc from jsonb_to_recordset(p_linhas) x(sv text, gc text) on conflict (sv) do update set gc = excluded.gc;
  end if;
  delete from gel_base_rota where data = p_data;
  insert into gel_base_rota (data, rota, sv, gc, base, vz, inst_liq)
    select p_data, x.rota, x.sv, x.gc, x.base, x.vz, coalesce(x.inst_liq, 0) from jsonb_to_recordset(p_linhas) x(rota text, sv text, gc text, base int, vz int, inst_liq int);
  get diagnostics v_n = row_count;
  insert into gel_cargas (data, tipo, arquivo, linhas) values (p_data, 'RT', left(p_arquivo, 200), v_n)
    on conflict (data, tipo) do update set arquivo = excluded.arquivo, linhas = excluded.linhas, enviado_em = now(), enviado_por = auth.uid();
  return jsonb_build_object('rotas', v_n);
end $$;

-- ---------- tratativas (administrador, gerente e supervisor, cada um no seu alcance) ----------
create or replace function public.gel_tratar(p_cod text, p_motivo text, p_acao text, p_responsavel text, p_prazo date, p_situacao text, p_obs text) returns jsonb
language plpgsql security definer set search_path = public as $$
declare c gel_vz; r gel_trat;
begin
  select * into c from gel_vz where cod = p_cod and data = (select max(data) from gel_cargas where tipo = 'VZ');
  if not found or not public.gel_pode(c.gc, c.sv) then raise exception 'Cliente não encontrado na lista atual ou fora do seu acesso.'; end if;
  insert into gel_trat (cod, nome, q, rota, gc, sv, motivo, acao, responsavel, prazo, situacao, obs, criado_por_nome)
    values (c.cod, c.nome, c.q, c.rota, c.gc, c.sv, left(coalesce(p_motivo, ''), 80), left(coalesce(p_acao, ''), 80), left(coalesce(p_responsavel, ''), 80), p_prazo, p_situacao, left(coalesce(p_obs, ''), 1000),
            coalesce((select nome from perfis where id = auth.uid()), ''))
    returning * into r;
  return jsonb_build_object('m', r.motivo, 'a', r.acao, 'r', r.responsavel, 'p', r.prazo, 's', r.situacao, 'o', r.obs, 'por', r.criado_por_nome, 'em', r.criado_em);
end $$;

-- ---------- leitura (a RLS filtra: cada um recebe só o que pode ver) ----------
-- marca leve: o portal só baixa a lista de novo quando ela muda
create or replace function public.gel_marca() returns text language sql stable security invoker set search_path = public as $$
  select concat_ws('|', (select max(enviado_em) from gel_cargas), (select max(id) from gel_trat)) $$;

-- tratativas registradas no período, com o texto completo (aba "Lista de tratativas")
create or replace function public.gel_tratativas(p_dias int) returns jsonb language sql stable security invoker set search_path = public as $$
  with ult as (select max(data) d from gel_cargas where tipo = 'VZ'), m as (select cod, max(id) id from gel_trat group by cod)
  select coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'c', t.cod, 'n', coalesce(nullif(t.nome, ''), v.nome, t.cod), 'g', t.gc, 's', t.sv, 'rt', t.rota, 'q', coalesce(t.q, v.q),
      'm', t.motivo, 'a', t.acao, 'r', t.responsavel, 'p', t.prazo, 'st', t.situacao, 'o', t.obs, 'por', t.criado_por_nome, 'em', t.criado_em, 'ul', m.id is not null, 'nl', v.cod is not null) order by t.id desc), '[]'::jsonb)
  from (select * from gel_trat where criado_em >= now() - make_interval(days => least(greatest(p_dias, 1), 730)) order by id desc limit 10000) t
  left join m on m.id = t.id left join gel_vz v on v.cod = t.cod and v.data = (select d from ult) $$;

create or replace function public.gel_dados() returns jsonb language sql stable security invoker set search_path = public as $$
  with ult as (select max(data) d from gel_cargas where tipo = 'VZ'),
       ant as (select max(data) d from gel_cargas, ult where tipo = 'VZ' and data < ult.d and date_trunc('month', data) = date_trunc('month', ult.d)),
       v as (select g.* from gel_vz g, ult where g.data = ult.d),
       t as (select distinct on (x.cod) x.* from gel_trat x join v on v.cod = x.cod where (x.criado_em at time zone 'America/Sao_Paulo')::date >= v.desde order by x.cod, x.id desc),
       dias as (select data from gel_cargas where tipo = 'VZ' order by data desc limit 31),
       cp as (select distinct data from gel_cpi order by data desc),
       cpd as (select data from (select data, row_number() over (order by data desc) n, row_number() over (partition by date_trunc('month', data) order by data desc) m from cp) z where n <= 31 or (m = 1 and data > current_date - 400))
  select jsonb_build_object(
    'data', (select d from ult), 'anterior', (select d from ant),
    'vz', coalesce((select jsonb_agg(jsonb_build_object('c', v.cod, 'n', v.nome, 'g', v.gc, 's', v.sv, 'r', v.rota, 'v', v.dia, 'l', v.lote, 'u', v.ult, 'q', v.q, 'e', v.desde,
        't', case when t.id is null then null else jsonb_build_object('m', t.motivo, 'a', t.acao, 'r', t.responsavel, 'p', t.prazo, 's', t.situacao, 'o', t.obs, 'por', t.criado_por_nome, 'em', t.criado_em) end))
      from v left join t on t.cod = v.cod), '[]'::jsonb),
    'saidas', coalesce((select jsonb_agg(jsonb_build_object('id', s.id, 'd', s.data, 'c', s.cod, 'n', s.nome, 'g', s.gc, 's', s.sv, 'q', s.q) order by s.data desc, s.q desc)
      from gel_saidas s, ult where date_trunc('month', s.data) = date_trunc('month', ult.d)), '[]'::jsonb),
    'hist', coalesce((select jsonb_agg(jsonb_build_array(h.data, h.gc, h.sv, h.clientes, h.q) order by h.data) from gel_vz_dia h where h.data in (select data from dias)), '[]'::jsonb),
    'cpi', coalesce((select jsonb_agg(jsonb_build_object('d', c.data, 'g', c.gc, 'b', c.base, 'vz', c.vz, 'pe', c.perdidas, 'm', c.meta, 'mv', c.meta_vz, 'il', c.inst_liq, 'mi', c.meta_inst) order by c.data)
      from gel_cpi c where c.data in (select data from cpd)), '[]'::jsonb),
    'base', coalesce((select jsonb_agg(jsonb_build_object('d', b.data, 's', b.sv, 'g', b.gc, 'b', b.base, 'vz', b.vz, 'il', b.inst_liq, 'pe', b.perdidas))
      from gel_base_sv b where b.data = (select max(data) from gel_cargas where tipo = 'SV')), '[]'::jsonb),
    'rota', coalesce((select jsonb_agg(jsonb_build_object('d', b.data, 'r', b.rota, 's', b.sv, 'g', b.gc, 'b', b.base, 'vz', b.vz, 'il', b.inst_liq))
      from gel_base_rota b where b.data = (select max(data) from gel_cargas where tipo = 'RT')), '[]'::jsonb),
    'metas', coalesce((select jsonb_object_agg(k.data, k.meta_total) from gel_cargas k where k.tipo = 'CPI' and k.meta_total is not null and k.data in (select data from cpd)), '{}'::jsonb),
    'cargas', case when public.eh_admin() then coalesce((select jsonb_agg(jsonb_build_object('d', k.data, 't', k.tipo, 'a', k.arquivo, 'l', k.linhas, 'em', k.enviado_em) order by k.enviado_em desc)
      from (select * from gel_cargas order by enviado_em desc limit 12) k), '[]'::jsonb) else '[]'::jsonb end) $$;

do $$ declare f text; begin
  foreach f in array array['gel_pode_carregar()','minhas_svs()','gel_ve_tudo()','gel_pode(text,text)','gel_carregar_vz(date,text,jsonb)','gel_carregar_cpi(date,text,jsonb,numeric)','gel_carregar_sv(date,text,jsonb)','gel_carregar_rota(date,text,jsonb)','gel_tratar(text,text,text,text,date,text,text)','gel_marca()','gel_dados()','gel_tratativas(int)'] loop
    execute format('revoke all on function public.%s from public, anon', f);
    execute format('grant execute on function public.%s to authenticated, service_role', f);
  end loop;
end $$;
notify pgrst, 'reload schema';
