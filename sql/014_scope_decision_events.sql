create table if not exists scope_decision_events (
  id bigserial primary key,
  scope_decision_id bigint not null references scope_decisions(id) on delete cascade,
  project_id bigint not null references projects(id) on delete cascade,
  event_type text not null,
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_scope_decision_events_decision_created
on scope_decision_events(scope_decision_id, created_at desc, id desc);

create index if not exists idx_scope_decision_events_project_decision
on scope_decision_events(project_id, scope_decision_id, id desc);
