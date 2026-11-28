"""环境监测领域服务：异常报警联动安全交底和施工排期。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class EnvMonitorService(BaseModuleService):
    MODULE = "env_monitor"
    ENTITY = "监测数据"
    OPERATION_TERM = "采集数据"
    LIST_FIELDS = ["监测位置", "温度读数", "湿度读数", "光照强度", "振动频率", "记录时间", "监测设备", "备注说明"]
    REQUIRED_FIELDS = ["监测位置", "温度读数", "湿度读数"]
    STATUS_ORDER = ["待采集", "已采集", "已上传", "异常报警"]
    ACTION_RULES = {"采集数据": "已采集", "上传数据": "已上传", "标记异常": "异常报警"}
    NEGATIVE_ACTIONS = []

    @staticmethod
    def covered_processes(location: str) -> list[dict[str, Any]]:
        """监测点覆盖的在施工工序：核对施工区域，且工序须处于施工中。"""
        return [
            row for row in store.rows("work_sequence")
            if row.get("施工区域", "") == location and row.get("status") == "施工中"
        ]

    @staticmethod
    def schedules_paused_by(alarm_id: int) -> list[dict[str, Any]]:
        """被指定报警暂停的排期（读排期处置台账，兼容没有台账的旧排期）。"""
        paused = []
        for sched in store.rows("construction_schedule"):
            ledger = sched.get("暂停台账", [])
            if any(record.get("报警ID") == alarm_id for record in ledger):
                paused.append(sched)
        return paused

    def cross_module_verify(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> tuple[bool, str]:
        if action == "标记异常":
            location = entry.get("监测位置", "")
            # 异常标记前检查该位置是否有施工中的工序
            if not self.covered_processes(location):
                return False, "该位置无施工中工序，无需标记异常报警"
        return True, ""

    def cross_module_effect(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> list[dict]:
        effects = []
        if action != "标记异常":
            return effects
        location = entry.get("监测位置", "")
        processes = self.covered_processes(location)
        process_names = {row.get("工序名称", "") for row in processes}
        # 报警后自动暂停覆盖范围内的工序
        for ws_row in processes:
            ws_row["abnormal"] = True
            ws_row["环境报警"] = True
            effects.append(dict(ws_row))
        # 只暂停覆盖范围内的在执行排期：据区域和在执行工序登记暂停范围，
        # 并把报警回写到排期待处理清单；未开工排期保留待执行，无关排期不动。
        for sched in store.rows("construction_schedule"):
            if sched.get("status") != "执行中":
                continue
            if sched.get("计划工序", "") not in process_names:
                continue
            ledger = sched.setdefault("暂停台账", [])
            # 同一监测事件重复提交只登记一次暂停
            if any(record.get("报警ID") == entry_id for record in ledger):
                continue
            sched["abnormal"] = True
            sched["pending"] = True
            sched["报警来源"] = entry_id
            ledger.append({
                "报警ID": entry_id,
                "监测位置": location,
                "工序": sched.get("计划工序", ""),
                "窗口": f"{sched.get('开始日期', '')}~{sched.get('结束日期', '')}",
                "处置": "暂停",
            })
            effects.append(dict(sched))
        # 覆盖范围内工序的已签认安全交底需重新交底
        for safety in store.rows("safety_briefing"):
            if safety.get("status") == "已签认" and safety.get("交底工序", "") in process_names:
                safety["abnormal"] = True
                effects.append(dict(safety))
        return effects

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        all_rows = store.rows(self.MODULE)
        base["alerts"] = [
            {
                "报警ID": r.get("id"),
                "位置": r.get("监测位置"),
                "温度": r.get("温度读数"),
                "湿度": r.get("湿度读数"),
                "暂停排期": [
                    {
                        "排期ID": sched.get("id"),
                        "计划工序": sched.get("计划工序"),
                        "窗口": f"{sched.get('开始日期', '')}~{sched.get('结束日期', '')}",
                    }
                    for sched in self.schedules_paused_by(int(r.get("id", 0)))
                ],
            }
            for r in all_rows if r.get("status") == "异常报警"
        ]
        return base
