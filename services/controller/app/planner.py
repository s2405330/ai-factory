import uuid

from app.repositories.tasks import create_task


def create_case(goal: str, repo_subdir: str | None = None) -> dict:
    case_id = str(uuid.uuid4())
    task_id = create_task(
        case_id=case_id,
        title=goal[:120],
        description=goal,
        owner_role="coder",
        repo_subdir=repo_subdir,
        acceptance_criteria={"must_pass_tests": True},
        priority=10,
    )
    return {"case_id": case_id, "task_id": task_id}
