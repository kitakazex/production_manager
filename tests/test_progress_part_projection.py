import unittest
from progress_part_projection import part_progress, part_progress_index

MAP = {'未手配':0,'発注済':25,'納入済':65,'入庫済':85,'出庫済':100}

def row(i, state='未手配', additional=0, part=1):
    return dict(id=i,status=state,is_additional=additional,part_id=part)

class PartProjectionTests(unittest.TestCase):
    def test_average_and_completion(self):
        rows=[row(1,'発注済'),row(2,'発注済'),row(3)]
        self.assertEqual(part_progress(rows,{1},MAP).percent,42)
        self.assertEqual(part_progress(rows,{1,2,3},MAP).status,'全工程進捗100%')
    def test_no_route_vs_unissued(self):
        self.assertEqual(part_progress([],set(),MAP).status,'工程未展開')
        self.assertEqual(part_progress([row(1)],set(),MAP).status,'全工程未手配')
    def test_additional_no_false_average(self):
        self.assertIsNone(part_progress([row(1),row(2,additional=1)],{1},MAP).percent)
    def test_bulk_even_empty(self):
        self.assertIsNone(part_progress([],set(),MAP,covered=True).percent)
    def test_index_independent_of_visible_rows(self):
        rows=[row(1,'発注済'),row(2),row(3,part=2)]
        index=part_progress_index(rows,{1},MAP,{2})
        self.assertEqual(index[1].percent,50)
        self.assertIsNone(index[2].percent)
        self.assertEqual(index[1],part_progress(rows[:2],{1},MAP))
    def test_legacy_progress_preserved(self):
        self.assertEqual(part_progress([row(1,'納入済')],set(),MAP).percent,65)
