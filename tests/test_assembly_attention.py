from datetime import date
import unittest
from assembly_attention import assembly_warning, pending_parts

TODAY = date(2027, 1, 10)


def row(pid, state=None, *, oid=1, route=0, seq=10, procurement=1):
    return dict(part_id=pid, order_id=oid, part_no=f'P{pid}', part_name='part', quantity=5,
                route_id=route, process_order=seq, procurement_id=procurement, procurement_status=state)


class AssemblyAttentionTests(unittest.TestCase):
    def test_unstarted_and_overdue_only(self):
        base = dict(state='計画', assembly_start_date='2027-01-09', parts_completion_date='2027-01-09')
        self.assertIn('着手遅れ', assembly_warning(base, 0, TODAY))
        self.assertIn('部品集結遅れ', assembly_warning(base, 1, TODAY))
        self.assertNotIn('着手遅れ', assembly_warning(dict(base,state='進行中'), 1, TODAY))
        self.assertEqual(assembly_warning(dict(base,assembly_start_date='2027-01-10',parts_completion_date=None), 1, TODAY), '')
        self.assertEqual(assembly_warning(dict(base,state='完了',parts_completion_date='不正'), 1, TODAY), '')

    def test_final_logistics_not_engineering_progress(self):
        rows=[row(1,'納入済'),row(1,'発注済',seq=20,procurement=2),row(2,'出庫済'),row(3,'入庫確認済'),row(4,'完了')]
        result=pending_parts(rows,{})
        self.assertEqual([x['part_id'] for x in result[1]],[1,4])
        self.assertEqual(result[1][0]['checks'],[('通常','発注済')])

    def test_order_and_route_independence_and_no_procurement(self):
        rows=[row(1,'出庫済'),row(1,'未手配',route=7,procurement=2),row(2,procurement=None,oid=2),row(3,'出庫済',oid=2)]
        result=pending_parts(rows,{3:{'number':'BULK'}})
        self.assertEqual(result[1][0]['checks'],[('追加(ID:7)','未手配')])
        self.assertEqual([x['checks'] for x in result[2]],[[('通常','手配なし')],[('通常','まとめ手配・出庫 0/5個')]])

    def test_all_logistics_stages_received(self):
        states=['納入済','検査済','入庫済','入庫','入庫確認済','入庫済（確認）','出庫準備','出庫済']
        self.assertEqual(pending_parts([row(i,s) for i,s in enumerate(states,1)],{}),{})


if __name__=='__main__':
    unittest.main()
