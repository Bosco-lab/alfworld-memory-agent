"""C: behavioral tests, including observation-only transitions and bad model edits."""
from copy import deepcopy
import json
from types import SimpleNamespace
import pytest

from agent.context import get_counter
from agent.llm_client import AccountError, InfraFailure
from agent.memory import ModelMemory, RuleMemory
from agent.memory_contract import empty_memory
from agent.memory_patch import apply_operations
from agent.memory_render import render_memory
from agent.plan import build_plan


def update(backend, memory, plan, command, feedback, step=1):
    return backend.update(memory, task="visible task", plan=plan, command=command, feedback=feedback,
                          step=step, task_id="seed-only", repeat_id=0)


@pytest.mark.parametrize("task,kind", [
    ("put some apple on countertop.", "pick_and_place_simple"),
    ("examine the vase with the desklamp.", "look_at_obj_in_light"),
    ("put a clean spoon in countertop.", "pick_clean_then_place_in_recep"),
    ("heat some apple and put it in fridge.", "pick_heat_then_place_in_recep"),
    ("put a cool plate in cabinet.", "pick_cool_then_place_in_recep"),
    ("find two toiletpaper and put them in cabinet.", "pick_two_obj_and_place")])
def test_plan_from_instruction(task, kind):
    plan = build_plan(task)
    assert plan.task_spec.task_type == kind
    assert all(g["status"] == "todo" and g["object"] is None for g in plan.subgoals)


def test_failure_does_not_move_or_complete_goal():
    plan = build_plan("put a clean spoon in countertop.")
    m = empty_memory(plan.subgoals)
    before = deepcopy(m)
    r = update(RuleMemory(), m, plan, "clean spoon 1 with sinkbasin 1", "Nothing happens.")
    assert m == before and r.memory["objects"] == {} and r.memory["subgoals"] == m["subgoals"]
    assert len(r.memory["failures"]) == 1 and not r.calls


def test_closed_and_colocated_drawers_do_not_reveal_contents():
    p = build_plan("put some apple on countertop.")
    m = empty_memory(p.subgoals)
    m = update(RuleMemory(), m, p, "go to drawer 2", "You arrive at drawer 2. The drawer 2 is closed.").memory
    m = update(RuleMemory(), m, p, "look", "You are facing the drawer 3, and drawer 2. Next to it, you see nothing.", 2).memory
    assert m["at"] == "drawer 2" and not m["searched"][0]["observed_inside"]
    assert not m["objects"]


def test_success_take_move_and_search_timestamps():
    p = build_plan("put some apple on countertop.")
    m = empty_memory(p.subgoals)
    sequence = [
        ("open cabinet 1", "You open the cabinet 1. The cabinet 1 is open. In it, you see a apple 1, and a mug 2."),
        ("take apple 1 from cabinet 1", "You pick up the apple 1 from the cabinet 1."),
        ("move apple 1 to cabinet 1", "You move the apple 1 to the cabinet 1."),
        ("go to cabinet 1", "You arrive at cabinet 1. The cabinet 1 is closed.")]
    for step, (command, feedback) in enumerate(sequence, 1):
        m = update(RuleMemory(), m, p, command, feedback, step).memory
        if step == 2:
            assert m["holding"] == "apple 1" and m["objects"]["apple 1"]["location"] == "hand"
            assert "apple 1" not in m["searched"][0]["found"]
    assert m["holding"] is None and m["searched"][0]["last_placed_step"] == 3
    assert m["searched"][0]["step"] == 1 and m["searched"][0]["observed_inside"]


def test_two_objects_use_distinct_instances_and_same_receptacle():
    p = build_plan("put two toiletpaper in cabinet.")
    m = empty_memory(p.subgoals)
    for step,(obj,dest) in enumerate([("toiletpaper 1","cabinet 1"), ("toiletpaper 1","cabinet 1"),
                                    ("toiletpaper 2","cabinet 2"), ("toiletpaper 2","cabinet 1")], 1):
        m = update(RuleMemory(),m,p,f"move {obj} to {dest}",f"You move the {obj} to the {dest}.",step).memory
        goal = next(g for g in m["subgoals"] if g["id"] == "place2")
        assert goal["instance"] == "cabinet 1"
        assert goal["status"] == ("done" if step == 4 else "todo")


def test_opposite_temperature_invalidates_processing_subgoal():
    p = build_plan("put a hot apple in countertop.")
    m = empty_memory(p.subgoals)
    m = update(RuleMemory(),m,p,"heat apple 1 with microwave 1","You heat the apple 1 using the microwave 1.").memory
    m = update(RuleMemory(),m,p,"cool apple 1 with fridge 1","You cool the apple 1 using the fridge 1.",2).memory
    assert m["objects"]["apple 1"]["states"] == ["cool"]
    assert next(g for g in m["subgoals"] if g["kind"] == "heat")["status"] == "todo"


def test_unknown_feedback_is_visible_in_diagnostics():
    p = build_plan("put a apple in countertop.")
    m = empty_memory(p.subgoals)
    r = update(RuleMemory(),m,p,"look","Unknown future grammar response")
    assert r.memory == m and not r.diagnostics["recognized"]


