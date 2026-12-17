class ServiceError(Exception):
    code = "error"

    def __init__(self, code: str | None = None, **params: object) -> None:
        self.code = code or self.code
        self.params = params
        super().__init__(self.code)


class NotFound(ServiceError):
    code = "not_found"


class Forbidden(ServiceError):
    code = "forbidden"


class Invalid(ServiceError):
    code = "invalid"


class Ambiguous(ServiceError):
    code = "ambiguous"
