"""Shared state rollback policy for both execution models."""

def is_rollback(previous, target):
    return previous != target and (target == '未着手' or previous == '完了')
