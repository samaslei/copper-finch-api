class ApiError(Exception):
    def __init__(self, op_code: str, public_message: str, status_code: int) -> None:
        super().__init__(public_message)
        self.op_code = op_code
        self.public_message = public_message
        self.status_code = status_code
