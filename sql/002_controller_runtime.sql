create table if not exists worker_sessions (
  id bigserial primary key,
  project_id text not null,
  env text not null,
  agent_type text not null,
  openclaw_session_key text not null unique,
  discord_thread_id text not null unique,
  discord_channel_id text not null,
  discord_guild_id text not null,
  status text not null default 'active',
  last_activity_at timestamptz,
  last_seen_message_id text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_worker_sessions_lookup
on worker_sessions(project_id, env, agent_type, status);

create table if not exists task_deliveries (
  id bigserial primary key,
  task_id bigint not null references tasks(id) on delete cascade,
  worker_session_id bigint not null references worker_sessions(id) on delete cascade,
  delivery_seq int not null,
  prompt_text text not null,
  prompt_hash text not null,
  openclaw_run_id text,
  delivery_status text not null default 'pending',
  sent_at timestamptz,
  acked_at timestamptz,
  created_at timestamptz not null default now()
);

create unique index if not exists idx_task_deliveries_seq
on task_deliveries(task_id, delivery_seq);

create table if not exists thread_events (
  id bigserial primary key,
  worker_session_id bigint not null references worker_sessions(id) on delete cascade,
  discord_message_id text not null unique,
  author_id text not null,
  role text not null,
  content text not null,
  raw_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_thread_events_worker_created
on thread_events(worker_session_id, created_at desc);

create table if not exists task_artifacts (
  id bigserial primary key,
  task_id bigint not null references tasks(id) on delete cascade,
  kind text not null,
  path text,
  content text,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create table if not exists session_health_events (
  id bigserial primary key,
  worker_session_id bigint not null references worker_sessions(id) on delete cascade,
  old_status text,
  new_status text not null,
  reason text,
  created_at timestamptz not null default now()
);
