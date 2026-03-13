alter table tasks add column if not exists next_retry_at timestamptz;

create index if not exists idx_tasks_retry
on tasks(status, next_retry_at, priority, created_at);
