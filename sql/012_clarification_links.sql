create table if not exists clarification_links (
  id bigserial primary key,
  clarification_item_id bigint not null references clarification_questions(id) on delete cascade,
  project_id bigint not null references projects(id) on delete cascade,
  target_type text not null,
  target_id text not null,
  link_type text not null,
  metadata_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

alter table clarification_links add column if not exists clarification_item_id bigint references clarification_questions(id) on delete cascade;
alter table clarification_links add column if not exists project_id bigint references projects(id) on delete cascade;
alter table clarification_links add column if not exists target_type text;
alter table clarification_links add column if not exists target_id text;
alter table clarification_links add column if not exists link_type text;
alter table clarification_links add column if not exists metadata_json jsonb default '{}'::jsonb;
alter table clarification_links add column if not exists created_at timestamptz default now();

update clarification_links
set metadata_json = '{}'::jsonb
where metadata_json is null;

update clarification_links
set created_at = now()
where created_at is null;

alter table clarification_links alter column metadata_json set default '{}'::jsonb;
alter table clarification_links alter column created_at set default now();

alter table clarification_links alter column clarification_item_id set not null;
alter table clarification_links alter column project_id set not null;
alter table clarification_links alter column target_type set not null;
alter table clarification_links alter column target_id set not null;
alter table clarification_links alter column link_type set not null;
alter table clarification_links alter column metadata_json set not null;
alter table clarification_links alter column created_at set not null;

create unique index if not exists idx_clarification_links_unique
on clarification_links(project_id, clarification_item_id, target_type, target_id, link_type);

create index if not exists idx_clarification_links_item_created
on clarification_links(project_id, clarification_item_id, created_at desc, id desc);
