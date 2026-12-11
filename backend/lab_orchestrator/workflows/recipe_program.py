"""Parse ordered recipe controls and expand bounded steps for each sample plate."""

from operator import eq, ge, gt, le, lt, ne

from .validation import require

LOOPS = {
    "while": "endwhile",
    "dowhile": "enddowhile"
    }
MARKERS = {
    "elif",
    "else",
    "endif",
    *LOOPS.values()
    }
CONDITIONAL = {
    "if",
    "elif",
    *LOOPS
    }
TEXT_FIELDS = {
    "id",
    "barcode",
    "type",
    "initial_location",
    "final_location"
    }
COMPARISONS = {
    "eq": eq,
    "ne": ne,
    "lt": lt,
    "lte": le,
    "gt": gt,
    "gte": ge
    }
MAX_ACTIONS = 50
MAX_PROGRAM_VISITS = 5000


def validate_control(row):
    kind = row["control"]
    name = f"节点 {row['id']}"
    require(kind in CONDITIONAL | MARKERS, f"{name}：不支持的控制节点")
    fields = {"id", "control"}
    if kind not in {"endif", *LOOPS.values()}:
        fields.add("enabled")
    if kind in CONDITIONAL:
        fields.add("condition")
        condition = row.get("condition")
        require(
            isinstance(condition, dict)
            and set(condition) == {"field", "operator", "value"},
            f"{name}：请配置完整条件",
        )
        field, operator, value = (
            condition["field"],
            condition["operator"],
            condition["value"],
        )
        if field == "iteration":
            require(
                type(value) is int and 0 <= value <= 50 and operator in COMPARISONS,
                f"{name}：轮次条件需要 0 到 50 的整数",
            )
        else:
            require(
                field in TEXT_FIELDS
                and operator in ("eq", "ne")
                and isinstance(value, str)
                and len(value) <= 200,
                f"{name}：样品板条件支持文本等于或不等于",
            )
    if kind in LOOPS:
        fields.add("max_iterations")
        maximum = row.get("max_iterations")
        require(
            type(maximum) is int and 1 <= maximum <= 50,
            f"{name}：循环上限必须为 1 到 50",
        )
    require(not set(row) - fields, f"{name}：控制节点包含不支持的字段")


def parse_program(rows):
    """Parse balanced IF and loop blocks, even when an entire block is disabled."""
    cursor = 0

    def current_kind():
        return rows[cursor].get("control") if cursor < len(rows) else None

    def take():
        nonlocal cursor
        row = rows[cursor]
        cursor += 1
        return row

    def sequence(stops=()):
        commands = []
        while cursor < len(rows) and current_kind() not in stops:
            row = take()
            kind = row.get("control")
            require(
                kind not in MARKERS,
                f"节点 {row['id']}：{kind.upper() if kind else ''} 缺少匹配的起始节点或顺序不正确",
            )
            if kind == "if":
                branches = [(row, sequence(("elif", "else", "endif")))]
                while current_kind() == "elif":
                    branch = take()
                    branches.append((branch, sequence(("elif", "else", "endif"))))
                if current_kind() == "else":
                    branch = take()
                    branches.append((branch, sequence(("endif",))))
                require(current_kind() == "endif", f"节点 {row['id']}：缺少 ENDIF")
                take()
                commands.append((row, branches))
            elif kind in LOOPS:
                closing = LOOPS[kind]
                body = sequence((closing,))
                require(
                    current_kind() == closing,
                    f"节点 {row['id']}：缺少 {closing.upper()}",
                )
                take()
                commands.append((row, body))
            else:
                commands.append((row, None))
        return commands

    return sequence()


def expand_program(program, plate):
    """Resolve conditions using recipe inputs, before any equipment is dispatched."""
    actions = []
    visits = 0

    def visit():
        nonlocal visits
        visits += 1
        require(
            visits <= MAX_PROGRAM_VISITS, "控制节点展开过多，请减少循环次数或嵌套层数"
        )

    def matches(row, iteration):
        condition = row["condition"]
        field = condition["field"]
        require(
            field != "iteration" or iteration is not None,
            f"节点 {row['id']}：轮次条件只能在循环中使用",
        )
        actual = iteration if field == "iteration" else plate[field]
        return COMPARISONS[condition["operator"]](actual, condition["value"])

    def execute(commands, iteration=None):
        for row, body in commands:
            visit()
            if not row.get("enabled", True):
                continue
            kind = row.get("control")
            if kind == "if":
                for branch, entries in body:
                    if branch.get("enabled", True) and (
                        branch["control"] == "else" or matches(branch, iteration)
                    ):
                        execute(entries, iteration)
                        break
            elif kind in LOOPS:
                for count in range(1, row["max_iterations"] + 1):
                    visit()
                    if kind == "while" and not matches(row, count):
                        break
                    execute(body, count)
                    if kind == "dowhile" and not matches(row, count):
                        break
                else:
                    require(
                        kind == "while" and not matches(row, count + 1),
                        f"节点 {row['id']}：达到循环上限，请检查终止条件",
                    )
            else:
                actions.append(row)
                require(
                    len(actions) <= MAX_ACTIONS,
                    f"每块样品板展开后最多 {MAX_ACTIONS} 个设备步骤",
                )

    execute(program)
    return actions
