create or replace view task_observability_overview as
select
  t.id as task_id,
  t.case_id,
  t.status,
  t.attempts,
  t.max_attempts,
  t.next_retry_at,
  t.lease_owner,
  t.lease_expires_at,
  left(coalesce(t.last_error, ''), 200) as last_error,
  t.created_at,
  t.updated_at,
  (
    select count(*)
    from task_events e
    where e.task_id = t.id
  ) as event_count,
  (
    select count(*)
    from task_artifacts a
    where a.task_id = t.id
  ) as artifact_count,
  (
    select e.event_type
    from task_events e
    where e.task_id = t.id
    order by e.id desc
    limit 1
  ) as latest_event_type,
  (
    select e.created_at
    from task_events e
    where e.task_id = t.id
    order by e.id desc
    limit 1
  ) as latest_event_at
from tasks t;

create or replace view task_recent_failures as
select
  t.id as task_id,
  t.case_id,
  t.status,
  t.attempts,
  t.max_attempts,
  t.next_retry_at,
  left(coalesce(t.last_error, ''), 200) as last_error,
  t.updated_at
from tasks t
where t.status in ('failed', 'failed_retryable', 'failed_permanent')
order by t.updated_at desc;

create or replace view task_recent_repairs as
select
  e.task_id,
  e.created_at as repaired_at,
  e.payload
from task_events e
where e.event_type = 'task_repaired_from_result_file'
order by e.created_at desc;
