create table if not exists clarification_questions (
  id bigserial primary key,
  project_id bigint not null references projects(id) on delete cascade,
  item_key text not null,
  kind text not null default 'question',
  prompt text not null,
  rationale text,
  required boolean not null default true,
  status text not null default 'open',
  priority int not null default 10,
  owner_type text,
  owner_id text,
  source_type text,
  source_id text,
  required_by_phase text default 'plan',
  resolution_type text,
  resolution_summary text,
  answer_text text,
  answered_by text,
  answered_at timestamptz,
  metadata_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table clarification_questions add column if not exists project_id bigint references projects(id) on delete cascade;
alter table clarification_questions add column if not exists item_key text;
alter table clarification_questions add column if not exists kind text default 'question';
alter table clarification_questions add column if not exists prompt text;
alter table clarification_questions add column if not exists rationale text;
alter table clarification_questions add column if not exists required boolean default true;
alter table clarification_questions add column if not exists status text default 'open';
alter table clarification_questions add column if not exists priority int default 10;
alter table clarification_questions add column if not exists owner_type text;
alter table clarification_questions add column if not exists owner_id text;
alter table clarification_questions add column if not exists source_type text;
alter table clarification_questions add column if not exists source_id text;
alter table clarification_questions add column if not exists required_by_phase text default 'plan';
alter table clarification_questions add column if not exists resolution_type text;
alter table clarification_questions add column if not exists resolution_summary text;
alter table clarification_questions add column if not exists answer_text text;
alter table clarification_questions add column if not exists answered_by text;
alter table clarification_questions add column if not exists answered_at timestamptz;
alter table clarification_questions add column if not exists metadata_json jsonb default '{}'::jsonb;
alter table clarification_questions add column if not exists created_at timestamptz default now();
alter table clarification_questions add column if not exists updated_at timestamptz default now();

update clarification_questions
set item_key = coalesce(nullif(trim(item_key), ''), concat('cq-', project_id, '-', id))
where item_key is null or trim(item_key) = '';

update clarification_questions
set kind = 'question'
where kind is null or trim(kind) = '';

update clarification_questions
set prompt = coalesce(nullif(trim(prompt), ''), item_key, concat('clarification-', id))
where prompt is null or trim(prompt) = '';

update clarification_questions
set required = true
where required is null;

update clarification_questions
set status = 'open'
where status is null or trim(status) = '';

update clarification_questions
set priority = 10
where priority is null;

update clarification_questions
set required_by_phase = 'plan'
where required_by_phase is null or trim(required_by_phase) = '';

update clarification_questions
set metadata_json = '{}'::jsonb
where metadata_json is null;

update clarification_questions
set created_at = now()
where created_at is null;

update clarification_questions
set updated_at = now()
where updated_at is null;

alter table clarification_questions alter column kind set default 'question';
alter table clarification_questions alter column required set default true;
alter table clarification_questions alter column status set default 'open';
alter table clarification_questions alter column priority set default 10;
alter table clarification_questions alter column required_by_phase set default 'plan';
alter table clarification_questions alter column metadata_json set default '{}'::jsonb;
alter table clarification_questions alter column created_at set default now();
alter table clarification_questions alter column updated_at set default now();

alter table clarification_questions alter column item_key set not null;
alter table clarification_questions alter column kind set not null;
alter table clarification_questions alter column prompt set not null;
alter table clarification_questions alter column required set not null;
alter table clarification_questions alter column status set not null;
alter table clarification_questions alter column priority set not null;
alter table clarification_questions alter column metadata_json set not null;
alter table clarification_questions alter column created_at set not null;
alter table clarification_questions alter column updated_at set not null;

create unique index if not exists idx_clarification_questions_project_item_key
on clarification_questions(project_id, item_key);

create index if not exists idx_clarification_questions_project_status
on clarification_questions(project_id, status, priority desc, id desc);

create index if not exists idx_clarification_questions_project_phase
on clarification_questions(project_id, required_by_phase, status, id desc);
