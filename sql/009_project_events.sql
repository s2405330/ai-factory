create table if not exists project_events (
  id bigserial primary key,
  project_id bigint not null references projects(id) on delete cascade,
  event_type text not null,
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_project_events_project_created
on project_events(project_id, created_at desc, id desc);
