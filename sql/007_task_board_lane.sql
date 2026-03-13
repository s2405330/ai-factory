alter table tasks add column if not exists board_lane text;

create index if not exists idx_tasks_project_board_lane
on tasks(project_id, board_lane, status, priority, created_at);
