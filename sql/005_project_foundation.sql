create table if not exists projects (
  id bigserial primary key,
  project_key text not null unique,
  title text not null,
  raw_goal text not null,
  status text not null default 'intake',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_projects_status_created
on projects(status, created_at desc);

create table if not exists project_specs (
  id bigserial primary key,
  project_id bigint not null references projects(id) on delete cascade,
  version int not null,
  status text not null default 'draft',
  summary text,
  spec_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(project_id, version)
);

create table if not exists project_plan_versions (
  id bigserial primary key,
  project_id bigint not null references projects(id) on delete cascade,
  spec_id bigint references project_specs(id) on delete set null,
  version int not null,
  status text not null default 'draft',
  summary text,
  plan_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(project_id, version)
);

create table if not exists milestones (
  id bigserial primary key,
  project_id bigint not null references projects(id) on delete cascade,
  plan_version_id bigint references project_plan_versions(id) on delete set null,
  title text not null,
  description text,
  status text not null default 'planned',
  sort_order int not null default 0,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_milestones_project_status
on milestones(project_id, status, sort_order, created_at);

alter table tasks add column if not exists project_id bigint references projects(id) on delete set null;
alter table tasks add column if not exists milestone_id bigint references milestones(id) on delete set null;
alter table tasks add column if not exists plan_version_id bigint references project_plan_versions(id) on delete set null;

create index if not exists idx_tasks_project
on tasks(project_id, status, priority, created_at);
