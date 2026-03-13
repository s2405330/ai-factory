create table if not exists clarification_item_events (
  id bigserial primary key,
  clarification_item_id bigint not null references clarification_questions(id) on delete cascade,
  project_id bigint not null references projects(id) on delete cascade,
  event_type text not null,
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_clarification_item_events_item_created
on clarification_item_events(clarification_item_id, created_at desc, id desc);

create index if not exists idx_clarification_item_events_project_item
on clarification_item_events(project_id, clarification_item_id, id desc);
