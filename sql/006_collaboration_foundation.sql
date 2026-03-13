create table if not exists project_role_profiles (
  id bigserial primary key,
  project_id bigint not null references projects(id) on delete cascade,
  role_key text not null,
  display_name text not null,
  default_agent text,
  responsibility text,
  config jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(project_id, role_key)
);

create table if not exists task_role_assignments (
  id bigserial primary key,
  task_id bigint not null references tasks(id) on delete cascade,
  role_key text not null,
  agent_name text,
  assignment_source text not null default 'planner',
  status text not null default 'planned',
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_task_role_assignments_task
on task_role_assignments(task_id, role_key, status);

alter table tasks add column if not exists orchestrator_agent text default 'openclaw';
alter table tasks add column if not exists executor_agent text;
alter table tasks add column if not exists reviewer_agent text;
alter table tasks add column if not exists tester_agent text;
alter table tasks add column if not exists collaboration_plan jsonb not null default '{}'::jsonb;
