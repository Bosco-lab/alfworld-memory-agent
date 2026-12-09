"""Regression cases for instance-consistent, facts-based task progress."""
from copy import deepcopy
import unittest
from analysis.task_progress import (ProgressSpec, ProgressTracker, PLACE, TWO, LOOK,
                                    goal_satisfied, goal_expression, validate_goal)


def truth(objects=None, held=(), clean=(), hot=(), cool=(), toggled=(), at=()):
    return {'object_locations': deepcopy(objects or {}), 'held_objects': list(held),
            'clean_objects': list(clean), 'hot_objects': list(hot), 'cool_objects': list(cool),
            'toggled_objects': list(toggled), 'at_receptacles': list(at)}


class ProgressTests(unittest.TestCase):
    def make(self, family=PLACE, obj='mug', dest='cabinet', state=None, obs='', commands=()):
        self.state = state or truth({'mug 1': ['desk 1'], 'mug 2': ['desk 1']})
        spec = ProgressSpec(family, obj, lamp_type=dest) if family == LOOK else ProgressSpec(family, obj, dest)
        self.tracker = ProgressTracker(spec, self.state, obs, commands)
        return self.tracker

    def step(self, command, after, *, invalid=False, feedback='', admissible=()):
        result = self.tracker.advance(step=self.tracker.step+1, command=command,
            truth_before=self.state, truth_after=after, feedback=feedback,
            admissible_commands=admissible, is_invalid_action=invalid)
        self.state = after
        return result

    def take(self, obj='mug 1'):
        after = deepcopy(self.state);after['object_locations'][obj]=['hand'];after['held_objects']=[obj]
        return self.step(f'take {obj} from desk 1', after)

    def place(self, obj='mug 1', dest='cabinet 1'):
        after=deepcopy(self.state);after['object_locations'][obj]=[dest];after['held_objects']=[]
        return self.step(f'move {obj} to {dest}', after)

    def test_hidden_targets_do_not_count_as_discovered(self):
        self.make();self.assertEqual(self.tracker.snapshot(self.state)['numerator'],0)

    def test_task_instruction_not_discovery(self):
        self.make(obs='Your task is to: put mug 1 on cabinet 1.')
        self.assertEqual(self.tracker.snapshot(self.state)['numerator'],0)

    def test_positive_listing_counts_discovery(self):
        self.make(obs='On the desk 1, you see a mug 1.')
        self.assertEqual(self.tracker.snapshot(self.state)['numerator'],1)

    def test_public_admissible_take_counts_discovery(self):
        self.make(commands=['take mug 1 from desk 1'])
        self.assertEqual(self.tracker.snapshot(self.state)['numerator'],1)

    def test_failed_pickup_does_not_create_progress(self):
        self.make();r=self.step('take mug 1 from desk 1',deepcopy(self.state),invalid=True,feedback='Nothing happens.')
        self.assertEqual(r['numerator'],0)

    def test_feedback_without_physical_pickup_is_not_taken(self):
        self.make();r=self.step('take mug 1 from desk 1',deepcopy(self.state),feedback='You pick up the mug 1.')
        self.assertEqual(r['numerator'],0)

    def test_pickup_keeps_history_after_placement(self):
        self.make();self.assertEqual(self.take()['numerator'],2)
        r=self.place();self.assertEqual(r['progress_rate'],1)
        self.assertEqual(r['assignment'][0]['first_taken']['step'],1)

    def test_retrieving_placed_object_revokes_placement(self):
        self.make();self.take();self.place()
        after=deepcopy(self.state);after['held_objects']=['mug 1'];after['object_locations']['mug 1']=['hand']
        r=self.step('take mug 1 from cabinet 1',after)
        self.assertEqual(r['numerator'],2);self.assertFalse(r['goal_satisfied'])

    def test_exact_type_pen_is_not_pencil(self):
        self.make(obj='pen',state=truth({'pencil 1':['desk 1']}),obs='You see a pencil 1.')
        self.assertEqual(self.tracker.snapshot(self.state)['numerator'],0)

    def test_processed_other_object_cannot_complete_held_object(self):
        self.make(family='pick_clean_then_place_in_recep');self.take()
        after=deepcopy(self.state);after['clean_objects']=['mug 2']
        r=self.step('look',after)
        self.assertEqual(r['numerator'],2);self.assertEqual(r['denominator'],4)

    def test_temperature_reversal_revokes_processing(self):
        self.make(family='pick_heat_then_place_in_recep');self.take()
        after=deepcopy(self.state);after['hot_objects']=['mug 1']
        self.assertEqual(self.step('heat mug 1 with microwave 1',after)['numerator'],3)
        after=deepcopy(self.state);after['hot_objects']=[];after['cool_objects']=['mug 1']
        self.assertEqual(self.step('cool mug 1 with fridge 1',after)['numerator'],2)

    def test_dirty_placement_is_partial_not_success(self):
        self.make(family='pick_clean_then_place_in_recep');self.take();r=self.place()
        self.assertEqual(r['numerator'],3);self.assertFalse(r['goal_satisfied'])

    def test_two_objects_need_same_container_instance(self):
        self.make(family=TWO);self.take();self.place();self.take('mug 2');r=self.place('mug 2','cabinet 2')
        self.assertEqual(r['numerator'],5);self.assertEqual(r['denominator'],6)
        self.assertFalse(r['goal_satisfied'])

    def test_two_objects_same_container_completes(self):
        self.make(family=TWO);self.take();self.place();self.take('mug 2');r=self.place('mug 2')
        self.assertEqual(r['progress_rate'],1);self.assertTrue(r['goal_satisfied'])

    def test_one_object_cannot_fill_two_slots(self):
        self.make(family=TWO,state=truth({'mug 1':['desk 1']}));self.take();r=self.place()
        self.assertEqual(r['numerator'],3);self.assertEqual(len(r['assignment']),1)

    def test_light_elsewhere_is_not_inspection(self):
        self.make(family=LOOK,dest='desklamp',state=truth({'mug 1':['desk 1'],'desklamp 1':['desk 2']},toggled=['desklamp 1'],at=['desk 1']))
        r=self.take();self.assertEqual(r['numerator'],2);self.assertFalse(r['goal_satisfied'])

    def test_light_requires_target_in_hand(self):
        self.make(family=LOOK,dest='desklamp',state=truth({'mug 1':['desk 1'],'desklamp 1':['desk 1']},toggled=['desklamp 1'],at=['desk 1']))
        r=self.tracker.snapshot(self.state);self.assertFalse(r['goal_satisfied'])
        r=self.take();self.assertEqual(r['progress_rate'],1);self.assertTrue(r['goal_satisfied'])

    def test_wrong_lamp_type_does_not_complete(self):
        self.make(family=LOOK,dest='desklamp',state=truth({'mug 1':['desk 1'],'floorlamp 1':['desk 1']},toggled=['floorlamp 1'],at=['desk 1']))
        self.assertEqual(self.take()['numerator'],2)

    def test_missing_truth_is_error_not_zero(self):
        with self.assertRaises(ValueError):self.make(state={'held_objects':[]})

    def test_unverified_or_skipped_step_is_rejected(self):
        self.make()
        for step,matched in [(2,True),(1,False)]:
            with self.assertRaises(ValueError):
                self.tracker.advance(step=step,command='look',truth_before=self.state,truth_after=self.state,
                    feedback='',admissible_commands=[],is_invalid_action=False,matches_log=matched)

    def test_snapshot_does_not_read_future_state(self):
        self.make();initial=self.tracker.snapshot(self.state);self.take();self.place()
        self.assertEqual(initial['numerator'],0)

    def test_goal_parser_ignores_comment_and_initial_decoys(self):
        self.assertEqual(goal_expression('; (:goal fake)\n (:init (x)) (:goal (and (a))) )'),[':goal',['and',['a']]])

    def test_goal_mismatch_is_rejected(self):
        with self.assertRaises(ValueError):validate_goal(ProgressSpec(PLACE,'mug','cabinet'),'(:goal (and (isclean mug1)))')


if __name__ == '__main__':unittest.main()
