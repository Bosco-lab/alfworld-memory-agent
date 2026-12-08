from copy import deepcopy
import unittest
from analysis.progress_tables import endpoint_summary,group_summary,main_table,aggregate,in_scope


def row(i,n,d,*,won=False,repeat=0,budget=1700,steps=100):
    s={'numerator':n,'denominator':d}
    return dict(episode_id=str(i),phase='must' if repeat==0 else 'should',repeat_id=repeat,budget_tokens=budget,
        group='M4',split='valid_seen',task_id='task'+str(i),task_type='example',steps=steps,won=won,
        final=s,at30=deepcopy(s),progress_decrease_steps=0)


class AggregateTests(unittest.TestCase):
    def test_macro_is_not_micro(self):
        r=endpoint_summary([row(1,1,3),row(2,3,4)],'final')
        self.assertAlmostEqual(r['mean_progress'],13/24)
        self.assertAlmostEqual(r['micro_fraction_not_primary'],4/7)
        self.assertNotEqual(r['mean_progress'],r['micro_fraction_not_primary'])

    def test_empty_failure_subset_is_null(self):
        r=group_summary([row(1,3,3,won=True,steps=10)])
        self.assertIsNone(r['failed_final']['mean_progress'])
        self.assertEqual(r['failed_final']['n_episodes'],0)

    def test_thirty_step_failure_set_differs_from_final(self):
        r=group_summary([row(1,3,3,won=True,steps=60)])
        self.assertEqual(r['failed_at30']['n_episodes'],1)
        self.assertEqual(r['failed_final']['n_episodes'],0)

    def test_repeats_and_other_budgets_not_in_main(self):
        rows=[row(1,1,3),row(1,3,3,repeat=1),row(2,3,3,budget=376)]
        r=next(r for r in main_table(rows) if r['group']=='M4')
        self.assertEqual(r['n_scored'],1);self.assertAlmostEqual(r['progress_rate'],1/3)

    def test_missing_rows_reduce_coverage_not_score(self):
        r=next(r for r in main_table([row(1,3,3)]) if r['group']=='M4')
        self.assertEqual(r['progress_rate'],1)
        self.assertAlmostEqual(r['coverage'],1/274)

    def test_duplicate_tasks_rejected(self):
        with self.assertRaises(ValueError):main_table([row(1,1,3),row(1,2,3)])

    def test_duplicate_episode_ids_rejected(self):
        with self.assertRaises(ValueError):aggregate([row(1,1,3),row(1,2,3)])

    def test_invalid_fraction_rejected(self):
        for n,d in [(4,3),(-1,3),(0,0)]:
            with self.assertRaises(ValueError):endpoint_summary([row(1,n,d)],'final')


if __name__=='__main__':unittest.main()
