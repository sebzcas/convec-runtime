
def minmax_scaling(array: list[float]) -> list[float]:
    if not array:
        return []
    min_val, max_val = min(array), max(array)
    return [(x - min_val) / (max_val - min_val + 1e-5) for x in array]
