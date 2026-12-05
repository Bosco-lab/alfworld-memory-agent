import unittest
from audit_formal import check_vote_independently
from aggregate_formal import choice_category, paired_comparison, premise_metrics


def generations(commands, failed=()):
    return [{'sample_idx':i,'format_error_step':i in failed,
             'candidates':[] if i in failed else [{'command':c}]} for i,c in enumerate(commands)]


class FormalAnalysisTests(unittest.TestCase):
    def check_vote(self, commands, expected, failed=()):
        return check_vote_independently(generations(commands,failed),expected,lambda text:text.strip().lower())

    def test_unanimous(self):
        self.check_vote(['look']*3,dict(command='look',vote_counts={'look':3},majority=True,unanimous=True,changed_from_sample0=False))

    def test_majority_overrides_first(self):
        self.check_vote(['look','inventory','inventory'],dict(command='inventory',vote_counts={'look':1,'inventory':2},majority=True,unanimous=False,changed_from_sample0=True))

    def test_three_distinct_preserves_first(self):
        self.check_vote(['look','inventory','go to desk 1'],dict(command='look',vote_counts={'look':1,'inventory':1,'go to desk 1':1},majority=False,unanimous=False,changed_from_sample0=False))

    def test_failed_first_recovers_without_majority(self):
        self.check_vote(['look','inventory','go to desk 1'],dict(command='inventory',vote_counts={'inventory':1,'go to desk 1':1},majority=False,unanimous=False,changed_from_sample0=True),failed=(0,))

    def test_all_failed_look(self):
        self.check_vote(['','',''],dict(command='look',vote_counts={},majority=False,unanimous=False,changed_from_sample0=False),failed=(0,1,2))

    def test_invalid_majority_is_not_silently_filtered(self):
        self.check_vote(['look','not an action','not an action'],dict(command='not an action',vote_counts={'look':1,'not an action':2},majority=True,unanimous=False,changed_from_sample0=True))

    def test_tampered_vote_is_detected(self):
        with self.assertRaises(AssertionError):
            self.check_vote(['look','inventory','inventory'],dict(command='look',vote_counts={'look':1,'inventory':2},majority=True,unanimous=False,changed_from_sample0=False))

    def test_unknowns_preserved_in_bounds(self):
        events=[{'judgment':{'verdict':v,'reason_code':'fixture'}} for v in ['supported']*3+['refuted']*2+['undetermined']*5]
        result=premise_metrics(events)
        self.assertEqual(result['coverage'],0.5)
        self.assertEqual(result['premise_error_rate_judgeable'],0.4)
        self.assertEqual(result['premise_error_lower_bound'],0.2)
        self.assertEqual(result['premise_error_upper_bound'],0.7)
        self.assertIsNone(result['formal_necessary_action_false_penalty_rate'])

    def test_zero_exposure_is_not_zero_error_rate(self):
        self.assertIsNone(premise_metrics([])['premise_error_rate_judgeable'])
        self.assertIsNone(premise_metrics([])['coverage'])

    def test_change_categories_are_mutually_exclusive(self):
        base=dict(changed_from_initial_first=True,regeneration_used=False,fallback_rule=None,initial_first_admissible=False,soft_changed=True)
        self.assertEqual(choice_category(base),'hard_filter_and_soft_scoring')
        self.assertEqual(choice_category(dict(base,soft_changed=False)),'hard_filter_only')
        self.assertEqual(choice_category(dict(base,initial_first_admissible=True)),'soft_scoring_only')
        self.assertEqual(choice_category(dict(base,regeneration_used=True)),'regeneration')

    def test_primary_pairs_exclude_repeats(self):
        def row(group,repeat,won,steps):
            return dict(group=group,repeat_id=repeat,phase='must' if repeat==0 else 'should',config_id=group+'-mid-test',
                split='valid_seen',task_id='task',won=won,steps=steps,cost_yuan_actual=0.1,run_key=group+str(repeat))
        data=[row('M4',0,False,100),row('M4-V',0,True,20),row('M4',1,True,10),row('M4-V',1,False,100)]
        result=paired_comparison(data,'M4','M4-V')
        self.assertEqual(result['n'],1)
        self.assertEqual(result['SR@30']['paired_gains'],1)
        self.assertEqual(result['SR@30']['paired_losses'],0)

    def test_missing_task_pairs_are_rejected(self):
        with self.assertRaises(AssertionError):
            paired_comparison([dict(group='M4',repeat_id=0,phase='must',config_id='M4-mid-x',split='valid_seen',task_id='task')],'M4','M4-V')


if __name__=='__main__':unittest.main(verbosity=2)
