import ast
from pathlib import Path
from types import SimpleNamespace
import unittest

from workflow_navigation import WorkflowNavigation, WORKFLOW_TABS


class FakeTabs:
    """Model Qt's direct-child selection: nested pages cannot select root tabs."""
    def __init__(self):
        self.tabs = []
        self.current = None

    def addTab(self, page, label):
        self.tabs.append((page, label))
        if self.current is None:
            self.current = page

    def setCurrentWidget(self, page):
        if page not in [p for p, _ in self.tabs]:
            raise AssertionError("not a direct tab")
        self.current = page


class WorkflowNavigationTests(unittest.TestCase):
    def setUp(self):
        attrs = ("dashboard", "basic_masters", "masters", "orders", "bom",
                 "procurements", "progress_tree", "work_orders", "assembly_actuals")
        self.pages = SimpleNamespace(**{attr: object() for attr in attrs})
        self.root = FakeTabs()
        self.nav = WorkflowNavigation(self.root, self.pages, FakeTabs)

    def test_root_workflow_order_and_default(self):
        self.assertEqual([label for _, label in self.root.tabs],
                         ["ダッシュボード", "① 基本マスタ", "② 工程マスタ",
                          "③ 生産計画・部品表", "④ 手配計画", "⑤ 製作・組立実績"])
        self.assertIs(self.root.current, self.pages.dashboard)

    def test_leaf_screens_kept_once(self):
        for index, attrs, labels in (
            (3, ("orders", "bom"), ("生産計画", "部品表")),
            (4, ("procurements", "progress_tree"), ("手配", "進捗ツリー")),
            (5, ("work_orders", "assembly_actuals"), ("製作指示", "組立実績")),
        ):
            group = self.root.tabs[index][0]
            self.assertEqual(group.tabs, [(getattr(self.pages, attr), label)
                                         for attr, label in zip(attrs, labels)])
        self.assertIs(self.root.tabs[1][0], self.pages.basic_masters)
        self.assertIs(self.root.tabs[2][0], self.pages.masters)

    def test_tree_navigation_selects_parent_and_child(self):
        self.nav.open_page(self.pages.progress_tree)
        self.assertIs(self.root.current, self.root.tabs[4][0])
        self.assertIs(self.root.current.current, self.pages.progress_tree)

    def test_work_order_navigation_selects_parent_and_child(self):
        self.nav.open_page(self.pages.assembly_actuals)
        self.nav.open_page(self.pages.work_orders)
        self.assertIs(self.root.current, self.root.tabs[5][0])
        self.assertIs(self.root.current.current, self.pages.work_orders)

    def test_manual_group_switch_retains_leaf(self):
        self.nav.open_page(self.pages.progress_tree)
        group = self.root.current
        self.nav.open_page(self.pages.dashboard)
        self.root.setCurrentWidget(group)
        self.assertIs(group.current, self.pages.progress_tree)

    def test_every_declared_screen_is_reachable(self):
        for _, attr, children in WORKFLOW_TABS:
            if attr is not None:
                page = getattr(self.pages, attr)
                self.nav.open_page(page)
                self.assertIs(self.root.current, page)
            else:
                for _, child_attr in children:
                    page = getattr(self.pages, child_attr)
                    self.nav.open_page(page)
                    self.assertIs(self.root.current.current, page)

    def test_main_window_handlers_use_group_navigation(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8"))
        window = next(node for node in tree.body
                      if isinstance(node, ast.ClassDef) and node.name == "MainWindow")
        calls = {node.name: ast.unparse(node) for node in window.body
                 if isinstance(node, ast.FunctionDef)}
        for method, attr in (("open_issued_work_order", "work_orders"),
                             ("open_supply_in_tree", "progress_tree"),
                             ("open_procurement_in_tree", "progress_tree")):
            self.assertIn(f"self.navigation.open_page(self.{attr})", calls[method])
            self.assertNotIn("self.tabs.setCurrentWidget", calls[method])
        self.assertIn("self.basic_masters.refresh()", calls["refresh_all"])
        self.assertIn("self.masters.refresh()", calls["refresh_all"])


if __name__ == "__main__":
    unittest.main()
