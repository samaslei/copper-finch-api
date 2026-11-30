from typing import Any

from flask import jsonify

from logic.codes import OP_CODES


def success(
    data: Any,
    message: str,
    status: int = 200,
    op_code: str = OP_CODES["success"],
) -> Any:
    return jsonify(
        {
            "data": data,
            "feedback": {"opCode": op_code, "message": message},
        }
    ), status


def failure(op_code: str, message: str, status: int) -> Any:
    return jsonify(
        {
            "data": None,
            "feedback": {"opCode": op_code, "message": message},
        }
    ), status
