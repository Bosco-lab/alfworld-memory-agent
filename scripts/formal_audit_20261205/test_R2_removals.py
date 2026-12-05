from copy import deepcopy
import unittest
from review_R2_removals import review


def parse(command):
    if command.startswith('go to '):return dict(verb='go',object=None,destination=command[6:])
    if command.startswith('take '):
        obj,dest=command[5:].split(' from ');return dict(verb='take',object=obj,destination=dest)
    if command.startswith('move '):
        obj,dest=command[5:].split(' to ');return dict(verb='move',object=obj,destination=dest)
    return dict(verb='look',object=None,destination=None)


class R2RemovalTests(unittest.TestCase):
    def setUp(self):
        self.event=dict(run_key='run',episode_id='ep',group='M5-V',step=4,round=0,candidate_index=1,rule='R2',
            command='go to shelf 1',judgment={'verdict':'refuted','reason_code':'target_was_in_original_search_feedback',
            'evidence':{'observed':['book 1'],'search_step':1,'held_objects':[]},'necessary_action':None})
        self.rows=[dict(step=i,command=c,feedback=f,is_invalid_action=False,task_spec={'object_type':'book'}) for i,c,f in [
            (1,'go to shelf 1','On the shelf 1, you see a book 1.'),
            (2,'take book 1 from shelf 1','You pick up the book 1 from the shelf 1.'),
            (3,'move book 1 to desk 1','You move the book 1 to the desk 1.'),
            (4,'look','room')]]

    def run_review(self):return review(self.event,self.rows,lambda obj:obj.split()[0],parse)

    def test_verified_removal_corrects_legacy_false_positive(self):
        result=self.run_review();self.assertTrue(result['changed'])
        self.assertEqual(result['reviewed_judgment']['verdict'],'supported')
        self.assertIsNone(result['reviewed_judgment']['necessary_action'])
        self.assertEqual(self.event['judgment']['verdict'],'refuted')

    def test_all_original_targets_must_be_removed(self):
        self.event['judgment']['evidence']['observed'].append('book 2')
        self.assertFalse(self.run_review()['changed'])

    def test_returned_target_blocks_correction(self):
        self.rows[2]['command']='move book 1 to shelf 1'
        self.assertFalse(self.run_review()['changed'])

    def test_even_non_target_placement_blocks_correction(self):
        self.rows[2]['command']='move pen 1 to shelf 1'
        self.assertFalse(self.run_review()['changed'])

    def test_failed_pickup_does_not_prove_removal(self):
        self.rows[1]['is_invalid_action']=True
        self.assertFalse(self.run_review()['changed'])

    def test_future_pickup_is_excluded(self):
        self.event['step']=2
        self.assertFalse(self.run_review()['changed'])


if __name__=='__main__':unittest.main(verbosity=2)
