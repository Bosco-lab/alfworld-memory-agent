import unittest
from review_unknown_prefixes import inspect_prefix


def parse(command):
    if command.startswith('go to '):return dict(verb='go',destination=command[6:])
    if command.startswith('move '):return dict(verb='move',destination=command.split(' to ')[1])
    return dict(verb='look',destination=None)


def listing(text,destination):
    return [] if text==destination+' empty' else ['book 1'] if text==destination+' book' else None


class PrefixReviewTests(unittest.TestCase):
    def setup_rows(self):
        return [dict(step=i,command='look',feedback=text,observation='room',task_spec={'object_type':'book'},is_invalid_action=False)
                for i,text in enumerate(['shelf 1 empty','other','shelf 1 book'],1)]

    def event(self,step=2):
        return dict(episode_id='ep',run_key='run',group='M4-V',step=step,round=0,candidate_index=0,
            command='go to shelf 1',rule='R2',judgment={'verdict':'undetermined',
            'reason_code':'full_search_not_independently_verified','evidence':{'search_step':0}})

    def test_future_listing_cannot_change_judgment(self):
        result=inspect_prefix(self.event(),self.setup_rows(),listing,lambda obj:obj.split()[0],parse)
        self.assertTrue(result['supplementary_premise_supported'])
        self.assertEqual(result['last_verified_public_listing']['step'],1)
        self.assertFalse(result['main_verdict_modified'])

    def test_intervening_placement_preserves_unknown(self):
        rows=self.setup_rows();rows[1]['command']='move book 1 to shelf 1'
        result=inspect_prefix(self.event(3),rows,listing,lambda obj:obj.split()[0],parse)
        self.assertFalse(result['supplementary_premise_supported'])
        self.assertEqual(result['later_successful_placements'],[2])

    def test_no_prior_listing_preserves_unknown(self):
        rows=self.setup_rows();rows[0]['feedback']='other'
        result=inspect_prefix(self.event(),rows,listing,lambda obj:obj.split()[0],parse)
        self.assertFalse(result['supplementary_premise_supported'])


if __name__=='__main__':unittest.main(verbosity=2)
