import ast
from datetime import date
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from assembly_dashboard import assembly_dashboard_snapshot
from assembly_attention import assembly_warning, pending_parts, pending_sub_assys
from assembly_actuals import update_assembly_state
from assembly_completion import preview_completion
from progress_procurement_route import normal_part_progress_index, order_progress_index, aggregate_progress, started_procurement_ids
from progress_completion import completed_procurement_ids, projected_status
from common_progress_master import STATUS_PROGRESS
from bulk_progress_view import bulk_progress_view
from progress_attention import attention_index, attention_judgement, is_late
from bulk_issue import issue_index
import test_assembly_completion as fixture

TODAY = date(2027, 1, 10)


def row(oid, state='計画', series='M', prod='A', process='ID-001', **kw):
    return dict(id=oid, state=state, series=series, production_no=prod, assembly_process=process,
                assembly_start_date=None, assembly_finish_date=None, parts_completion_date=None, **kw)


class DashboardProjectionTests(unittest.TestCase):
    def test_completion_rate_separate_from_state_and_grouped_by_serial_model(self):
        rows = [row(1,'完了'),row(2,'進行中'),row(3,'保留',prod='B'),
                row(4,'完了',series='N'),row(5,'計画',prod='B')]
        facts, series, product, total, counts = assembly_dashboard_snapshot(rows, {}, {}, TODAY)
        self.assertEqual((total.completed,total.total,total.percent),(2,5,40))
        self.assertEqual(product['M','A'].percent,50)
        self.assertEqual(product['M','B'].percent,0)
        self.assertEqual(product['N','A'].percent,100)
        self.assertEqual(series['M'].percent,25)
        self.assertEqual(counts,{'計画':1,'進行中':1,'完了':2,'保留':1,'未展開':0,'未確認':0})
        self.assertEqual(facts[3].state,'保留')

    def test_unexpanded_and_duplicate_rows_do_not_create_false_completion(self):
        rows = [row(1,'完了'),row(1,'完了'),row(2,'計画',process=''),row(3,process=None,prod='B')]
        facts, series, product, total, counts = assembly_dashboard_snapshot(rows, {}, {}, TODAY)
        self.assertEqual((total.completed,total.total,total.unexpanded),(1,1,2))
        self.assertIsNone(product['M','A'].percent)
        self.assertIsNone(product['M','B'].percent)
        self.assertIsNone(series['M'].percent)
        self.assertEqual(facts[2].state,'未展開')
        self.assertEqual(counts['未展開'],2)

    def test_rounding_does_not_claim_completion(self):
        rows = [row(i,'完了') for i in range(1000)] + [row(1000,'進行中')]
        self.assertEqual(assembly_dashboard_snapshot(rows,{}, {},TODAY)[3].percent,99)

    def test_warning_shared_and_dates_distinct(self):
        r=row(1)
        r.update(assembly_start_date='2027-01-09',assembly_finish_date='2027-01-09',parts_completion_date='2027-01-08')
        facts,*_=assembly_dashboard_snapshot([r],{1:[1,2]},{1:[1]},TODAY)
        fact=facts[1]
        self.assertEqual(fact.warning,assembly_warning(r,2,TODAY,1))
        self.assertIn('組立着手遅れ',fact.warning)
        self.assertIn('部品集結遅れ（2件）',fact.warning)
        self.assertIn('Sub Assy集結遅れ（1件）',fact.warning)
        self.assertIn('組立完了予定超過',fact.warning)
        self.assertTrue(fact.late)
        self.assertEqual(fact.earliest_due,'2027-01-08')
        for state in ('進行中','保留'):
            r['state']=state
            self.assertNotIn('組立着手遅れ',assembly_warning(r,0,TODAY))
            self.assertIn('組立完了予定超過',assembly_warning(r,0,TODAY))
        r['state']='完了'
        self.assertEqual(assembly_warning(r,0,TODAY),'')
        r.update(state='計画',assembly_finish_date='2027-01-10',assembly_start_date='2027-01-10')
        self.assertEqual(assembly_warning(r,0,TODAY),'')
        r.update(assembly_process='')
        self.assertFalse(assembly_dashboard_snapshot([r],{1:[1]},{1:[1]},TODAY)[0][1].alerts)

    def test_empty_and_unknown_states(self):
        self.assertIsNone(assembly_dashboard_snapshot([],{}, {},TODAY)[3].percent)
        result=assembly_dashboard_snapshot([row(1,'旧状態'),row(2,'未着手')],{}, {},TODAY)
        self.assertEqual(result[4]['未確認'],1)
        self.assertEqual(result[4]['計画'],1)
        self.assertEqual(result[3].percent,0)


class Cell:
    def __init__(self, value):
        self.value=value
        self.roles={}
    def setData(self,key,value): self.roles[key]=value
    def data(self,key): return self.roles.get(key)
    def setForeground(self,*_): pass
    def setToolTip(self,*_): pass


class Table:
    def setRowCount(self,n):
        self.rows=n; self.items={}; self.bars={}
    def setSortingEnabled(self,*_): pass
    def setItem(self,r,c,item): self.items[r,c]=item
    def setCellWidget(self,r,c,item): self.bars[r,c]=item
    def item(self,r,c): return self.items.get((r,c))


class DashboardIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture.CompletionTests('test_explicit_deeming_all_and_isolation')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.db=self.fixture.db
        self.c=self.fixture.c
        self.c.execute("UPDATE production_orders SET assembly_start_date='2027-01-05',assembly_finish_date='2027-01-09',parts_completion_date='2027-01-04' WHERE id=2")
        self.c.commit()
        tree=ast.parse((Path(__file__).resolve().parents[1]/'main.py').read_text(encoding='utf-8-sig'))
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='DashboardWidget')
        methods={'refresh','open_action_procurement','open_order_assembly','order_assessment','procurement_judgement'}
        nodes=[n for n in cls.body if getattr(n,'name',None) in methods]
        names=next(n for n in tree.body if getattr(n,'name',None)=='assembly_process_names')
        from assembly_master_store import format_assembly_master_id
        ns=dict(globals(),date=SimpleNamespace(today=lambda:TODAY),
                Qt=SimpleNamespace(UserRole=32),QTableWidgetItem=Cell,
                normalize_header=lambda v: str(v).casefold(),_mes_status_qcolor=lambda c:c,
                format_assembly_master_id=format_assembly_master_id)
        exec(compile(ast.Module(body=[names,*nodes],type_ignores=[]),'main.py','exec'),ns)
        self.widget=SimpleNamespace(db=self.db, STATUS_PROGRESS=STATUS_PROGRESS,
            series_filter=Mock(),state_filter=Mock(),search=Mock(),summary=Mock(),
            card_labels={k:Mock() for k in ('orders','today_due','today_issue','warning','late','unarranged','assembly_done','assembly_attention')},
            series_table=Table(),order_table=Table(),bottleneck_table=Table(),action_table=Table(),
            make_progress_bar=lambda value:SimpleNamespace(value=value,setToolTip=lambda *_:None),
            assembly_requested=Mock(),procurement_requested=Mock(),
            order_assessment=ns['order_assessment'],procurement_judgement=ns['procurement_judgement'])
        self.widget.series_filter.currentText.return_value='すべて'
        self.widget.state_filter.currentText.return_value='すべて'
        self.widget.search.text.return_value=''
        self.ns=ns

    def refresh(self):
        self.ns['refresh'](self.widget)

    def order_row(self, oid):
        return next(r for (r,c),item in self.widget.order_table.items.items() if c==0 and item.data(32)==oid)

    def test_actual_update_changes_dashboard_without_writes_or_procurement_progress(self):
        self.refresh()
        t=self.widget.order_table
        i=self.order_row(2)
        self.assertEqual(t.item(i,9).value,'計画')
        self.assertEqual(t.item(i,11).value,'遅延')
        self.assertEqual(t.bars[i,10].value,0)
        self.assertIn('組立完了予定超過',t.item(i,14).value)
        self.assertEqual(self.widget.card_labels['assembly_attention'].setText.call_args.args,('1',))
        update_assembly_state(self.c,2,'計画','進行中')
        self.refresh()
        i=self.order_row(2)
        self.assertEqual(t.item(i,9).value,'進行中')
        self.assertNotIn('組立着手遅れ',t.item(i,14).value)
        update_assembly_state(self.c,2,'進行中','完了',approved=preview_completion(self.c,2))
        changes=self.c.total_changes
        self.refresh()
        i=self.order_row(2)
        self.assertEqual(t.item(i,9).value,'完了')
        self.assertEqual(t.bars[i,10].value,100)
        self.assertEqual(self.widget.series_table.bars[0,7].value,50)
        self.assertEqual(t.bars[self.order_row(4),10].value,0)
        self.assertEqual(t.item(i,14).value,'－')
        self.assertEqual(self.widget.card_labels['assembly_done'].setText.call_args.args,('2/4',))
        self.assertEqual(self.c.total_changes,changes)
        supply_progress=t.bars[i,8].value
        update_assembly_state(self.c,2,'完了','進行中',mode=self.fixture.admin)
        self.refresh()
        i=self.order_row(2)
        self.assertEqual(t.bars[i,10].value,50)
        self.assertEqual(t.bars[i,8].value,supply_progress)
        self.assertEqual(t.item(i,11).value,'遅延')

    def test_action_navigation_and_search(self):
        self.refresh()
        table=self.widget.action_table
        i=next(r for (r,c),item in table.items.items() if c==0 and item.data(33)=='assembly')
        self.ns['open_action_procurement'](self.widget,i,0)
        self.widget.assembly_requested.emit.assert_called_once_with(2)
        i=next(r for (r,c),item in table.items.items() if c==0 and item.data(33)=='procurement')
        key=table.item(i,0).data(32)
        self.ns['open_action_procurement'](self.widget,i,0)
        self.widget.procurement_requested.emit.assert_called_once_with(key)
        self.ns['open_order_assembly'](self.widget,self.order_row(1),9)
        self.widget.assembly_requested.emit.assert_called_with(1)
        self.widget.search.text.return_value='組立完了予定超過'
        self.refresh()
        self.assertEqual(self.widget.order_table.rows,1)
        self.assertEqual(self.widget.action_table.rows,1)

if __name__=='__main__':
    unittest.main()
