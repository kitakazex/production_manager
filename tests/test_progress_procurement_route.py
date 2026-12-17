import unittest
from progress_procurement_route import convert_engineering, route_progress, route_progress_text
MAP={'未手配':0,'発注済':25,'納入済':65,'入庫済':85,'出庫済':100}
def row(i, state='発注済', route=0):
    return dict(id=i, process_order=i, status=state, route_id=route, is_additional=bool(route))
class RouteProgressTests(unittest.TestCase):
    def test_conversion(self):
        self.assertEqual([convert_engineering(x) for x in (0,25,50,75,100)], [25,36,47,58,69])
    def test_unstarted(self):
        self.assertEqual(route_progress([row(1)],set(),MAP,set()).percent,25)
        self.assertEqual(route_progress([row(1,'未手配')],set(),MAP,set()).percent,0)
    def test_started(self):
        self.assertEqual(route_progress([row(1),row(2)],{1},MAP,{1}).percent,52)
        self.assertEqual(route_progress([row(1)],{1},MAP,{1}).percent,69)
    def test_final_logistics(self):
        for state,p in [('納入済',70),('検査済',80),('出庫準備',90),('出庫済',100)]:
            self.assertEqual(route_progress([row(1),row(2,state)],{1,2},MAP,{1,2}).percent,p)
        self.assertEqual(route_progress([row(1,'出庫済'),row(2)],{1,2},MAP,{1,2}).percent,69)
    def test_stock_aliases_same_stage(self):
        for alias in ('入庫済','入庫','入庫確認済','入庫済（確認）'):
            self.assertEqual(route_progress([row(1,alias)],set(),MAP,set()).percent,85)
            self.assertEqual(route_progress([row(1,alias)],set(),MAP,set()).status,'入庫済')
    def test_independent_routes(self):
        text=route_progress_text([row(1,'出庫済'),row(2,'発注済',7)],{1},MAP,{1})
        self.assertIn('通常：100%',text); self.assertIn('追加(ID:7)：25%',text)
    def test_covered(self):
        self.assertIn('まとめ手配・未連携',route_progress_text([],set(),MAP,set(),covered=True))

    def test_selected_bar_uses_full_route_and_not_engineering_percent(self):
        from progress_procurement_route import selected_route_progress
        rows = [row(1), row(2), row(3, route=7)]
        label, p = selected_route_progress(rows, {1,2}, MAP, {1,2}, selected_id=2)
        self.assertEqual((label,p.percent), ('通常',69))
        label, p = selected_route_progress(rows, {1,2}, MAP, {1,2}, selected_id=3)
        self.assertEqual((label,p.percent), ('追加(ID:7)',25))
    def test_selected_bar_unknown_bulk_and_final_stage(self):
        from progress_procurement_route import selected_route_progress
        self.assertIsNone(selected_route_progress([],set(),MAP,set(),covered=True)[1].percent)
        self.assertEqual(selected_route_progress([row(1),row(2,'出庫済')],{1,2},MAP,{1,2},selected_id=1)[1].percent,100)
