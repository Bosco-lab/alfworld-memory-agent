"""Observation-annotated regressions adapted from ReAct public demonstrations.

Source: https://github.com/ysymyth/ReAct/blob/master/prompts/alfworld_3prompts.json
Keys react_clean_0 and react_cool_0. Only action sequences and relevant observed
facts are represented; thoughts are not copied. Old put syntax becomes A's
move syntax. Memory snapshots below are test annotations, NOT C's updater,
and this test does not claim to replay the original games in TextWorld.
"""
from copy import deepcopy
import unittest

from agent.memory_contract import TaskSpec, empty_memory
from agent.verifier import record_transition, score_action
from test_memory_rules import goal, object_entry, search_entry


class TestPublicRuleRegressions(unittest.TestCase):
    def check_trace(self, task, trace):
        operation = "clean" if task.object_type == "lettuce" else "cool"
        memory = empty_memory([goal(operation), goal("place", identifier="place")])
        history = []
        for step, (command, update) in enumerate(trace, 1):
            with self.subTest(step=step, command=command):
                score = score_action(command, task, memory, history=history)
                self.assertEqual(score["rules"], [])
                before = deepcopy(memory)
                update(memory, step)
                history.append(record_transition(command, before, memory, step))
                history = history[-5:]

    @staticmethod
    def visit(location, *, found=(), closed=False):
        def update(memory, step):
            memory["at"] = location
            memory["searched"] = [s for s in memory["searched"] if s["location"] != location]
            memory["searched"].append(search_entry(location, found=found, observed=not closed,
                                                   opened=False if closed else None, step=step))
            for name in found:
                memory["objects"][name] = object_entry(location)
        return update

    @staticmethod
    def take(name):
        def update(memory, step):
            memory["holding"] = name
            memory["objects"][name] = object_entry()
            for entry in memory["searched"]:
                entry["found"] = [n for n in entry["found"] if n != name]
        return update

    @staticmethod
    def process(name, state):
        def update(memory, step):
            memory["objects"][name]["states"] = [state]
            memory["subgoals"][0].update(status="done", object=name)
        return update

    def test_clean_lettuce_found_on_final_destination(self):
        task = TaskSpec("pick_clean_then_place_in_recep", "lettuce", "diningtable")
        self.check_trace(task, [
            ("go to fridge 1", self.visit("fridge 1", closed=True)),
            ("open fridge 1", self.visit("fridge 1", found=("cup 3", "egg 2", "potato 3", "potato 2"))),
            ("go to diningtable 1", self.visit("diningtable 1", found=("lettuce 1",))),
            ("take lettuce 1 from diningtable 1", self.take("lettuce 1")),
            ("go to sinkbasin 1", self.visit("sinkbasin 1", found=("spoon 1",))),
            ("clean lettuce 1 with sinkbasin 1", self.process("lettuce 1", "clean")),
            ("go to diningtable 1", self.visit("diningtable 1")),
            ("move lettuce 1 to diningtable 1", lambda m, s: None),
        ])

    def test_cool_pan_searches_three_stoveburners(self):
        task = TaskSpec("pick_cool_then_place_in_recep", "pan", "stoveburner")
        self.check_trace(task, [
            ("go to stoveburner 1", self.visit("stoveburner 1")),
            ("go to stoveburner 2", self.visit("stoveburner 2", found=("pot 1",))),
            ("go to stoveburner 3", self.visit("stoveburner 3", found=("pan 1",))),
            ("take pan 1 from stoveburner 3", self.take("pan 1")),
            ("go to fridge 1", self.visit("fridge 1", closed=True)),
            ("cool pan 1 with fridge 1", self.process("pan 1", "cool")),
            ("go to stoveburner 1", self.visit("stoveburner 1")),
            ("move pan 1 to stoveburner 1", lambda m, s: None),
        ])
