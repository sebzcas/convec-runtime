import prettytable
import re


def to_camelcase(word: str) -> str:
    matched = re.findall(r"([a-zA-Z\d]+)", word)
    if not matched:
        return word
    result = "_" if not matched[0][0].isalpha() else ""
    result += "".join([x[0].upper() + x[1:] for x in matched])
    return result


def add_tag(
        table: dict[str, dict], keys: list[str],
        name: str, val: str = "+", nval: str = ""
) -> dict[str, dict]:
    result = dict()
    for k in keys:
        if k not in table:
            continue
        result[k] = {**table.pop(k), name: val}
    result.update({k: {**table[k], name: nval} for k in table})
    return result


def tabulate(records: list[dict], camelcase: bool = True, left_margin: int = 2) -> str:
    if not records:
        return "-- no tabledata to show --"

    keys = list(records[0].keys())
    if camelcase:
        keys = [to_camelcase(key) for key in keys]

    table = prettytable.PrettyTable(keys)
    for record in records:
        table.add_row(record.values())
    # table.vrules = prettytable.FRAME
    # table.junction_char = " "
    # table.vertical_char = " "
    table.horizontal_char = "—"

    lines = str(table).split("\n")

    if left_margin:
        return "\n".join([(" " * left_margin + line) for line in lines])
    return "\n".join(lines)


if __name__ == '__main__':
    _Records = [
        {"A": 1, "B": "x", "C": True},
        {"A": 2, "B": "a", "C": False},
        {"A": 3, "B": "c", "C": True},
        {"A": 4, "B": "q", "C": False}]
    _Table = {_X["B"]: _X for _X in _Records}
    # print(tabulate(_Records))
    _Table = add_tag(_Table, ["x", "a", "q"], "D", "+")
    print(tabulate(list(_Table.values())))
