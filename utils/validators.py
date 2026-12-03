
def validate_required_fields(
        request_data: dict | str, required_fields: list | tuple | str,
) -> dict:
    required_fields = [required_fields] if isinstance(required_fields, str) else required_fields
    error_message = "`%s` is required"
    for field in required_fields:
        if field not in request_data:
            return {"code": 400, "message": error_message % field}
    return {"code": 200, "data": None}


def validate_excluded_fields(
        request_data: dict | str, excluded_fields: list | tuple | str,
) -> dict:
    excluded_fields = [excluded_fields] if isinstance(excluded_fields, str) else excluded_fields
    error_message = "`%s` is required"
    for field in excluded_fields:
        if field in request_data:
            return {"code": 400, "message": error_message % field}
    return {"code": 200, "data": None}
