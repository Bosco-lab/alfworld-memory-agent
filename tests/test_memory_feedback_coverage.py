"""M5 反馈覆盖诊断：残文仅用于诊断，不能推导世界事实。"""
from copy import deepcopy

import pytest

from agent.memory_contract import empty_memory
from agent.memory_rules import apply_feedback
from agent.plan import build_plan


def _apply(feedback, *, command="look", initial=False):
    plan = build_plan("put a hot cup in countertop.")
    before = empty_memory(plan.subgoals)
    snapshot = deepcopy(before)
    after, diagnostics = apply_feedback(
        before, plan=plan, command=command, feedback=feedback,
        step=1, initial=initial,
    )
    assert before == snapshot
    return after, diagnostics


def test_arrival_does_not_hide_unrecognized_following_sentence():
    # 若仅凭 arrive 事件把整段标为已识别，此测试必须失败。
    memory, diagnostics = _apply(
        "You arrive at cabinet 1. Inside, a strange glow surrounds cup 9."
    )
    assert diagnostics.get("coverage", {}).get("status") == "partial"
    assert diagnostics["coverage"]["unrecognized_fragments"] == [
        "inside, a strange glow surrounds cup 9."
    ]
    assert diagnostics["recognized"] is True
    assert diagnostics["events"] == ["arrive"]
    assert diagnostics["unrecognized_feedback"] is None
    assert memory["at"] == "cabinet 1"
    assert memory["objects"] == {}
    assert memory["searched"][0]["observed_inside"] is False

@pytest.mark.parametrize("feedback, events", [
    ("You arrive at cabinet 1. The cabinet 1 is closed.",
     ["arrive", "closed_receptacle"]),
    ("You close the cabinet 1.", ["close"]),
    ("On the countertop 1, you see nothing.", ["contents"]),
    ("The cabinet 1 is open. In it, you see [].", ["contents"]),
    ("You open the cabinet 1. The cabinet 1 is open. "
     "In it, you see a cup 1, an apple 2, and a mug 3.", ["open", "contents"]),
    ("You pick up the cup 1 from the countertop 1. "
     "You are facing the countertop 1. Next to it, you see nothing.",
     ["look", "take"]),
    ("This is a normal bowl 1. In it, you see a cup 1.", ["contents", "examine"]),
    ("You move the cup 1 to the countertop 1. *** You won! ***",
     ["move", "terminal"]),
    ("You are carrying: a cup 1.", ["inventory"]),
    ("You are not carrying anything.", ["inventory"]),
    ("You heat the cup 1 using the microwave 1.", ["heat"]),
    ("You sliced the cup 1 with the knife 1.", ["slice"]),
    ("You turn on the desklamp 1.", ["toggle"]),
    ("This desklamp 1 is off.", ["toggle"]),
    ("This is a hot and clean sliced cup 1.", ["examine"]),
    ("There's nothing special about cup 1.", ["examine"]),
])
def test_known_feedback_has_no_residual_and_keeps_existing_events(feedback, events):
    # 重叠的已知模板不能产生伪残文，也不能增加重复事件。
    _, diagnostics = _apply(feedback)
    assert diagnostics.get("coverage") == {
        "version": "feedback-coverage-v1",
        "status": "full",
        "unrecognized_fragments": [],
    }
    assert diagnostics["events"] == events
    assert diagnostics["recognized"] is True


def test_closed_receptacle_and_empty_contents_keep_distinct_observations():
    closed, closed_diagnostics = _apply("The cabinet 1 is closed.")
    empty, empty_diagnostics = _apply(
        "The cabinet 1 is open. In it, you see nothing."
    )
    assert closed_diagnostics.get("coverage", {}).get("status") == "full"
    assert empty_diagnostics.get("coverage", {}).get("status") == "full"
    assert closed["searched"][0]["observed_inside"] is False
    assert empty["searched"][0]["observed_inside"] is True
    assert empty["searched"][0]["found"] == []


def test_initial_room_task_and_banner_are_known_without_inventing_contents():
    memory, diagnostics = _apply(
        "-= Welcome to TextWorld, ALFRED! =-\n\n"
        "You are in the middle of a room. Looking quickly around you, "
        "you see a cabinet 1, a countertop 1, and a fridge 1.\n\n"
        "Your task is to: put a hot cup in countertop.",
        initial=True,
    )
    assert diagnostics.get("coverage", {}).get("status") == "full"
    assert diagnostics["events"] == ["initial_room"]
    assert memory["at"] == "middle of room"
    assert memory["objects"] == {} and memory["searched"] == []


