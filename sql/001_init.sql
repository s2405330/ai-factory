create table if not exists tasks (
  id bigserial primary key,
  case_id text not null,
  title text not null,
  description text not null,
  status text not null default 'backlog',
  priority int not null default 0,
  owner_role text not null,
  repo_subdir text,
  acceptance_criteria jsonb not null default '{}'::jsonb,
  attempts int not null default 0,
  max_attempts int not null default 3,
  lease_owner text,
  lease_expires_at timestamptz,
  last_error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_tasks_ready
on tasks(status, priority, created_at);

create table if not exists task_deps (
  task_id bigint references tasks(id) on delete cascade,
  depends_on bigint references tasks(id) on delete cascade,
  primary key (task_id, depends_on)
);

create table if not exists task_events (
  id bigserial primary key,
  task_id bigint references tasks(id) on delete cascade,
  event_type text not null,
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create table if not exists experience (
  id bigserial primary key,
  scope text not null,
  tags text[] not null default '{}',
  symptom text not null,
  root_cause text,
  fix text,
  verification text,
  artifact_refs jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
