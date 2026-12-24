"""Organize existing MES screens by workflow without duplicating screen state."""

# A root page owns its own sub-tabs (masters), or contains grouped leaf screens.
WORKFLOW_TABS = (
    ("ダッシュボード", "dashboard", ()),
    ("① 基本マスタ", "basic_masters", ()),
    ("② 工程マスタ", "masters", ()),
    ("③ 生産計画・部品表", None, (
        ("生産計画", "orders"), ("部品表", "bom"),
    )),
    ("④ 手配計画", None, (
        ("手配", "procurements"), ("進捗ツリー", "progress_tree"),
    )),
    ("⑤ 製作・組立実績", None, (
        ("製作指示", "work_orders"), ("組立実績", "assembly_actuals"),
    )),
)


class WorkflowNavigation:
    """Select both the root group and its leaf when following a screen link."""

    def __init__(self, root, screens, tab_factory):
        self.root = root
        self._locations = {}
        for caption, attr, children in WORKFLOW_TABS:
            if attr is not None:
                page = getattr(screens, attr)
                root.addTab(page, caption)
                self._locations[page] = (page, None)
                continue
            group = tab_factory()
            root.addTab(group, caption)
            for child_caption, child_attr in children:
                page = getattr(screens, child_attr)
                group.addTab(page, child_caption)
                self._locations[page] = (group, group)

    def open_page(self, page):
        group, child_tabs = self._locations[page]
        if child_tabs is not None:
            child_tabs.setCurrentWidget(page)
        self.root.setCurrentWidget(group)
