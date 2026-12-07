"""有序步骤规则的「下一步」提示。

README §5.1 要求丙显示下一步的名称，但乙的 ``sessions.submit_frame`` 只回传稳定类别与
事件，不回传步骤进度。这里按 ``backend.rules`` 的推进规则做一份**只用于显示**的镜像：
它不参与触发判定，触发仍由乙的 ``RuleEngine`` 决定；两份实现保持同样的重置与超时条件，
并在测试里用同一组输入与乙的引擎逐帧对照。
"""

from typing import Optional

from .project import MAX_SEQUENCE_STEPS, MIN_SEQUENCE_STEPS, class_name, sequence_rules


class SequenceHint:
    """按帧维护每条有序步骤规则的进度，生成一句中文提示。"""

    def __init__(self, project: Optional[dict]):
        self._rules = []
        self._progress = {}
        self._step_ms = {}
        self._waiting_idle = {}
        self._idle = None
        self.reset(project)

    def reset(self, project: Optional[dict] = None) -> None:
        if project is not None:
            self._idle = next((item["classId"] for item in project.get("categories", [])
                               if item.get("isIdle")), None)
            self._rules = []
            for rule in sequence_rules(project):
                steps = list(rule.get("classIds") or [])
                if not MIN_SEQUENCE_STEPS <= len(steps) <= MAX_SEQUENCE_STEPS:
                    continue
                self._rules.append({
                    "ruleId": rule["ruleId"],
                    "steps": steps,
                    "names": [class_name(project, item) for item in steps],
                    "timeout": float(rule.get("stepTimeoutMs", 2000)),
                })
        self._progress = {rule["ruleId"]: 0 for rule in self._rules}
        self._step_ms = {rule["ruleId"]: None for rule in self._rules}
        self._waiting_idle = {rule["ruleId"]: False for rule in self._rules}

    @property
    def has_rules(self) -> bool:
        return bool(self._rules)

    def update(self, t_ms: float, stable_class_id: Optional[str], changed: bool) -> str:
        """推进一帧并返回提示文本；没有启用的有序步骤规则时返回空串。"""
        if not self._rules:
            return ""
        t_ms = float(t_ms)
        for rule in self._rules:
            self._advance(rule, t_ms, stable_class_id, changed)
        return self._text()

    def _advance(self, rule: dict, t_ms: float, stable: Optional[str], changed: bool) -> None:
        rule_id = rule["ruleId"]
        steps = rule["steps"]

        if self._waiting_idle[rule_id]:
            if changed and stable == self._idle:
                self._waiting_idle[rule_id] = False
            return

        progress = self._progress[rule_id]
        last_ms = self._step_ms[rule_id]
        if progress > 0 and last_ms is not None and t_ms - last_ms > rule["timeout"]:
            progress = 0
            self._progress[rule_id] = 0
            self._step_ms[rule_id] = None

        if progress == 0:
            if changed and stable == steps[0]:
                self._progress[rule_id] = 1
                self._step_ms[rule_id] = t_ms
            return

        if stable is None or stable == self._idle or not changed:
            return

        if stable == steps[progress]:
            progress += 1
            if progress == len(steps):
                self._progress[rule_id] = 0
                self._step_ms[rule_id] = None
                self._waiting_idle[rule_id] = True
            else:
                self._progress[rule_id] = progress
                self._step_ms[rule_id] = t_ms
        elif stable == steps[0]:
            self._progress[rule_id] = 1
            self._step_ms[rule_id] = t_ms
        else:
            self._progress[rule_id] = 0
            self._step_ms[rule_id] = None

    def _text(self) -> str:
        # 优先显示正在推进的那条规则；都没有进度时显示第一条的起点。
        active = next((rule for rule in self._rules if self._progress[rule["ruleId"]] > 0
                       or self._waiting_idle[rule["ruleId"]]), self._rules[0])
        steps = active["names"]
        total = len(steps)
        rule_id = active["ruleId"]

        if self._waiting_idle[rule_id]:
            return f"有序步骤 {(' → '.join(steps))}：已完成，回到空闲后可再次触发"
        progress = self._progress[rule_id]
        if progress == 0:
            return f"有序步骤：等待「{steps[0]}」（1/{total}）"
        done = " → ".join(steps[:progress])
        return f"有序步骤：已完成 {done}，等待「{steps[progress]}」（{progress + 1}/{total}）"

