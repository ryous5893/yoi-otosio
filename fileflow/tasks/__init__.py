"""業務IDとタスクの対応表。"""
from __future__ import annotations

from . import b15_materials, b17_latest, b30_slip_check, b51_orders, b55_inspection, b59_storage, b60_backup
from .base import Task
from .renamer import B08, B56

REGISTRY: dict[str, Task] = {t.id: t for t in (
    B08,
    b15_materials.TASK,
    b17_latest.TASK,
    b30_slip_check.TASK,
    b51_orders.TASK,
    b55_inspection.TASK,
    B56,
    b59_storage.TASK,
    b60_backup.TASK,
)}
