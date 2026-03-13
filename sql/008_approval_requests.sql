create table if not exists approval_requests (
  id bigserial primary key,
  project_id bigint not null references projects(id) on delete cascade,
  task_id bigint references tasks(id) on delete set null,
  milestone_id bigint references milestones(id) on delete set null,
  kind text not null,
  title text not null,
  detail text,
  status text not null default 'pending',
  requested_by text,
  decided_by text,
  decision_note text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  decided_at timestamptz
);

create index if not exists idx_approval_requests_project_status
on approval_requests(project_id, status, created_at desc);