def test_expert_help_feedback_is_recognized_without_world_change():
    p=build_plan("put some apple on countertop.")
    m=empty_memory(p.subgoals)
    r=update(RuleMemory(),m,p,"help","Available commands:\n look: look around")
    assert r.memory==m and r.diagnostics['events']==['help_no_effect']


def test_normal_receptacle_object_does_not_erase_known_processing_state():
    p=build_plan("put a clean bowl in countertop.")
    m=empty_memory(p.subgoals)
    m=update(RuleMemory(),m,p,"clean bowl 1 with sinkbasin 1","You clean the bowl 1 using the sinkbasin 1.").memory
    r=update(RuleMemory(),m,p,"examine bowl 1","This is a normal bowl 1. In it, you see nothing.",2)
    assert r.memory['objects']['bowl 1']['states']==['clean']


def test_slice_feedback_is_recognized_without_inventing_untracked_state():
    p=build_plan("put some apple on countertop.")
    r=update(RuleMemory(),empty_memory(p.subgoals),p,"slice apple 1 with knife 1","You sliced the apple 1 with the knife 1.")
    assert r.diagnostics['recognized'] and r.memory['objects']['apple 1']['states']==[]


def test_patch_rejects_bad_operation_only_and_preserves_false_beliefs():
    m = empty_memory(build_plan("put some apple on countertop.").subgoals)
    ops = [{"op":"set","path":"/holding","value":"apple 9"},
           {"op":"set","path":"/objects/apple 9","value":{"location":"hand","states":["hot","cool"],"last_seen":1,"source":"feedback"}},
           {"op":"set","path":"/subgoals/0/id","value":"hacked"},
           {"op":"append","path":"/failures","value":{"command":"look","step":1,"condition":"fixture"}}]
    result,bad = apply_operations(m,ops,step=1)
    assert result["holding"] == "apple 9"  # plausible but wrong is not repaired
    assert len(bad) == 2 and len(result["failures"]) == 1 and m["holding"] is None


@pytest.mark.parametrize("path", ["", "/", "/schema_version", "/objects/x~2", "/searched/01", "/subgoals/0"])
def test_bad_patch_paths_cannot_destroy_memory(path):
    m = empty_memory()
    after,bad=apply_operations(m,[{"op":"set","path":path,"value":None}],step=1)
    assert after == m and len(bad)==1


class PatchLLM:
    def __init__(self, parsed=None, error=None):
        self.parsed, self.error, self.requests = parsed, error, []
    def chat(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        if self.error: raise self.error
        return SimpleNamespace(parsed=self.parsed, parse_error=None, truncated=False,
                               log={"purpose":"memory_update","input_tokens":20,"output_tokens":10,
                                    "cost_yuan":0.,"cost_yuan_nominal":0.,"cached":False})


def test_m4_sees_full_memory_and_uses_one_call():
    p=build_plan("put some apple on countertop.")
    m=empty_memory(p.subgoals)
    m["failures"]=[{"command":"look","step":0,"condition":"UNIQUE_OLD_RECORD"}]
    llm=PatchLLM({"operations":[{"op":"set","path":"/at","value":"cabinet 1"}]})
    r=update(ModelMemory(llm),m,p,"go to cabinet 1","You arrive at cabinet 1.")
    assert r.memory["at"]=="cabinet 1" and len(llm.requests)==1
    prompt=llm.requests[0][0][1]["content"]
    assert "UNIQUE_OLD_RECORD" in prompt and p.plan_line in prompt and "seed-only" not in prompt


def test_m4_malformed_or_infra_keeps_previous_memory():
    p=build_plan("put some apple on countertop.")
    m=empty_memory(p.subgoals)
    for llm in [PatchLLM({"bad":[]}),PatchLLM(error=InfraFailure("fixture",{"purpose":"memory_update"}))]:
        r=update(ModelMemory(llm),m,p,"look","text")
        assert r.failed and r.memory==m and len(llm.requests)==1
    with pytest.raises(AccountError):
        update(ModelMemory(PatchLLM(error=AccountError("fixture"))),m,p,"look","text")


def test_json_and_nl_render_budgets_and_original_index_visibility():
    p=build_plan("put two toiletpaper in cabinet.")
    m=empty_memory(p.subgoals)
    m["failures"]=[{"command":"look","step":i,"condition":"long condition "*10} for i in range(8)]
    before=deepcopy(m)
    count=get_counter()
    for fmt in ["json","nl"]:
        for budget in [40,100,300]:
            r=render_memory(m,budget,fmt,count)
            assert count(r.text)<=budget and m==before
            assert "/memory" not in r.info["visible_paths"]
    full=render_memory(m,None,"nl",count)
    assert .8<=full.info["nl_json_token_ratio"]<=1.25


def test_ablation_omits_view_only():
    m=empty_memory()
    r=render_memory(m,None,"json",get_counter(),omit=("failures",))
    assert "failures" not in json.loads(r.text) and "failures" in m
    assert "/memory" not in r.info["visible_paths"]
