import typing
import math


_DataType = typing.TypeVar("_DataType")


class LinkedList:
    def __init__(self):
        self._head: dict = {"prev": None, "val": None, "next": None}
        self._tail: dict = {"prev": self._head, "val": None, "next": None}
        self._head["next"] = self._tail
        self._length: int = 0

    def insert(self, val: _DataType):
        cur = self._head
        while cur["next"]["next"]:  # stop if `cur -> tail`
            cur = cur["next"]
        # insert new node into `cur -> next -> tail` to make it be `cur -> next -> new_node -> tail`
        new_node = {"prev": cur, "val": val, "next": cur["next"]}
        cur["next"]["prev"] = new_node
        cur["next"] = new_node
        self._length += 1

    def traverse(self):
        cur = self._head["next"]
        while cur["next"]:
            yield cur["val"]
            cur = cur["next"]


class SortedLinkedList(LinkedList):
    def __init__(self, ss: list[_DataType] = (), compare: typing.Callable[[_DataType, _DataType], int] = None):
        LinkedList.__init__(self)
        self._compare = compare if compare else (lambda a, b: 1 if a > b else (-1 if a < b else 0))
        for e in ss:
            self.insert(e)

    def insert(self, val: _DataType):
        cur = self._head
        while cur["next"]["next"] and self._compare(val, cur["next"]["val"]) > 0:
            cur = cur["next"]
        new_node = {"prev": cur, "val": val, "next": cur["next"]}
        cur["next"]["prev"] = new_node
        cur["next"] = new_node
        self._length += 1

    append = insert


def aggregate_to_dict(records: list, group_by: str | list[str]) -> dict:
    group2record_map = dict()
    if isinstance(group_by, str):
        for record in records:
            if record[group_by] not in group2record_map:
                group2record_map[record[group_by]] = []
            group2record_map[record[group_by]].append(record)
    else:
        for record in records:
            group_key = tuple([record[k] for k in record if k in group_by])
            if record[group_key] not in group2record_map:
                group2record_map[group_key] = []
            group2record_map[group_key].append(record)
    return group2record_map


_K = typing.TypeVar("_K")
_V = typing.TypeVar("_V")


def sort_dict(d: dict[_K, _V], key: typing.Callable[[_V], typing.Any] = None, reverse: bool = False) -> dict:
    index = 0
    i2dk_map: dict[int, _K] = {(index := index + 1): k for k in d}

    if not key:
        cmp = (lambda i: d[i2dk_map[i]])
    else:
        cmp = (lambda i: key(d[i2dk_map[i]]))

    sorted_i2dk_map: dict[int, _K] = {k: i2dk_map[k] for k in sorted(i2dk_map, key=cmp, reverse=reverse)}
    return {sorted_i2dk_map[i]: d[i2dk_map[i]] for i in sorted_i2dk_map}


_E = typing.TypeVar("_E")


def approx_bisect(array: list[_E], batch_num: int) -> list[list[_E]]:
    if batch_num <= 0:
        batch_num = 1

    result = []
    for i in range(batch_num):
        batch = array[math.floor(i / batch_num * len(array)): math.floor((i + 1) / batch_num * len(array))]
        result.append(batch)

    return result


if __name__ == "__main__":
    ll = SortedLinkedList([0])
    ll.insert(2)
    ll.insert(3)
    ll.insert(1)
    ll.insert(4)
    ll.insert(6)
    ll.insert(5)
    print(list(ll.traverse()))
