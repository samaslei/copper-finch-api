import hmac
from collections.abc import Mapping


def authenticate_bearer_token(
    authorization: str | None,
    token_map: Mapping[str, str],
) -> str | None:
    if not authorization:
        return None
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token:
        return None
    for configured_token, student_uuid in token_map.items():
        if hmac.compare_digest(token, configured_token):
            return student_uuid
    return None
