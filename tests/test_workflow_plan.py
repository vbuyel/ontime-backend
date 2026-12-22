import pytest
from app.domain._workflow import WorkflowPlan


def test_nested_conditions_jump_to_siblings_or_finish_the_run() -> None:
    plan = WorkflowPlan([{"then": [{"then": [{}, {}]}, {}]}, {}, {"then": []}])
    assert [path for path, _ in plan] == ["0", "0.then.0", "0.then.0.then.0", "0.then.0.then.1", "0.then.1", "1", "2"]
    assert [plan.following(i) for i in range(len(plan))] == [5, 4, 3, 7, 7, 6, 7]
    assert [plan.following(i, True) for i in range(len(plan))] == [1, 2, 7, 7, 7, 7, 7]


def test_empty_plan_and_past_the_end() -> None:
    plan = WorkflowPlan([])
    assert list(plan) == []
    with pytest.raises(IndexError):
        plan.following(0)


def test_shared_branch_is_compiled_at_each_path() -> None:
    branch = [{"key": "delay", "params": {"amount": 1}}]
    plan = WorkflowPlan([{"then": branch}, {"then": branch}])
    assert plan[1] == ("0.then.0", branch[0])
    assert plan[3] == ("1.then.0", branch[0])
    assert plan.following(1) == plan.following(3) == len(plan)


def test_invalid_or_recursive_branch_is_rejected() -> None:
    with pytest.raises(TypeError):
        WorkflowPlan([{"then": "invalid"}])
    with pytest.raises(TypeError):
        WorkflowPlan([{"then": [42]}])
    steps = []
    steps.append({"then": steps})
    with pytest.raises(ValueError, match="Cyclic"):
        WorkflowPlan(steps)