@pytest.mark.parametrize("prefix", [
    "PickupObjectFromReceptacleObject:",
    "PickupEmptyReceptacleObject:",
    "PickupFullReceptacleObject:",
])
def test_known_action_label_is_decoration(prefix):
    memory, diagnostics = _apply(prefix + " You pick up the cup 1.")
    assert diagnostics.get("coverage", {}).get("status") == "full"
    assert diagnostics["events"] == ["take"]
    assert memory["holding"] == "cup 1"


def test_unknown_after_terminal_marker_remains_visible():
    _, diagnostics = _apply(
        "You arrive at cabinet 1. *** The End *** Unknown final detail."
    )
    assert diagnostics.get("coverage", {}).get("unrecognized_fragments") == [
        "unknown final detail."
    ]
    assert diagnostics["events"] == ["arrive"]


@pytest.mark.parametrize("feedback", [
    "Nothing happens.",
    "You cannot open the cabinet 1.",
    "You can't go that way.",
    "You don't see any switch on the cup 1.",
])
def test_failure_shortcut_reports_full_coverage_without_success(feedback):
    memory, diagnostics = _apply(feedback, command="open cabinet 1")
    assert diagnostics.get("coverage", {}).get("status") == "full"
    assert diagnostics["events"] == ["failure"]
    assert memory["at"] == "middle of room" and memory["objects"] == {}
    assert len(memory["failures"]) == 1


@pytest.mark.parametrize("suffix", [
    "The cabinet shimmers mysteriously.",
    "You arrive at cabinet 1.",
])
def test_failure_shortcut_does_not_hide_unprocessed_followup(suffix):
    memory, diagnostics = _apply("Nothing happens. " + suffix)
    assert diagnostics.get("coverage", {}).get("unrecognized_fragments") == [
        suffix.lower()
    ]
    assert diagnostics["coverage"]["status"] == "partial"
    assert diagnostics["events"] == ["failure"]
    assert memory["at"] == "middle of room" and memory["objects"] == {}


def test_help_shortcut_covers_known_command_documentation_only():
    memory, diagnostics = _apply(
        "Available commands:\n look: look around your current location\n"
        " go to (receptacle): move to a receptacle\n"
        " Strange new world detail.", command="help",
    )
    assert diagnostics.get("coverage", {}).get("unrecognized_fragments") == [
        "strange new world detail."
    ]
    assert diagnostics["events"] == ["help_no_effect"]
    assert memory["objects"] == {} and memory["failures"] == []


def test_help_documentation_with_terminal_marker_has_full_coverage():
    _, diagnostics = _apply(
        "Available commands:\n look: look around\n"
        " inventory: check your current inventory\n*** The End ***",
        command="help",
    )
    assert diagnostics.get("coverage", {}).get("status") == "full"


@pytest.mark.parametrize("feedback, residual", [
    ("On the countertop 1, you see a strange glow.", "a strange glow"),
    ("This is a glowing cup 1.", "glowing"),
])
def test_broad_template_does_not_claim_unknown_payload_was_understood(feedback, residual):
    _, diagnostics = _apply(feedback)
    assert diagnostics.get("coverage", {}).get("status") == "partial"
    assert diagnostics["coverage"]["unrecognized_fragments"] == [residual]


def test_unrecognized_feedback_keeps_legacy_payload():
    feedback = "An unseen event changed something."
    memory, diagnostics = _apply(feedback)
    assert diagnostics.get("coverage", {}).get("status") == "unrecognized"
    assert diagnostics["coverage"]["unrecognized_fragments"] == [feedback.lower()]
    assert diagnostics["recognized"] is False
    assert diagnostics["events"] == []
    assert diagnostics["unrecognized_feedback"] == feedback
    assert memory["objects"] == {} and memory["at"] == "middle of room"


def test_initial_task_instruction_does_not_hide_following_unprocessed_text():
    memory, diagnostics = _apply(
        "You are in the middle of a room. Looking quickly around you, "
        "you see a cabinet 1.\nYour task is to: put a hot cup in countertop.\n"
        "A future observation mentions cup 9.", initial=True,
    )
    assert diagnostics["coverage"]["status"] == "partial"
    assert diagnostics["coverage"]["unrecognized_fragments"] == [
        "a future observation mentions cup 9."
    ]
    assert diagnostics["events"] == ["initial_room"]
    assert memory["objects"] == {}


def test_two_success_sentences_do_not_hide_second_unprocessed_same_kind():
    memory, diagnostics = _apply(
        "You arrive at cabinet 1. You arrive at cabinet 2."
    )
    assert memory["at"] == "cabinet 1"
    assert diagnostics["events"] == ["arrive"]
    assert diagnostics["coverage"]["status"] == "partial"
    assert diagnostics["coverage"]["unrecognized_fragments"] == [
        "you arrive at cabinet 2."
    ]
