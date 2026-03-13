create table if not exists scope_decisions (
  id bigserial primary key,
  project_id bigint not null references projects(id) on delete cascade,
  decision_key text not null,
  source_clarification_item_id bigint references clarification_questions(id) on delete set null,
  title text not null,
  summary text,
  decision_type text not null,
  status text not null,
  applies_to_phase text,
  payload_json jsonb not null default '{}'::jsonb,
  created_by text not null,
  created_at timestamptz not null default now(),
  applied_at timestamptz
);

alter table scope_decisions add column if not exists project_id bigint references projects(id) on delete cascade;
alter table scope_decisions add column if not exists decision_key text;
alter table scope_decisions add column if not exists source_clarification_item_id bigint references clarification_questions(id) on delete set null;
alter table scope_decisions add column if not exists title text;
alter table scope_decisions add column if not exists summary text;
alter table scope_decisions add column if not exists decision_type text;
alter table scope_decisions add column if not exists status text;
alter table scope_decisions add column if not exists applies_to_phase text;
alter table scope_decisions add column if not exists payload_json jsonb default '{}'::jsonb;
alter table scope_decisions add column if not exists created_by text;
alter table scope_decisions add column if not exists created_at timestamptz default now();
alter table scope_decisions add column if not exists applied_at timestamptz;

update scope_decisions
set decision_key = 'sd-' || coalesce(project_id::text, '0') || '-' || id::text
where decision_key is null;

update scope_decisions
set title = 'Scope decision ' || id::text
where title is null;

update scope_decisions
set decision_type = 'assumption'
where decision_type is null;

update scope_decisions
set status = 'proposed'
where status is null;

update scope_decisions
set payload_json = '{}'::jsonb
where payload_json is null;

update scope_decisions
set created_by = 'system'
where created_by is null;

update scope_decisions
set created_at = now()
where created_at is null;

update scope_decisions
set applied_at = created_at
where status = 'applied'
  and applied_at is null;

alter table scope_decisions alter column status set default 'proposed';
alter table scope_decisions alter column payload_json set default '{}'::jsonb;
alter table scope_decisions alter column created_at set default now();

alter table scope_decisions alter column project_id set not null;
alter table scope_decisions alter column decision_key set not null;
alter table scope_decisions alter column title set not null;
alter table scope_decisions alter column decision_type set not null;
alter table scope_decisions alter column status set not null;
alter table scope_decisions alter column payload_json set not null;
alter table scope_decisions alter column created_by set not null;
alter table scope_decisions alter column created_at set not null;

create unique index if not exists idx_scope_decisions_project_decision_key
on scope_decisions(project_id, decision_key);

create index if not exists idx_scope_decisions_project_created
on scope_decisions(project_id, created_at desc, id desc);

create index if not exists idx_scope_decisions_project_source_item
on scope_decisions(project_id, source_clarification_item_id, id desc);
